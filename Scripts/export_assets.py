# -*- coding: utf-8 -*-
"""
Soledad y el Mar · Fase 2 — Inventario de assets + actores del nivel abierto.

SOLO LECTURA: no guarda, no spawnea, no mueve ni borra nada. Solo carga assets
en memoria para leer sus bounds (cargar no toca nada en disco). Si al cerrar UE
te pide guardar algo que no has tocado, dile que NO y avísame.

USO
  1. Abre LV_PlayaBlocking (o LV_PlayaBlocking_Auto, que es una copia).
  2. Output Log -> desplegable de la izquierda en "Cmd" -> escribe:
       py "C:/Users/jonyc/Desktop/SOLEDADES/SOLEDADUE5/Scripts/export_assets.py"
     (o Tools -> Execute Python Script... y eliges este archivo)
  3. Sale en <Proyecto>/Saved/asset_inventory.json

Necesita el plugin "Python Editor Script Plugin" activo.

QUÉ EXPORTA
  env               versión del motor, nivel abierto, sublevels, clases disponibles
  world_settings    kill Z, gravedad, game mode
  static_meshes     ruta, categoría por nombre, bounds/tamaño (cm), dónde cae el
                    pivote, LODs, triángulos, Nanite, colisión simple, materiales
  skeletal_meshes   ruta y bounds
  grass_types       LandscapeGrassTypes con sus variedades (malla, densidad, cull)
  blueprints        todos los BPs; en los de actor: componentes, defaults (oculto,
                    tags, colisión), bounds aproximados y, si es Character, el
                    movimiento (salto, velocidad, cápsula)
  level_actors      cada actor del nivel abierto: clase, nombre, label, carpeta,
                    tags, transform, bounds, oculto/colisión, componentes,
                    foliage (instancias por malla), splines y datos del agua
  landscape_heights rejilla de alturas del landscape (line traces hacia abajo)
  registry          lista ligera [ruta, clase] de /Game (sin texturas ni anims)
                    para no inventarse nombres de assets
  errors            avisos no fatales
"""

import json
import os
import time
from collections import Counter

import unreal

# ------------------------------------------------------------------ config ---
OUTPUT_FILE = "asset_inventory.json"          # en <Proyecto>/Saved/
EXPECTED_LEVELS = ("LV_PlayaBlocking", "LV_PlayaBlocking_Auto")
HEIGHT_SAMPLES = 64                           # rejilla N x N de line traces
MAX_COMPONENTS_PER_ACTOR = 16
MAX_SPLINE_POINTS = 256

SKIP_PREFIXES = (
    "/Game/__ExternalActors__",
    "/Game/__ExternalObjects__",
    "/Game/Collections",
    "/Game/Developers",
)
REGISTRY_SKIP_CLASSES = {
    "Texture2D", "TextureCube", "VolumeTexture",
    "AnimSequence", "AnimMontage", "BlendSpace", "BlendSpace1D",
    "AimOffsetBlendSpace", "AimOffsetBlendSpace1D", "PoseAsset",
    "MaterialFunction", "NiagaraEmitter", "NiagaraScript",
}

# Categoría por ruta/nombre (en minúsculas). Gana la primera regla que encaje.
CATEGORY_RULES = (
    ("preview", ("matpreview", "/mat_025_grass/", "templatefloor", "range_1_1", "sm_scapes")),
    ("mixto_fusionado", ("rocks_and_trees",)),
    ("blockout", ("/levelprototyping/", "/geometry/shapes/", "1m_cube", "sm_floor_400")),
    ("fondo", ("sm_background",)),
    ("ruina", ("ruin", "pillar", "column", "arch", "wall", "castle", "stairs",
               "sevum", "sboft", "vdcjads", "brick")),
    ("roca", ("rock", "boulder", "cliff")),
    ("vegetacion", ("grass", "bush", "shrub", "searsia", "flower", "heliophila",
                    "dandelion", "tree", "foliage", "plant", "fern", "palm")),
    ("prop_juego", ("/recurses/",)),
)

ERRORS = []


# ----------------------------------------------------------------- helpers ---
def warn(where, exc):
    msg = "%s: %s" % (where, exc)
    ERRORS.append(msg)
    unreal.log_warning("[export_assets] " + msg)


def attempt(fn, default=None):
    """Ejecuta fn() y devuelve default si peta (APIs que cambian entre versiones)."""
    try:
        return fn()
    except Exception:
        return default


def r(x, nd=1):
    return round(float(x), nd)


def vec(v, nd=1):
    return [r(v.x, nd), r(v.y, nd), r(v.z, nd)]


def J(v, nd=2, depth=0):
    """Convierte valores de unreal a algo serializable en JSON."""
    if depth > 4:
        return str(v)
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return round(v, nd)
    if isinstance(v, unreal.Vector):
        return vec(v, nd)
    if isinstance(v, unreal.Vector2D):
        return [r(v.x, nd), r(v.y, nd)]
    if isinstance(v, unreal.Rotator):
        return [r(v.pitch, nd), r(v.yaw, nd), r(v.roll, nd)]
    if isinstance(v, (unreal.Name, unreal.Text)):
        return str(v)
    if isinstance(v, unreal.EnumBase):
        return getattr(v, "name", str(v))
    if isinstance(v, unreal.Object):
        return v.get_path_name()
    if isinstance(v, (list, tuple, unreal.Array)):
        return [J(x, nd, depth + 1) for x in v]
    if hasattr(v, "default"):                       # PerPlatformFloat / Int
        return J(v.default, nd, depth + 1)
    if hasattr(v, "min") and hasattr(v, "max"):     # FloatInterval, Box...
        return [J(v.min, nd, depth + 1), J(v.max, nd, depth + 1)]
    return str(v)


def props(obj, names):
    """Lee las propiedades que existan; las que no, se ignoran sin ruido."""
    out = {}
    if obj is None:
        return out
    for n in names:
        try:
            out[n] = J(obj.get_editor_property(n))
        except Exception:
            pass
    return out


def ad_class(ad):
    try:
        return str(ad.asset_class_path.asset_name)
    except Exception:
        pass
    try:
        return str(ad.asset_class)
    except Exception:
        return "Unknown"


def ad_path(ad):
    return "%s.%s" % (ad.package_name, ad.asset_name)


def ad_tag(ad, tag):
    try:
        res = ad.get_tag_value(tag)
    except Exception:
        return None
    if isinstance(res, tuple):
        return res[1] if len(res) > 1 and res[0] else None
    return res or None


def guess_category(path):
    p = path.lower()
    for cat, keys in CATEGORY_RULES:
        if any(k in p for k in keys):
            return cat
    return "otro"


def bbox_dict(mn, mx):
    """Bounds + tamaño + dónde cae el pivote (importa mucho para colocar)."""
    size = [mx.x - mn.x, mx.y - mn.y, mx.z - mn.z]
    center = [(mx.x + mn.x) / 2.0, (mx.y + mn.y) / 2.0, (mx.z + mn.z) / 2.0]
    h = max(size[2], 0.001)
    if abs(mn.z) <= 0.05 * h:
        pivot_z = "base"
    elif abs(center[2]) <= 0.05 * h:
        pivot_z = "centro"
    elif mn.z > 0:
        pivot_z = "debajo_de_la_malla"
    elif mx.z < 0:
        pivot_z = "encima_de_la_malla"
    else:
        pivot_z = "intermedio"
    xy_centered = (abs(center[0]) <= 0.1 * max(size[0], 1.0)
                   and abs(center[1]) <= 0.1 * max(size[1], 1.0))
    return {
        "bounds_min": vec(mn),
        "bounds_max": vec(mx),
        "size": [r(s) for s in size],
        "center": [r(c) for c in center],
        "pivot_z": pivot_z,
        "pivot_xy_centered": xy_centered,
    }


def points_bounds(pts):
    if not pts:
        return None
    mn = unreal.Vector(min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))
    mx = unreal.Vector(max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts))
    return bbox_dict(mn, mx)


def box_corners(mn, mx):
    return [unreal.Vector(x, y, z)
            for x in (mn.x, mx.x) for y in (mn.y, mx.y) for z in (mn.z, mx.z)]


# ----------------------------------------------------------------- assets ---
def export_static_mesh(ad, smes):
    path = ad_path(ad)
    d = {"path": path, "name": str(ad.asset_name), "category": guess_category(path)}
    sm = unreal.load_asset(path)
    if sm is None:
        d["error"] = "no carga"
        return d
    bb = sm.get_bounding_box()
    d.update(bbox_dict(bb.min, bb.max))
    d["lods"] = attempt(sm.get_num_lods)
    d["triangles_lod0"] = attempt(lambda: sm.get_num_triangles(0))
    if d["triangles_lod0"] is None:
        d["triangles_lod0"] = ad_tag(ad, "Triangles")
    d["nanite"] = attempt(lambda: bool(sm.get_editor_property("nanite_settings").enabled))
    if smes is not None:
        d["vertices_lod0"] = attempt(lambda: smes.get_number_verts(sm, 0))
        d["simple_collision_prims"] = attempt(lambda: smes.get_simple_collision_count(sm))
        d["collision_complexity"] = attempt(lambda: J(smes.get_collision_complexity(sm)))
    mats = []
    for m in attempt(lambda: list(sm.get_editor_property("static_materials")), []):
        mi = attempt(lambda: m.get_editor_property("material_interface"))
        mats.append({
            "slot": attempt(lambda: str(m.get_editor_property("material_slot_name"))),
            "material": mi.get_path_name() if mi else None,
        })
    d["materials"] = mats
    return d


def export_skeletal_mesh(ad):
    path = ad_path(ad)
    d = {"path": path, "name": str(ad.asset_name)}
    sk = unreal.load_asset(path)
    if sk is None:
        d["error"] = "no carga"
        return d
    b = sk.get_bounds()
    o, e = b.origin, b.box_extent
    d.update(bbox_dict(unreal.Vector(o.x - e.x, o.y - e.y, o.z - e.z),
                       unreal.Vector(o.x + e.x, o.y + e.y, o.z + e.z)))
    return d


GRASS_VARIETY_PROPS = (
    "grass_mesh", "grass_density", "use_grid", "placement_jitter",
    "start_cull_distance", "end_cull_distance", "min_lod", "scaling",
    "scale_x", "scale_y", "scale_z", "random_rotation", "align_to_surface",
    "use_landscape_lightmap", "receives_decals", "cast_dynamic_shadow",
    "cast_contact_shadow", "weight_attenuates_max_scale",
    "max_scale_weight_attenuation",
)


def export_grass_type(ad):
    path = ad_path(ad)
    d = {"path": path, "name": str(ad.asset_name)}
    lgt = unreal.load_asset(path)
    if lgt is None:
        d["error"] = "no carga"
        return d
    d["varieties"] = [props(gv, GRASS_VARIETY_PROPS)
                      for gv in attempt(lambda: list(lgt.get_editor_property("grass_varieties")), [])]
    return d


def component_info(c, name=None):
    d = {"name": name or c.get_name(), "class": c.get_class().get_name()}
    if isinstance(c, unreal.SceneComponent):
        d["rel_loc"] = attempt(lambda: J(c.get_editor_property("relative_location")))
        d["rel_rot"] = attempt(lambda: J(c.get_editor_property("relative_rotation")))
        d["rel_scale"] = attempt(lambda: J(c.get_editor_property("relative_scale3d"), 3))
        d["visible"] = attempt(lambda: c.get_editor_property("visible"))
        d["hidden_in_game"] = attempt(lambda: c.get_editor_property("hidden_in_game"))
    if isinstance(c, unreal.PrimitiveComponent):
        d["collision_profile"] = attempt(lambda: str(c.get_collision_profile_name()))
        d["collision_enabled"] = attempt(lambda: J(c.get_collision_enabled()))
        d["generate_overlaps"] = attempt(lambda: c.get_editor_property("generate_overlap_events"))
    if isinstance(c, unreal.StaticMeshComponent):
        d["static_mesh"] = attempt(lambda: J(c.get_editor_property("static_mesh")))
    if isinstance(c, unreal.SkeletalMeshComponent):
        d["skeletal_mesh"] = (attempt(lambda: J(c.get_editor_property("skeletal_mesh_asset")))
                              or attempt(lambda: J(c.get_editor_property("skeletal_mesh"))))
    if isinstance(c, unreal.BoxComponent):
        d["box_extent"] = attempt(lambda: J(c.get_editor_property("box_extent")))
    if isinstance(c, unreal.SphereComponent):
        d["sphere_radius"] = attempt(lambda: J(c.get_editor_property("sphere_radius")))
    if isinstance(c, unreal.CapsuleComponent):
        d["capsule_radius"] = attempt(lambda: J(c.get_editor_property("capsule_radius")))
        d["capsule_half_height"] = attempt(lambda: J(c.get_editor_property("capsule_half_height")))
    return d


def template_mesh_corners(c):
    """Esquinas de la malla de un componente plantilla, en espacio del actor.
    Aproximado: usa el transform relativo e ignora la jerarquía de attach."""
    mn = mx = None
    if isinstance(c, unreal.StaticMeshComponent):
        sm = attempt(lambda: c.get_editor_property("static_mesh"))
        bb = attempt(sm.get_bounding_box) if sm else None
        if bb:
            mn, mx = bb.min, bb.max
    elif isinstance(c, unreal.SkeletalMeshComponent):
        skm = (attempt(lambda: c.get_editor_property("skeletal_mesh_asset"))
               or attempt(lambda: c.get_editor_property("skeletal_mesh")))
        b = attempt(skm.get_bounds) if skm else None
        if b:
            o, e = b.origin, b.box_extent
            mn = unreal.Vector(o.x - e.x, o.y - e.y, o.z - e.z)
            mx = unreal.Vector(o.x + e.x, o.y + e.y, o.z + e.z)
    if mn is None:
        return []
    try:
        t = unreal.Transform(c.get_editor_property("relative_location"),
                             c.get_editor_property("relative_rotation"),
                             c.get_editor_property("relative_scale3d"))
        return [unreal.MathLibrary.transform_location(t, p) for p in box_corners(mn, mx)]
    except Exception:
        return []


def bp_components(bp):
    """Componentes de un BP (heredados + añadidos) vía SubobjectDataSubsystem."""
    sds = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    lib = unreal.SubobjectDataBlueprintFunctionLibrary
    comps, pts, seen = [], [], set()
    for h in sds.k2_gather_subobject_data_for_blueprint(bp):
        data = lib.get_data(h)
        obj = (attempt(lambda: lib.get_object_for_blueprint(data, bp))
               or attempt(lambda: lib.get_object(data)))
        if obj is None or not isinstance(obj, unreal.ActorComponent):
            continue                                  # el propio actor raíz
        key = obj.get_path_name()
        if key in seen:                               # el subsistema repite handles
            continue
        seen.add(key)
        name = attempt(lambda: str(lib.get_variable_name(data))) or obj.get_name()
        comps.append(component_info(obj, name))
        pts.extend(template_mesh_corners(obj))
    return comps, points_bounds(pts)


CHARACTER_MOVE_PROPS = (
    "max_walk_speed", "max_walk_speed_crouched", "max_acceleration",
    "jump_z_velocity", "gravity_scale", "air_control", "max_step_height",
    "walkable_floor_angle", "max_swim_speed", "braking_deceleration_falling",
    "falling_lateral_friction",
)


def character_info(cdo):
    info = props(attempt(lambda: cdo.get_editor_property("character_movement")),
                 CHARACTER_MOVE_PROPS)
    info.update(props(cdo, ("jump_max_hold_time", "jump_max_count")))
    cap = attempt(lambda: cdo.get_editor_property("capsule_component"))
    info.update(props(cap, ("capsule_radius", "capsule_half_height")))
    return info


def export_blueprint(ad):
    path = ad_path(ad)
    cls_name = ad_class(ad)
    d = {
        "path": path,
        "name": str(ad.asset_name),
        "class": cls_name,
        "parent_class": ad_tag(ad, "ParentClass"),
        "native_parent_class": ad_tag(ad, "NativeParentClass"),
        "blueprint_type": ad_tag(ad, "BlueprintType"),
    }
    if cls_name != "Blueprint":
        return d                                      # widgets, anim BPs...: solo listado
    gen = unreal.EditorAssetLibrary.load_blueprint_class(str(ad.package_name))
    if gen is None:
        d["error"] = "no se pudo cargar la clase generada"
        return d
    d["generated_class"] = gen.get_path_name()
    d["is_actor"] = bool(unreal.MathLibrary.class_is_child_of(gen, unreal.Actor.static_class()))
    if not d["is_actor"]:
        return d
    cdo = unreal.get_default_object(gen)
    d["defaults"] = {
        "hidden_in_game": attempt(lambda: cdo.get_editor_property("hidden")),
        "tags": attempt(lambda: [str(t) for t in cdo.get_editor_property("tags")]),
        "actor_collision": attempt(cdo.get_actor_enable_collision),
    }
    try:
        comps, approx = bp_components(unreal.load_asset(path))
        d["components"] = comps
        d["approx_mesh_bounds"] = approx
    except Exception as e:
        warn("componentes de " + path, e)
    if unreal.MathLibrary.class_is_child_of(gen, unreal.Character.static_class()):
        d["character"] = character_info(cdo)
    if unreal.MathLibrary.class_is_child_of(gen, unreal.GameModeBase.static_class()):
        d["game_mode"] = props(cdo, ("default_pawn_class", "player_controller_class", "hud_class"))
    return d


# ------------------------------------------------------------------ nivel ---
def comp_with_bounds(c):
    d = component_info(c)
    b = attempt(lambda: unreal.SystemLibrary.get_component_bounds(c))
    if b:
        d["world_bounds_origin"] = vec(b[0])
        d["world_bounds_extent"] = vec(b[1])
    return d


def foliage_info(a):
    out = []
    for c in a.get_components_by_class(unreal.InstancedStaticMeshComponent):
        e = {
            "component_class": c.get_class().get_name(),
            "mesh": attempt(lambda: J(c.get_editor_property("static_mesh"))),
            "instances": attempt(c.get_instance_count),
            "cull_start": attempt(lambda: c.get_editor_property("instance_start_cull_distance")),
            "cull_end": attempt(lambda: c.get_editor_property("instance_end_cull_distance")),
        }
        b = attempt(lambda: unreal.SystemLibrary.get_component_bounds(c))
        if b:
            e["world_bounds_origin"] = vec(b[0])
            e["world_bounds_extent"] = vec(b[1])
        out.append(e)
    return out


def spline_info(a):
    out = []
    for sc in attempt(lambda: list(a.get_components_by_class(unreal.SplineComponent)), []):
        n = attempt(sc.get_number_of_spline_points, 0)
        step = max(1, -(-n // MAX_SPLINE_POINTS))     # ceil
        pts = [vec(sc.get_location_at_spline_point(i, unreal.SplineCoordinateSpace.WORLD))
               for i in range(0, n, step)]
        out.append({
            "component": sc.get_name(),
            "class": sc.get_class().get_name(),
            "closed": attempt(sc.is_closed_loop),
            "num_points": n,
            "points": pts,
        })
    return out


WATER_COMPONENT_PROPS = (
    "fixed_water_depth", "ocean_extents", "collision_extents", "height_extents",
    "channel_depth", "affects_landscape", "water_material",
    "underwater_post_process_material",
)
WATER_ACTOR_PROPS = ("zone_extent", "render_target_resolution")


def water_info(a):
    d = props(a, WATER_ACTOR_PROPS)
    # lambda: WaterZone / WaterBrushManager no tienen este método y el getattr petaría fuera
    wbc = attempt(lambda: a.get_water_body_component())
    if wbc is not None:
        d["component_class"] = wbc.get_class().get_name()
        d["surface_z"] = attempt(lambda: r(wbc.get_world_location().z))
        d.update(props(wbc, WATER_COMPONENT_PROPS))
    return d


def actor_info(a):
    cls = a.get_class()
    d = {
        "name": a.get_name(),
        "label": attempt(a.get_actor_label),
        "class": cls.get_name(),
        "class_path": cls.get_path_name(),
        "folder": attempt(lambda: str(a.get_folder_path())),
        "tags": attempt(lambda: [str(t) for t in a.get_editor_property("tags")], []),
        "location": vec(a.get_actor_location()),
        "rotation": J(a.get_actor_rotation()),
        "scale": J(a.get_actor_scale3d(), 3),
        "hidden_in_game": attempt(lambda: a.get_editor_property("hidden")),
        "hidden_in_editor": attempt(a.is_hidden_ed),
        "collision": attempt(a.get_actor_enable_collision),
        "level": attempt(lambda: a.get_outer().get_path_name()),
        "attach_parent": attempt(lambda: a.get_attach_parent_actor().get_name()),
    }
    b = attempt(lambda: a.get_actor_bounds(False))
    if b:
        d["bounds_origin"] = vec(b[0])
        d["bounds_extent"] = vec(b[1])

    if isinstance(a, unreal.LandscapeProxy):
        d["landscape_material"] = attempt(lambda: J(a.get_editor_property("landscape_material")))
        d["landscape_components"] = attempt(
            lambda: len(a.get_components_by_class(unreal.LandscapeComponent)))
        return d
    if isinstance(a, unreal.InstancedFoliageActor):
        d["foliage"] = foliage_info(a)
        return d
    if isinstance(a, unreal.StaticMeshActor):
        d["static_mesh"] = attempt(
            lambda: J(a.static_mesh_component.get_editor_property("static_mesh")))
    if isinstance(a, unreal.Volume):
        d["brush_builder"] = attempt(
            lambda: props(a.get_editor_property("brush_builder"), ("x", "y", "z")))

    comps = attempt(lambda: list(a.get_components_by_class(unreal.PrimitiveComponent)), [])
    d["components"] = [comp_with_bounds(c) for c in comps[:MAX_COMPONENTS_PER_ACTOR]]
    if len(comps) > MAX_COMPONENTS_PER_ACTOR:
        d["components_total"] = len(comps)
    splines = spline_info(a)
    if splines:
        d["splines"] = splines
    if "Water" in cls.get_name():
        d["water"] = water_info(a)
    return d


def _hit_location(hit):
    """(blocking, location) de un HitResult, sea cual sea la forma que devuelva la API."""
    t = attempt(hit.to_tuple)
    if t is None:
        t = attempt(lambda: unreal.GameplayStatics.break_hit_result(hit))
    if not t:
        return False, None
    loc = t[4] if len(t) > 4 and isinstance(t[4], unreal.Vector) else None
    if loc is None:
        loc = next((x for x in t if isinstance(x, unreal.Vector)), None)
    return bool(t[0]), loc


def _trace_down(world, x, y, z_top, z_bottom, ignore):
    res = unreal.SystemLibrary.line_trace_single(
        world, unreal.Vector(x, y, z_top), unreal.Vector(x, y, z_bottom),
        unreal.TraceTypeQuery.TRACE_TYPE_QUERY1, False, ignore,
        unreal.DrawDebugTrace.NONE, True)
    if isinstance(res, tuple):                        # por si la API devuelve (bool, hit)
        if not res or res[0] is False:
            return None
        res = next((x for x in res if isinstance(x, unreal.HitResult)), None)
    if res is None:
        return None
    blocking, loc = _hit_location(res)
    return loc.z if (blocking and loc is not None) else None


def sample_landscape_heights(world, actors):
    lands = [a for a in actors if isinstance(a, unreal.LandscapeProxy)]
    if not lands:
        return None
    mn = [float("inf")] * 3
    mx = [float("-inf")] * 3
    for l in lands:
        o, e = l.get_actor_bounds(False)
        for i, (oc, ec) in enumerate(((o.x, e.x), (o.y, e.y), (o.z, e.z))):
            mn[i] = min(mn[i], oc - ec)
            mx[i] = max(mx[i], oc + ec)
    # Solo queremos el terreno: ignoramos todo lo que no sea landscape (agua, foliage...)
    ignore = [a for a in actors if not isinstance(a, unreal.LandscapeProxy)]
    n = max(2, HEIGHT_SAMPLES)
    dx = (mx[0] - mn[0]) / (n - 1)
    dy = (mx[1] - mn[1]) / (n - 1)
    z_top, z_bottom = mx[2] + 1000.0, mn[2] - 1000.0
    try:
        _trace_down(world, mn[0] + dx * n / 2, mn[1] + dy * n / 2, z_top, z_bottom, ignore)
    except Exception as e:
        warn("line trace no disponible, sin rejilla de alturas", e)
        return None
    rows, hits = [], 0
    with unreal.ScopedSlowTask(n, "Muestreando alturas del landscape...") as task:
        task.make_dialog(True)
        for j in range(n):
            if task.should_cancel():
                break
            task.enter_progress_frame(1)
            y = mn[1] + j * dy
            row = []
            for i in range(n):
                z = attempt(lambda: _trace_down(world, mn[0] + i * dx, y, z_top, z_bottom, ignore))
                if z is not None:
                    hits += 1
                row.append(None if z is None else r(z))
            rows.append(row)
    return {
        "layout": "z[j][i] -> x = origin[0] + i*step[0], y = origin[1] + j*step[1]",
        "bounds_min": [r(v) for v in mn],
        "bounds_max": [r(v) for v in mx],
        "origin": [r(mn[0]), r(mn[1])],
        "step": [r(dx), r(dy)],
        "n": n,
        "hits": hits,
        "z": rows,
    }


def world_settings_info(world, actors):
    ws = next((a for a in actors if isinstance(a, unreal.WorldSettings)), None)
    if ws is None:
        ws = attempt(lambda: unreal.GameplayStatics.get_actor_of_class(world, unreal.WorldSettings))
    return props(ws, ("kill_z", "global_gravity_set", "global_gravity_z", "default_game_mode"))


# ------------------------------------------------------------------- main ---
def main():
    t0 = time.time()
    unreal.log("[export_assets] Empezando inventario (solo lectura)...")

    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    level_name = world.get_name() if world else None
    if level_name not in EXPECTED_LEVELS:
        unreal.log_warning("[export_assets] El nivel abierto es '%s', no LV_PlayaBlocking(_Auto). "
                           "Exporto sus actores igualmente." % level_name)

    # --- Asset Registry
    ar = unreal.AssetRegistryHelpers.get_asset_registry()
    attempt(lambda: ar.search_all_assets(True))
    attempt(ar.wait_for_completion)
    all_ads = [ad for ad in ar.get_assets_by_path("/Game", recursive=True)
               if not str(ad.package_name).startswith(SKIP_PREFIXES)]
    by_class = {}
    for ad in all_ads:
        by_class.setdefault(ad_class(ad), []).append(ad)

    registry = sorted([ad_path(ad), c] for c, lst in by_class.items()
                      if c not in REGISTRY_SKIP_CLASSES for ad in lst)

    statics = by_class.get("StaticMesh", [])
    skeletals = by_class.get("SkeletalMesh", [])
    grasses = by_class.get("LandscapeGrassType", [])
    blueprints = [ad for c, lst in by_class.items() if c.endswith("Blueprint") for ad in lst]

    smes = attempt(lambda: unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem))
    out_sm, out_sk, out_lgt, out_bp = [], [], [], []
    work = ([(ad, "sm") for ad in statics] + [(ad, "sk") for ad in skeletals]
            + [(ad, "lgt") for ad in grasses] + [(ad, "bp") for ad in blueprints])

    with unreal.ScopedSlowTask(len(work), "Inventario de assets...") as task:
        task.make_dialog(True)
        for ad, kind in work:
            if task.should_cancel():
                warn("main", "cancelado por el usuario")
                break
            task.enter_progress_frame(1, str(ad.asset_name))
            try:
                if kind == "sm":
                    out_sm.append(export_static_mesh(ad, smes))
                elif kind == "sk":
                    out_sk.append(export_skeletal_mesh(ad))
                elif kind == "lgt":
                    out_lgt.append(export_grass_type(ad))
                else:
                    out_bp.append(export_blueprint(ad))
            except Exception as e:
                warn(ad_path(ad), e)

    # --- Actores del nivel abierto
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    actors = list(eas.get_all_level_actors())
    out_actors = []
    with unreal.ScopedSlowTask(len(actors), "Actores del nivel...") as task:
        task.make_dialog(True)
        for a in actors:
            if task.should_cancel():
                break
            task.enter_progress_frame(1)
            try:
                out_actors.append(actor_info(a))
            except Exception as e:
                warn("actor " + attempt(a.get_name, "?"), e)

    heights = None
    try:
        heights = sample_landscape_heights(world, actors)
    except Exception as e:
        warn("alturas del landscape", e)

    # --- Resumen
    tag_counts = Counter(t for a in out_actors for t in a.get("tags", []))
    summary = {
        "level": level_name,
        "level_expected": level_name in EXPECTED_LEVELS,
        "static_meshes": len(out_sm),
        "static_meshes_by_category": dict(Counter(m.get("category") for m in out_sm)),
        "skeletal_meshes": len(out_sk),
        "grass_types": len(out_lgt),
        "blueprints": len(out_bp),
        "actors": len(out_actors),
        "actors_by_class": dict(Counter(a["class"] for a in out_actors).most_common()),
        "tags_in_level": dict(tag_counts.most_common()),
        "height_samples_hit": ("%d/%d" % (heights["hits"], heights["n"] ** 2)) if heights else None,
        "errors": len(ERRORS),
        "seconds": r(time.time() - t0),
    }

    data = {
        "summary": summary,
        "env": {
            "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "engine_version": attempt(unreal.SystemLibrary.get_engine_version),
            "project_dir": attempt(lambda: unreal.Paths.convert_relative_path_to_full(
                unreal.Paths.project_dir())),
            "level": level_name,
            "level_path": world.get_path_name() if world else None,
            "levels_loaded": attempt(lambda: [l.get_path_name()
                                              for l in unreal.EditorLevelUtils.get_levels(world)]),
            "classes_available": {n: hasattr(unreal, n) for n in (
                "WaterBodyOcean", "WaterBodyLake", "WaterBodyCustom", "WaterZone",
                "HierarchicalInstancedStaticMeshComponent", "PCGComponent",
                "LandscapeGrassType", "TriggerBox", "BlockingVolume")},
        },
        "world_settings": attempt(lambda: world_settings_info(world, actors), {}),
        "static_meshes": out_sm,
        "skeletal_meshes": out_sk,
        "grass_types": out_lgt,
        "blueprints": out_bp,
        "level_actors": out_actors,
        "landscape_heights": heights,
        "registry": registry,
        "errors": ERRORS,
    }

    saved = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir())
    out_path = os.path.join(saved, OUTPUT_FILE)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)

    unreal.log("[export_assets] OK -> %s" % out_path)
    unreal.log("[export_assets] %d StaticMesh · %d BPs · %d actores · alturas %s · %d avisos · %.1fs" % (
        len(out_sm), len(out_bp), len(out_actors), summary["height_samples_hit"],
        len(ERRORS), time.time() - t0))


main()
