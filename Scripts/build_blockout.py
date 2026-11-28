# -*- coding: utf-8 -*-
"""
Soledad y el Mar · Fase 4 — Blockout automático.

Actúa SOLO sobre el nivel abierto, y SOLO si es LV_PlayaBlocking_Auto.

En orden:
  1. Borra todo lo que tenga el tag AutoBlockout (de una ejecución anterior).
  2. RETAG_GRUPOS_EXISTENTES: cambia SOLO los tags de tus 5 grupos de
     conchas/botellas (Playa2..6 / Botella2..6 según su Y). No mueve nada.
  3. Construye: agua limitada + muro de mar, playas (bloqueos, trigger de playa
     nueva, zona tiburón, rocas, cabos), caminos (muralla, plataformas,
     trampillas, escalera, ruinas, límites), plaza Final y vegetación HISM.
  4. Completa conchas hasta 5 por playa SOLO si faltan.

Todo lo que crea lleva el tag AutoBlockout y el prefijo AB_ en el label, y va a
carpetas del Outliner: Playa1..6, Camino1..5, Final, Vegetacion, Agua, Gameplay.
Todo va en UNA transacción: Ctrl+Z lo deshace de golpe. NO guarda el nivel.

USO: abre LV_PlayaBlocking_Auto y en Output Log (Cmd):
  py "C:/Users/jonyc/Desktop/SOLEDADES/SOLEDADUE5/Scripts/build_blockout.py"

Ejes: +Y = progresión a lo largo de la costa, -X = mar, +X = interior. Todo en cm.
"""

import math
import random
import re
from collections import Counter

import unreal

# =================================================================== CONFIG ==
ALLOWED_LEVELS = ("LV_PlayaBlocking_Auto",)   # nunca toca el nivel original
AUTO_TAG = "AutoBlockout"
SEED = 2026                                   # misma semilla = mismo resultado

RETAG_GRUPOS_EXISTENTES = True
RETAG_GROUPS = ((7500.0, 2), (21000.0, 3), (34200.0, 4), (45100.0, 5), (57200.0, 6))
RETAG_TOLERANCE = 2500.0                      # distancia máx. en Y al centro del grupo

WATER_MODE = "lake"        # "lake" = WaterBodyLake del plugin Water | "plane" = plano con material
WATER_Z = -50.0
ADD_SWIM_VOLUME = True     # PhysicsVolume con Water Volume bajo la superficie
SHELLS_PER_BEACH = 5

# --- Layout aprobado (Fase 3)
X_SEA_WALL = 25500.0       # muro invisible en el mar
X_DEEP = 29200.0           # hacia el mar de aquí: más hondo que el pecho (~130 cm)
X_COAST = 31850.0          # línea interior de las playas (donde está BloqueoPlaya1)
X_INLAND = 45000.0         # límite interior de los caminos
Y_MIN, Y_MAX = -12460.0, 62940.0
WATER_X = (24960.0, 31000.0)
WATER_Y = (-12560.0, 63040.0)
LIMIT_HEIGHT = 1500.0
LIMIT_THICK = 200.0
BLOQUEO_THICK = 200.0      # alto y Z se copian de BloqueoPlaya1 si existe

BEACHES = {
    1: {"y": (-11035.0, -2385.0), "entry": None},          # bloqueo tuyo
    2: {"y": (3000.0, 11000.0), "entry": (3000.0, 4500.0)},
    3: {"y": (16500.0, 24500.0), "entry": (16500.0, 18000.0)},
    4: {"y": (29700.0, 37700.0), "entry": (29700.0, 31200.0)},
    5: {"y": (40700.0, 48700.0), "entry": (40700.0, 42200.0)},
    6: {"y": (52800.0, 60800.0), "entry": (52800.0, 54300.0)},
}
# Cabos rocosos sólidos entre playas: (rango Y, carpeta PlayaN)
HEADLANDS = (
    ((Y_MIN, -11035.0), 1),
    ((-2385.0, 3000.0), 1),
    ((11000.0, 16500.0), 2),
    ((24500.0, 29700.0), 3),
    ((37700.0, 40700.0), 4),
    ((48700.0, 52800.0), 5),
    ((60800.0, Y_MAX), 6),
)
# Público no jugón: subida <= 50 cm por salto (máx. real 128), huecos <= 250 cm,
# plataformas >= 200 cm. Caer solo te devuelve al suelo del camino.
CAMINOS = {
    1: {"y": (Y_MIN, 4500.0), "wall_y": 2000.0, "height": 300.0, "size": 300.0, "gap": (100.0, 150.0), "traps": 0},
    2: {"y": (4500.0, 18000.0), "wall_y": 15500.0, "height": 350.0, "size": 300.0, "gap": (125.0, 175.0), "traps": 1},
    3: {"y": (18000.0, 31200.0), "wall_y": 28700.0, "height": 400.0, "size": 250.0, "gap": (150.0, 200.0), "traps": 1},
    4: {"y": (31200.0, 42200.0), "wall_y": 39700.0, "height": 450.0, "size": 250.0, "gap": (175.0, 225.0), "traps": 2},
    5: {"y": (42200.0, 54300.0), "wall_y": 51800.0, "height": 500.0, "size": 200.0, "gap": (200.0, 250.0), "traps": 2},
}
FINAL_Y = (54300.0, Y_MAX)
FINAL_CENTER = (38500.0, 58700.0)

X_CLIMB = 37000.0          # X donde se sube la muralla
WALL_THICK = 300.0
MAX_RISE = 50.0
WALL_ANTI_BYPASS = 250.0   # la muralla siempre queda 2,5 m por encima del suelo de al lado
STAIR_RISE = 40.0          # < max_step_height (45): la bajada se hace andando
STAIR_RUN = 60.0
STAIR_WIDTH = 300.0
TRAP_THICK = 25.0
CLEAR_GAMEPLAY = 500.0     # radio libre alrededor de conchas, botellas y PlayerStart

# --- Assets (todos existen en el proyecto; sacados de asset_inventory.json)
_ROCKS = "/Game/FAB/RocksPackDEMO/Environment/Rocks/"
_AAM = "/Game/Advanced_Auto_Material/"
ASSETS = {
    "cube": "/Game/A_Surface_Footstep/Geometry/Shapes/Shape_Cube.Shape_Cube",
    "capsule": "/Game/A_Surface_Footstep/Geometry/Shapes/Shape_NarrowCapsule.Shape_NarrowCapsule",
    "sphere": "/Game/A_Surface_Footstep/Geometry/Shapes/Shape_Sphere.Shape_Sphere",
    "plane": _AAM + "Models/Common/Plane.Plane",
    "mat_platform": "/Game/LevelPrototyping/Materials/MI_PrototypeGrid_Gray.MI_PrototypeGrid_Gray",
    "mat_wall": "/Game/LevelPrototyping/Materials/MI_PrototypeGrid_Gray_02.MI_PrototypeGrid_Gray_02",
    "mat_dais": "/Game/LevelPrototyping/Materials/MI_DefaultColorway.MI_DefaultColorway",
    "mat_stairs": _AAM + "Materials/MI_Cyan.MI_Cyan",
    "mat_trap": _AAM + "Materials/MI_Pink.MI_Pink",
    "mat_crown": _AAM + "Materials/MM_Green.MM_Green",
    "mat_water": _AAM + "Material_Water/MI_Adv_MM_Water_Single_Layer_Island.MI_Adv_MM_Water_Single_Layer_Island",
    "cliff_b": _ROCKS + "SM_RockPack_Cliff_07_B.SM_RockPack_Cliff_07_B",
    "cliff_d": _ROCKS + "SM_RockPack_Cliff_07_D.SM_RockPack_Cliff_07_D",
    "rg01a": _ROCKS + "SM_RockPack_RockGroups_01_A.SM_RockPack_RockGroups_01_A",
    "rg02b": _ROCKS + "SM_RockPack_RockGroups_02_B.SM_RockPack_RockGroups_02_B",
    "rock02": _ROCKS + "SM_RockPack_Rock_02.SM_RockPack_Rock_02",
    "rock04": _ROCKS + "SM_RockPack_Rock_04.SM_RockPack_Rock_04",
    "rock07": _ROCKS + "SM_RockPack_Rock_07.SM_RockPack_Rock_07",
    "arch": "/Game/FAB/Megascans/3D/Mossy_Chapel_Arch_sboft/Medium/sboft_tier_2/StaticMeshes/sboft_tier_2.sboft_tier_2",
    "colonnade": "/Game/FAB/Stone_Arch_Pillars_-_Ruins/stone_arch_pillars_ruins/StaticMeshes/stone_arch_pillars_ruins.stone_arch_pillars_ruins",
    "column": "/Game/FAB/Roman_Column_ruins/roman_column_ruins/StaticMeshes/roman_column_ruins.roman_column_ruins",
    "castle": "/Game/FAB/Ballycarbery_castle_ruin/ballycarbery_castle_ruin/StaticMeshes/ballycarbery_castle_ruin.ballycarbery_castle_ruin",
    "pillar": "/Game/FAB/Broken_Pillar/broken_pillar/StaticMeshes/broken_pillar.broken_pillar",
    "wall": "/Game/FAB/Mossy_Stone_Wall/mossy_stone_wall/StaticMeshes/mossy_stone_wall.mossy_stone_wall",
    "window": "/Game/FAB/Megascans/3D/Industrial_Brick_Ruin_Window_Brick_Straight_04_vdcjads/Medium/SM_vdcjads_tier_2/StaticMeshes/SM_vdcjads_tier_2.SM_vdcjads_tier_2",
    "shrub_a": _AAM + "Models/Bushes/shrub_02/SM_shrub_02_a.SM_shrub_02_a",
    "shrub_b": _AAM + "Models/Bushes/shrub_02/SM_shrub_02_b.SM_shrub_02_b",
    "shrub_d": _AAM + "Models/Bushes/shrub_02/SM_shrub_02_d.SM_shrub_02_d",
    "bush": "/Game/A_Surface_Footstep/Geometry/SM_Bush.SM_Bush",
    "lucida_f": _AAM + "Models/Bushes/searsia_lucida/SM_searsia_lucida_f_LOD0.SM_searsia_lucida_f_LOD0",
    "lucida_g": _AAM + "Models/Bushes/searsia_lucida/SM_searsia_lucida_g_LOD0.SM_searsia_lucida_g_LOD0",
    "helio_s": _AAM + "Models/Small_Plants/heliophila/SM_flower_heliophila_small.SM_flower_heliophila_small",
    "helio_m": _AAM + "Models/Small_Plants/heliophila/SM_flower_heliophila_medium.SM_flower_heliophila_medium",
    "small1": _AAM + "Models/Rocks/Small_Rocks_02_1.Small_Rocks_02_1",
    "small2": _AAM + "Models/Rocks/Small_Rocks_02_2.Small_Rocks_02_2",
    "small3": _AAM + "Models/Rocks/Small_Rocks_02_3.Small_Rocks_02_3",
    "moss07": _AAM + "Models/Rocks/SM_rock_moss_set_02_rock07.SM_rock_moss_set_02_rock07",
    "moss08": _AAM + "Models/Rocks/SM_rock_moss_set_02_rock08.SM_rock_moss_set_02_rock08",
    "moss09": _AAM + "Models/Rocks/SM_rock_moss_set_02_rock09.SM_rock_moss_set_02_rock09",
    "moss13": _AAM + "Models/Rocks/SM_rock_moss_set_02_rock13.SM_rock_moss_set_02_rock13",
}
CONCHA_BP = "/Game/BP_Interactable/BP_Concha"

# Ruinas europeas (provisionales): escala para tamaño real y si llevan caja de colisión
RUIN_SCALE = {
    "arch": (2.5, 2.5, 2.5),          # 6,2 x 2,1 x 6,4 m
    "colonnade": (1.0, 1.0, 1.0),     # 17,5 x 4,1 x 4,9 m
    "column": (4.0, 4.0, 4.0),        # 2,4 x 2,2 x 3,8 m (como la tuya)
    "castle": (0.01, 0.01, 0.01),     # 10,9 x 6,2 x 9,1 m
    "pillar": (0.05, 0.05, 0.05),     # 4,6 x 4,5 x 3,6 m
    "wall": (0.01, 0.01, 0.02),       # 9,4 x 1,2 x 2,8 m
    "window": (1.0, 1.0, 1.0),        # 5,6 x 0,7 x 6,4 m
}
RUIN_PROXY = {"column", "castle", "pillar", "wall", "window"}   # los arcos se cruzan

# Vegetación HISM (solo mallas ligeras; nada de searsia_burchellii ni Grass_Clump_A)
BUSHES = (("shrub_b", 30), ("shrub_d", 15), ("shrub_a", 15), ("bush", 10),
          ("lucida_f", 10), ("lucida_g", 10), ("helio_s", 5), ("helio_m", 5))
SMALL_ROCKS = (("small1", 1), ("small2", 1), ("small3", 1),
               ("moss07", 1), ("moss08", 1), ("moss09", 1), ("moss13", 1))
SCALE_RANGE = {"small1": (2.5, 4.0), "small2": (2.5, 4.0), "small3": (2.5, 4.0)}
CULL = {                                   # (inicio, fin) en cm; (0, 0) = sin cull
    "shrub_a": (5000, 8000), "shrub_b": (5000, 8000), "shrub_d": (5000, 8000),
    "bush": (5000, 8000), "lucida_f": (4000, 6500), "lucida_g": (4000, 6500),
    "helio_s": (2500, 4500), "helio_m": (2500, 4500),
    "small1": (3000, 5000), "small2": (3000, 5000), "small3": (3000, 5000),
    "moss07": (4000, 7000), "moss08": (4000, 7000), "moss09": (4000, 7000), "moss13": (4000, 7000),
}
HISM_COLLIDE = {"cliff_b", "cliff_d", "rg01a", "rg02b", "rock02", "rock04", "rock07",
                "moss07", "moss08", "moss09", "moss13", "capsule"}
HISM_MATERIAL = {"sphere": "mat_crown"}

RE_PLAYA = re.compile(r"^Playa(\d+)$")
RE_BOTELLA = re.compile(r"^Botella(\d+)$")


# ================================================================== ESTADO ==
class Ctx(object):
    def __init__(self):
        self.world = None
        self.eas = None
        self.ignore = []            # actores que ignora la traza al suelo
        self.ground_cache = {}
        self.reserved = []          # rectángulos XY libres de decoración (cx, cy, hx, hy)
        self.gameplay_pts = []      # conchas, botellas, PlayerStart
        self.meshes = {}
        self.mats = {}
        self.bbox = {}
        self.missing = []
        self.counts = Counter()
        self.warnings = []
        self.notes = []
        self.veg_lines = []
        self.veg_spots = []
        self.palms = []
        self.hism_ok = True
        self.used_meshes = set()
        self.bloq_zc = -180.0
        self.bloq_h = 2050.0


C = Ctx()


def warn(msg, exc=None):
    text = msg if exc is None else "%s: %s" % (msg, exc)
    C.warnings.append(text)
    unreal.log_warning("[AutoBlockout] " + text)


def attempt(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def V(x, y, z):
    return unreal.Vector(float(x), float(y), float(z))


def rot(yaw):
    # OJO: el orden posicional de unreal.Rotator es (roll, pitch, yaw); uso keywords.
    return unreal.Rotator(roll=0.0, pitch=0.0, yaw=float(yaw))


def tags_of(actor):
    return [str(t) for t in attempt(lambda: actor.get_editor_property("tags"), [])]


# ================================================================== SUELO ==
def _hit_location(hit):
    t = attempt(lambda: hit.to_tuple())
    if t is None:
        t = attempt(lambda: unreal.GameplayStatics.break_hit_result(hit))
    if not t:
        return False, None
    loc = t[4] if len(t) > 4 and isinstance(t[4], unreal.Vector) else None
    if loc is None:
        loc = next((x for x in t if isinstance(x, unreal.Vector)), None)
    return bool(t[0]), loc


def _trace_down(x, y):
    res = unreal.SystemLibrary.line_trace_single(
        C.world, V(x, y, 6000.0), V(x, y, -6000.0),
        unreal.TraceTypeQuery.TRACE_TYPE_QUERY1, False, C.ignore,
        unreal.DrawDebugTrace.NONE, True)
    if isinstance(res, tuple):
        if not res or res[0] is False:
            return None
        res = next((r for r in res if isinstance(r, unreal.HitResult)), None)
    if res is None:
        return None
    blocking, loc = _hit_location(res)
    return loc.z if (blocking and loc is not None) else None


def ground(x, y):
    """Altura del landscape en (x, y). Ignora todo lo que no sea landscape."""
    key = (int(round(x / 50.0)), int(round(y / 50.0)))
    if key not in C.ground_cache:
        z = attempt(lambda: _trace_down(x, y))
        C.ground_cache[key] = 0.0 if z is None else z
    return C.ground_cache[key]


def ground_range(pts):
    gs = [ground(px, py) for px, py in pts]
    return min(gs), max(gs)


# ============================================================ RESERVAS XY ==
def reserve(cx, cy, hx, hy):
    C.reserved.append((cx, cy, hx, hy))


def free(x, y, r=0.0):
    return free_rect(x, y, r, r)


def free_rect(x, y, ax, ay):
    for cx, cy, hx, hy in C.reserved:
        if abs(x - cx) < hx + ax and abs(y - cy) < hy + ay:
            return False
    return True


# =================================================================== SPAWN ==
def finish(actor, label, folder, tags=()):
    all_tags = [AUTO_TAG] + [t for t in tags if t != AUTO_TAG]
    actor.set_editor_property("tags", all_tags)
    actor.set_actor_label("AB_" + label)
    actor.set_folder_path(folder)
    C.ignore.append(actor)
    C.counts[folder.split("/")[0]] += 1
    return actor


def spawn_class(cls, loc, yaw=0.0):
    a = C.eas.spawn_actor_from_class(cls, loc, rot(yaw))
    if a is None:
        raise RuntimeError("no se pudo spawnear %s" % cls)
    return a


def spawn_mesh(key, loc, yaw, scale, label, folder, tags=(), material=None,
               collision="BlockAll", visible=True, hidden_in_game=False):
    mesh = C.meshes.get(key)
    if mesh is None:
        return None
    a = spawn_class(unreal.StaticMeshActor, loc, yaw)
    smc = a.static_mesh_component
    smc.set_static_mesh(mesh)
    a.set_actor_scale3d(V(*scale))
    if material and material in C.mats:
        smc.set_material(0, C.mats[material])
    if collision:
        smc.set_collision_profile_name(collision)
    if not visible:
        smc.set_visibility(False, False)
        smc.set_cast_shadow(False)
    if hidden_in_game:
        a.set_actor_hidden_in_game(True)
    C.used_meshes.add(key)
    return finish(a, label, folder, tags)


def box(cx, cy, sx, sy, z0, z1, yaw, label, folder, tags=(), material=None,
        invisible=False, editor_visible=None):
    """Caja con Shape_Cube (pivote en la base, 1 m, colisión simple)."""
    h = max(z1 - z0, 1.0)
    vis = (not invisible) if editor_visible is None else editor_visible
    a = spawn_mesh("cube", V(cx, cy, z0), yaw, (sx / 100.0, sy / 100.0, h / 100.0),
                   label, folder, tags, material, "BlockAll",
                   visible=vis, hidden_in_game=invisible)
    if a is not None and invisible:
        smc = a.static_mesh_component
        # que la cámara no choque con las paredes invisibles
        attempt(lambda: smc.set_collision_response_to_channel(
            unreal.CollisionChannel.ECC_CAMERA, unreal.CollisionResponseType.ECR_IGNORE))
    return a


def wall_proxy(x0, x1, y0, y1, label, folder):
    xa, xb = min(x0, x1), max(x0, x1)
    ya, yb = min(y0, y1), max(y0, y1)
    pts = [(xa + (xb - xa) * i / 4.0, ya + (yb - ya) * j / 2.0) for i in range(5) for j in range(3)]
    gmin, gmax = ground_range(pts)
    return box((xa + xb) / 2.0, (ya + yb) / 2.0, xb - xa, yb - ya,
               gmin - 300.0, gmax + LIMIT_HEIGHT, 0.0, label, folder, invisible=True)


def trigger_box(x, y, z, ext, label, folder, tags):
    a = spawn_class(unreal.TriggerBox, V(x, y, z))
    bc = attempt(lambda: a.get_component_by_class(unreal.BoxComponent))
    ok = bc is not None and attempt(lambda: bc.set_box_extent(V(*ext), False) or True)
    if not ok:                                          # TriggerBox trae 32 de extent
        a.set_actor_scale3d(V(ext[0] / 32.0, ext[1] / 32.0, ext[2] / 32.0))
    return finish(a, label, folder, tags)


def spawn_box_volume(cls, center, size, template=None):
    """Volumen de brush con tamaño dado. Python a veces crea el brush vacío:
    entonces duplica la plantilla (si hay). Devuelve (actor, método) o (None, None)."""
    a, unscaled, method = None, None, None
    try:
        a = spawn_class(cls, center)
        e = a.get_actor_bounds(False)[1]
        if min(e.x, e.y, e.z) < 1.0:
            C.eas.destroy_actor(a)
            a = None
        else:
            unscaled, method = (e.x, e.y, e.z), "spawn"
    except Exception as exc:
        warn("spawn de %s" % cls, exc)
        a = None
    if a is None and template is not None:
        try:
            a = C.eas.duplicate_actor(template)
            ts = template.get_actor_scale3d()
            te = template.get_actor_bounds(False)[1]
            unscaled, method = (te.x / ts.x, te.y / ts.y, te.z / ts.z), "duplicado"
        except Exception as exc:
            warn("duplicar %s" % template.get_name(), exc)
            a = None
    if a is None:
        return None, None
    a.set_actor_rotation(rot(0.0), False)
    a.set_actor_scale3d(V(size[0] / (2.0 * unscaled[0]), size[1] / (2.0 * unscaled[1]),
                          size[2] / (2.0 * unscaled[2])))
    a.set_actor_location(center, False, False)
    return a, method


# ==================================================================== HISM ==
def get_bbox(key):
    if key not in C.bbox:
        bb = C.meshes[key].get_bounding_box()
        C.bbox[key] = (bb.min, bb.max)
    return C.bbox[key]


def grounded(key, x, y, yaw, scale, sink=0.0, footprint_min=False):
    """Posición del actor para que el centro de la base de la malla caiga en (x, y)
    sobre el suelo. Compensa pivotes descentrados (típico de Sketchfab)."""
    mn, mx = get_bbox(key)
    sx, sy, sz = scale
    cx, cy = (mn.x + mx.x) / 2.0 * sx, (mn.y + mx.y) / 2.0 * sy
    r = math.radians(yaw)
    c, s = math.cos(r), math.sin(r)
    ox, oy = cx * c - cy * s, cx * s + cy * c
    if footprint_min:
        hx, hy = (mx.x - mn.x) / 2.0 * sx, (mx.y - mn.y) / 2.0 * sy
        pts = [(x, y)] + [(x + dx * c - dy * s, y + dx * s + dy * c)
                          for dx in (-hx, hx) for dy in (-hy, hy)]
        gz = ground_range(pts)[0]
    else:
        gz = ground(x, y)
    return V(x - ox, y - oy, gz - mn.z * sz - sink)


def inst(key, x, y, yaw, s, sink_frac=0.0):
    mn, mx = get_bbox(key)
    loc = grounded(key, x, y, yaw, (s, s, s), (mx.z - mn.z) * s * sink_frac)
    return unreal.Transform(location=loc, rotation=rot(yaw), scale=V(s, s, s))


def add_hism(actor):
    try:
        sds = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
        lib = unreal.SubobjectDataBlueprintFunctionLibrary
        handles = sds.k2_gather_subobject_data_for_instance(actor)
        params = unreal.AddNewSubobjectParams(
            parent_handle=handles[0],
            new_class=unreal.HierarchicalInstancedStaticMeshComponent,
            blueprint_context=None)
        res = sds.add_new_subobject(params)
        handle = res[0] if isinstance(res, (tuple, list)) else res
        comp = lib.get_object(lib.get_data(handle))
        if isinstance(comp, unreal.HierarchicalInstancedStaticMeshComponent):
            return comp
        warn("add_new_subobject no devolvió un HISM (%s)" % (res,))
    except Exception as exc:
        warn("no pude añadir HISM con SubobjectDataSubsystem", exc)
    return None


def hism_holder(label, folder, groups):
    """Un actor por zona con un HISM por malla. Si el HISM falla, cae a actores sueltos."""
    groups = dict((k, v) for k, v in groups.items() if v and k in C.meshes)
    if not groups:
        return None
    pts = [t.translation for v in groups.values() for t in v]
    center = V(sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts),
               sum(p.z for p in pts) / len(pts))
    holder = finish(spawn_class(unreal.StaticMeshActor, center), label + "_HISM", folder)
    for key, xforms in sorted(groups.items()):
        C.used_meshes.add(key)
        comp = add_hism(holder) if C.hism_ok else None
        if comp is None:
            C.hism_ok = False
            _fallback_actors(key, xforms, label, folder)
            continue
        comp.set_static_mesh(C.meshes[key])
        attempt(lambda: comp.set_mobility(unreal.ComponentMobility.STATIC))
        cs, ce = CULL.get(key, (0, 0))
        if not attempt(lambda: comp.set_cull_distances(cs, ce) or True):
            attempt(lambda: comp.set_editor_property("instance_start_cull_distance", cs))
            attempt(lambda: comp.set_editor_property("instance_end_cull_distance", ce))
        comp.set_collision_profile_name("BlockAll" if key in HISM_COLLIDE else "NoCollision")
        mat = HISM_MATERIAL.get(key)
        if mat in C.mats:
            comp.set_material(0, C.mats[mat])
        comp.add_instances(xforms, False, True)            # world space
        C.counts["instancias_hism"] += len(xforms)
    return holder


def _fallback_actors(key, xforms, label, folder):
    if not C.notes or "HISM" not in C.notes[-1]:
        C.notes.append("HISM no disponible: vegetación como actores sueltos (carpetas */SinHISM)")
    cs, ce = CULL.get(key, (0, 0))
    for i, t in enumerate(xforms):
        a = spawn_mesh(key, t.translation, t.rotation.rotator().yaw,
                       (t.scale3d.x, t.scale3d.y, t.scale3d.z),
                       "%s_%s_%03d" % (label, key, i), folder + "/SinHISM",
                       collision="BlockAll" if key in HISM_COLLIDE else "NoCollision")
        if a is not None and ce > 0:
            attempt(lambda: a.static_mesh_component.set_editor_property("ld_max_draw_distance", float(ce)))


def cliff_line(x0, y0, x1, y1, rng, out, spacing=650.0, jitter=150.0):
    length = math.hypot(x1 - x0, y1 - y0)
    n = max(1, int(length // spacing) + 1)
    px, py = (-(y1 - y0) / length, (x1 - x0) / length) if length > 0 else (0.0, 0.0)
    for i in range(n):
        t = (i + 0.5) / n
        j = rng.uniform(-jitter, jitter)
        x, y = x0 + (x1 - x0) * t + px * j, y0 + (y1 - y0) * t + py * j
        if not free(x, y, 250.0):
            continue
        key = rng.choice(("cliff_b", "cliff_d"))
        if key in C.meshes:
            out.setdefault(key, []).append(
                inst(key, x, y, rng.uniform(0.0, 360.0), rng.uniform(0.85, 1.25), 0.12))


def weighted(rng, table):
    return rng.choices([k for k, _ in table], weights=[w for _, w in table])[0]


# ================================================================== RUINAS ==
def place_ruin(kind, x, y, yaw, root, label):
    if kind not in C.meshes:
        return None
    scale = RUIN_SCALE[kind]
    mn, mx = get_bbox(kind)
    hx, hy = (mx.x - mn.x) / 2.0 * scale[0], (mx.y - mn.y) / 2.0 * scale[1]
    r = math.radians(yaw)
    ax = abs(math.cos(r)) * hx + abs(math.sin(r)) * hy
    ay = abs(math.sin(r)) * hx + abs(math.cos(r)) * hy
    if not free_rect(x, y, ax, ay):
        C.counts["ruinas_saltadas"] += 1
        return None
    loc = grounded(kind, x, y, yaw, scale, sink=10.0, footprint_min=True)
    a = spawn_mesh(kind, loc, yaw, scale, label, root + "/Ruinas", ["Ruina"])
    if kind in RUIN_PROXY:
        z0 = loc.z + mn.z * scale[2]
        box(x, y, 2 * hx, 2 * hy, z0 - 20.0, z0 + (mx.z - mn.z) * scale[2], yaw,
            label + "_Col", root + "/Colision", invisible=True)
    reserve(x, y, ax + 150.0, ay + 150.0)
    C.veg_spots.append((x, y, max(ax, ay) + 200.0))
    return a


# ================================================================= GAMEPLAY ==
def cleanup():
    old = [a for a in C.eas.get_all_level_actors() if AUTO_TAG in tags_of(a)]
    for a in old:
        C.eas.destroy_actor(a)
    return len(old)


def retag_groups(actors):
    changes = []
    for a in actors:
        tags = tags_of(a)
        if AUTO_TAG in tags:
            continue
        cname = a.get_class().get_name()
        if cname == "BP_Concha_C":
            rx, prefix = RE_PLAYA, "Playa"
        elif cname == "BPI_Interactable_C":
            rx, prefix = RE_BOTELLA, "Botella"
        else:
            continue
        y = a.get_actor_location().y
        gy, num = min(RETAG_GROUPS, key=lambda g: abs(g[0] - y))
        if abs(gy - y) > RETAG_TOLERANCE:
            continue                                  # p.ej. las de la playa 1
        want = "%s%d" % (prefix, num)
        new, replaced = [], False
        for t in tags:
            if rx.match(t):
                if not replaced:
                    new.append(want)
                    replaced = True
            else:
                new.append(t)
        if not replaced:
            new.append(want)
        if new != tags:
            attempt(lambda: a.modify())
            a.set_editor_property("tags", new)
            changes.append("%s: %s -> %s" % (attempt(a.get_actor_label, a.get_name()), tags, new))
    return changes


def collect_existing(actors):
    """Reserva lo que ya hay (para no taparlo) y busca BloqueoPlaya1 como plantilla."""
    template = None
    for a in actors:
        if AUTO_TAG in tags_of(a):
            continue
        cname = a.get_class().get_name()
        loc = a.get_actor_location()
        if cname in ("BP_Concha_C", "BPI_Interactable_C", "PlayerStart"):
            C.gameplay_pts.append((loc.x, loc.y))
            reserve(loc.x, loc.y, CLEAR_GAMEPLAY, CLEAR_GAMEPLAY)
        elif cname in ("StaticMeshActor", "BlockingVolume"):
            o, e = a.get_actor_bounds(False)
            if e.x < 20000 and e.y < 20000:
                reserve(o.x, o.y, e.x + 300.0, e.y + 300.0)
            if cname == "BlockingVolume" and "BloqueoPlaya1" in tags_of(a):
                template = a
                C.bloq_zc, C.bloq_h = o.z, 2.0 * e.z
    return template


def make_bloqueo(n, ya, yb, template):
    cy, length = (ya + yb) / 2.0, yb - ya
    center = V(X_COAST, cy, C.bloq_zc)
    vol, method = spawn_box_volume(unreal.BlockingVolume, center,
                                   (BLOQUEO_THICK, length, C.bloq_h), template)
    tags = ["BloqueoPlaya%d" % n]
    if vol is not None:
        finish(vol, "BloqueoPlaya%d" % n, "Gameplay/Bloqueos", tags)
        C.counts["bloqueo_" + method] += 1
    else:                                             # caja: el manager destruye por tag
        box(X_COAST, cy, BLOQUEO_THICK, length, C.bloq_zc - C.bloq_h / 2.0,
            C.bloq_zc + C.bloq_h / 2.0, 0.0, "BloqueoPlaya%d" % n, "Gameplay/Bloqueos",
            tags, invisible=True, editor_visible=True)
        C.counts["bloqueo_caja"] += 1
    reserve(X_COAST, cy, 300.0, length / 2.0)


def ensure_shells():
    have = dict((n, []) for n in BEACHES)
    bottles = Counter()
    for a in C.eas.get_all_level_actors():
        tags = tags_of(a)
        cname = a.get_class().get_name()
        for t in tags:
            m = RE_PLAYA.match(t)
            if cname == "BP_Concha_C" and m and int(m.group(1)) in have:
                loc = a.get_actor_location()
                have[int(m.group(1))].append((loc.x, loc.y))
            mb = RE_BOTELLA.match(t)
            if cname == "BPI_Interactable_C" and mb:
                bottles[int(mb.group(1))] += 1
    for n in BEACHES:
        if bottles[n] == 0:
            warn("la playa %d no tiene botella con tag Botella%d" % (n, n))
    cls = attempt(lambda: unreal.EditorAssetLibrary.load_blueprint_class(CONCHA_BP))
    if cls is None:
        warn("no se pudo cargar BP_Concha")
        return 0
    rng = random.Random("%d-conchas" % SEED)
    spawned = 0
    for n, b in sorted(BEACHES.items()):
        missing = SHELLS_PER_BEACH - len(have[n])
        if missing <= 0:
            continue
        y0, y1 = b["y"]
        yc = (y0 + y1) / 2.0
        cands = [(x, y0 + 800.0 + k * 450.0) for x in (30800.0, 31100.0)
                 for k in range(int((y1 - y0 - 1600.0) // 450.0) + 1)]
        cands.sort(key=lambda p: abs(p[1] - yc))
        for x, y in cands:
            if missing <= 0:
                break
            if any(math.hypot(x - px, y - py) < 300.0 for px, py in have[n] + C.gameplay_pts):
                continue
            a = spawn_class(cls, V(x, y, ground(x, y) + 30.0), rng.uniform(0.0, 360.0))
            finish(a, "Playa%d_Concha_%d" % (n, len(have[n]) + 1), "Gameplay/Conchas", ["Playa%d" % n])
            have[n].append((x, y))
            reserve(x, y, 300.0, 300.0)
            missing -= 1
            spawned += 1
        if missing > 0:
            warn("playa %d: no encontré sitio para %d conchas" % (n, missing))
    return spawned


# ==================================================================== AGUA ==
def build_water():
    cx, cy = sum(WATER_X) / 2.0, sum(WATER_Y) / 2.0
    corners = ((WATER_X[0], WATER_Y[0]), (WATER_X[1], WATER_Y[0]),
               (WATER_X[1], WATER_Y[1]), (WATER_X[0], WATER_Y[1]))
    mode = None
    if WATER_MODE == "lake" and hasattr(unreal, "WaterBodyLake"):
        made = []
        try:
            zone = spawn_class(unreal.WaterZone, V(cx, cy, WATER_Z))
            made.append(zone)
            ext = unreal.Vector2D(WATER_X[1] - WATER_X[0] + 4000.0, WATER_Y[1] - WATER_Y[0] + 4000.0)
            if not attempt(lambda: zone.set_zone_extent(ext) or True):
                zone.set_editor_property("zone_extent", ext, unreal.PropertyAccessChangeNotifyMode.ALWAYS)
            attempt(lambda: zone.set_editor_property("overlap_priority", 10))
            finish(zone, "Agua_WaterZone", "Agua")

            lake = spawn_class(unreal.WaterBodyLake, V(cx, cy, WATER_Z))
            made.append(lake)
            wbc = lake.get_water_body_component()
            wbc.set_editor_property("affects_landscape", False)   # no esculpe tu terreno
            sp = lake.get_water_spline()
            sp.clear_spline_points(False)
            for x, y in corners:
                sp.add_spline_point(V(x, y, WATER_Z), unreal.SplineCoordinateSpace.WORLD, False)
            for i in range(len(corners)):
                sp.set_spline_point_type(i, unreal.SplinePointType.LINEAR, False)
            sp.set_closed_loop(True, False)
            sp.update_spline()
            # fuerza el PostEditChange para que el cuerpo de agua se regenere con la spline nueva
            wbc.set_editor_property("affects_landscape", False,
                                    unreal.PropertyAccessChangeNotifyMode.ALWAYS)
            finish(lake, "Agua_Lago", "Agua")
            mode = "lake (WaterBodyLake + WaterZone propio)"
        except Exception as exc:
            warn("WaterBodyLake falló, uso el plano", exc)
            for a in made:
                attempt(lambda: C.eas.destroy_actor(a))
    if mode is None:
        spawn_mesh("plane", V(cx, cy, WATER_Z), 0.0,
                   ((WATER_X[1] - WATER_X[0]) / 100.0, (WATER_Y[1] - WATER_Y[0]) / 100.0, 1.0),
                   "Agua_Plano", "Agua", material="mat_water", collision="NoCollision")
        mode = "plane (plano con MI_Adv_MM_Water_Single_Layer_Island)"
    C.notes.append("Agua: " + mode)

    if ADD_SWIM_VOLUME:
        size = (WATER_X[1] - WATER_X[0], WATER_Y[1] - WATER_Y[0], 600.0)
        pv, method = spawn_box_volume(unreal.PhysicsVolume, V(cx, cy, WATER_Z - 300.0), size)
        if pv is not None:
            pv.set_editor_property("water_volume", True)
            finish(pv, "Agua_VolumenNado", "Agua")
            C.notes.append("Nado: PhysicsVolume (Water Volume) creado por %s" % method)
        else:
            warn("no pude crear el PhysicsVolume de nado (brush vacío desde Python). "
                 "Si el personaje no nada, pon uno a mano: X %d-%d, Y %d-%d, Z %d-%d, Water Volume ON"
                 % (WATER_X[0], WATER_X[1], WATER_Y[0], WATER_Y[1], WATER_Z - 600, WATER_Z))

    wall_proxy(X_SEA_WALL - LIMIT_THICK, X_SEA_WALL, WATER_Y[0], WATER_Y[1], "MuroMar_Col", "Agua")


# ================================================================== PLAYAS ==
def build_beach(n, b, template):
    rng = random.Random("%d-playa-%d" % (SEED, n))
    folder = "Playa%d" % n
    y0, y1 = b["y"]
    yc = (y0 + y1) / 2.0
    if b["entry"]:
        e0, e1 = b["entry"]
        reserve(X_COAST, (e0 + e1) / 2.0, 600.0, (e1 - e0) / 2.0 + 100.0)
        make_bloqueo(n, e1, y1, template)
        ey = (e0 + e1) / 2.0
        trigger_box(X_COAST, ey, ground(X_COAST, ey) + 250.0, (500.0, (e1 - e0) / 2.0, 250.0),
                    "TriggerNuevaPlaya%d" % n, "Gameplay/NuevaPlaya",
                    ["TriggerNuevaPlaya", "Playa%d" % n])
    trigger_box((X_SEA_WALL + X_DEEP) / 2.0, yc, WATER_Z - 125.0,
                ((X_DEEP - X_SEA_WALL) / 2.0, (y1 - y0) / 2.0, 175.0),
                "ZonaTiburon%d" % n, "Gameplay/Tiburon", ["ZonaTiburon", "Playa%d" % n])

    rocks = {}
    for yend, sign in ((y0, 1.0), (y1, -1.0)):
        for _ in range(6):
            x, y = rng.uniform(28600.0, 31300.0), yend + sign * rng.uniform(300.0, 1600.0)
            if not free(x, y, 250.0):
                continue
            key = rng.choice(("rock02", "rock04", "rock07", "rg01a", "rg02b"))
            if key in C.meshes:
                rocks.setdefault(key, []).append(
                    inst(key, x, y, rng.uniform(0.0, 360.0), rng.uniform(0.7, 1.2), 0.25))
    hism_holder("Playa%d_Rocas" % n, folder + "/Rocas", rocks)

    placed, tries = 0, 0
    while placed < 5 and tries < 60:
        tries += 1
        x, y = rng.uniform(30900.0, 31300.0), rng.uniform(y0 + 600.0, y1 - 600.0)
        if not free(x, y, 150.0):
            continue
        C.palms.append((x, y, rng.uniform(0.0, 360.0), rng.uniform(0.85, 1.15)))
        reserve(x, y, 150.0, 150.0)
        placed += 1


def build_headland(yr, beach_n, idx):
    rng = random.Random("%d-cabo-%d" % (SEED, idx))
    folder = "Playa%d/Cabo" % beach_n
    ya, yb = yr
    wall_proxy(X_SEA_WALL - LIMIT_THICK, X_COAST, ya, yb, "Cabo%d_Col" % idx, folder)
    cliffs = {}
    for yface in (ya + 350.0, yb - 350.0):
        cliff_line(X_SEA_WALL + 300.0, yface, X_COAST - 300.0, yface, rng, cliffs)
    if yb - ya > 1400.0:
        cliff_line(X_COAST - 350.0, ya + 700.0, X_COAST - 350.0, yb - 700.0, rng, cliffs)
    hism_holder("Cabo%d" % idx, folder, cliffs)


# ================================================================= CAMINOS ==
def trap_indices(n, k):
    if k <= 0 or n < 3:
        return set()
    return set(int(round(1 + (n - 1) * (j + 1) / (k + 1.0))) for j in range(k)) - {1, n}


def build_camino(n, cfg):
    rng = random.Random("%d-camino-%d" % (SEED, n))
    root = "Camino%d" % n
    y0, y1 = cfg["y"]
    wy, size = cfg["wall_y"], cfg["size"]

    # --- Muralla transversal, por tramos de 10 m: nunca queda a menos de 2,5 m del
    #     suelo de al lado (así no se puede saltar desde un terreno más alto).
    gc = ground(X_CLIMB, wy - WALL_THICK)
    top_climb = gc + cfg["height"]
    segs, x = [], X_COAST
    while x < X_INLAND - 1.0:
        xe = min(x + 1000.0, X_INLAND)
        gmin, gmax = ground_range([(xx, yy) for xx in (x, (x + xe) / 2.0, xe)
                                   for yy in (wy - WALL_THICK / 2.0 - 300.0, wy + WALL_THICK / 2.0 + 300.0)])
        top = max(top_climb, gmax + WALL_ANTI_BYPASS)
        if segs and abs(segs[-1][3] - top) < 1.0:
            segs[-1][1], segs[-1][2] = xe, min(segs[-1][2], gmin - 50.0)
        else:
            segs.append([x, xe, gmin - 50.0, top])
        x = xe
    for i, (xa, xb, zb, zt) in enumerate(segs):
        box((xa + xb) / 2.0, wy, xb - xa, WALL_THICK, zb, zt, 0.0,
            "%s_Muralla_%02d" % (root, i), root + "/Muralla", ["Muralla", root], material="mat_wall")
        if xa <= X_CLIMB <= xb:
            top_climb = zt                            # la subida apunta a la altura real
    reserve((X_COAST + X_INLAND) / 2.0, wy, (X_INLAND - X_COAST) / 2.0, WALL_THICK / 2.0 + 300.0)

    # --- Plataformas (lado A) hasta la cima de la muralla
    h_eff = top_climb - gc
    n_plat = max(2, int(math.ceil(h_eff / MAX_RISE - 1e-6)))
    rise = h_eff / n_plat
    traps = trap_indices(n_plat, cfg["traps"])
    plats, y_cursor = [], wy - WALL_THICK / 2.0
    for i in range(n_plat, 0, -1):
        yc = y_cursor - rng.uniform(*cfg["gap"]) - size / 2.0
        xc = X_CLIMB + (0.3 * size if i % 2 else -0.3 * size)
        plats.append((i, xc, yc, gc + rise * i))
        y_cursor = yc - size / 2.0
    plats.reverse()
    first_y = plats[0][2]
    for i, xc, yc, top in plats:
        if i in traps:
            box(xc, yc, size, size, top - TRAP_THICK, top, 0.0, "%s_Trampilla_%02d" % (root, i),
                root + "/Trampillas", ["Trampilla", root], material="mat_trap")
            trigger_box(xc, yc, top + 70.0, (size / 2.0 - 20.0, size / 2.0 - 20.0, 70.0),
                        "%s_TrampillaTrigger_%02d" % (root, i), root + "/Trampillas",
                        ["TrampillaTrigger", root])
        else:
            gz = ground_range([(xc - size / 2.0, yc - size / 2.0), (xc + size / 2.0, yc + size / 2.0),
                               (xc - size / 2.0, yc + size / 2.0), (xc + size / 2.0, yc - size / 2.0)])[0]
            box(xc, yc, size, size, gz - 20.0, top, 0.0, "%s_Plataforma_%02d" % (root, i),
                root + "/Plataformas", ["Plataforma", root], material="mat_platform")
    y_start = first_y - size / 2.0 - 300.0
    reserve(X_CLIMB, (y_start + wy) / 2.0, 0.8 * size + 400.0, (wy - y_start) / 2.0)

    # --- Escalera (lado B): peldaños de <= 40 cm, se baja andando
    m = max(2, int(math.ceil(h_eff / STAIR_RISE - 1e-6)))
    r = h_eff / m
    y_b = wy + WALL_THICK / 2.0
    for j in range(1, m):
        yc = y_b + STAIR_RUN * (j - 0.5)
        box(X_CLIMB, yc, STAIR_WIDTH, STAIR_RUN, ground(X_CLIMB, yc) - 20.0, top_climb - r * j, 0.0,
            "%s_Escalon_%02d" % (root, j), root + "/Plataformas", ["Escalera", root],
            material="mat_stairs")
    y_end = y_b + STAIR_RUN * (m - 1)
    reserve(X_CLIMB, (y_b + y_end) / 2.0 + 150.0, STAIR_WIDTH / 2.0 + 400.0, (y_end - y_b) / 2.0 + 450.0)

    # --- Límites de la celda (interior + pared con la celda siguiente)
    lim = {}
    wall_proxy(X_INLAND, X_INLAND + LIMIT_THICK, y0, y1, root + "_Interior_Col", root + "/Colision")
    cliff_line(X_INLAND + 350.0, y0 + 300.0, X_INLAND + 350.0, y1 - 300.0, rng, lim)
    wall_proxy(X_COAST, X_INLAND, y1 - LIMIT_THICK / 2.0, y1 + LIMIT_THICK / 2.0,
               root + "_Celda_Col", root + "/Colision")
    cliff_line(X_COAST + 1200.0, y1, X_INLAND - 300.0, y1, rng, lim)
    if n == 1:
        wall_proxy(X_COAST, X_INLAND, Y_MIN - LIMIT_THICK, Y_MIN, root + "_Borde_Col", root + "/Colision")
        cliff_line(X_COAST + 600.0, Y_MIN, X_INLAND - 300.0, Y_MIN, rng, lim)
    hism_holder(root + "_Limites", root + "/Limites", lim)
    C.veg_lines += [((X_INLAND - 600.0, y0 + 500.0), (X_INLAND - 600.0, y1 - 500.0)),
                    ((X_COAST + 1200.0, y1 - 600.0), (X_INLAND - 600.0, y1 - 600.0)),
                    ((X_COAST + 1200.0, y1 + 600.0), (X_INLAND - 600.0, y1 + 600.0)),
                    ((X_COAST + 900.0, wy - 650.0), (X_INLAND - 600.0, wy - 650.0)),
                    ((X_COAST + 900.0, wy + 650.0), (X_INLAND - 600.0, wy + 650.0))]

    # --- Ruinas (zona A): puerta, "calle" hacia la subida, columnas y un landmark
    beach = BEACHES[n]
    exit_mid = sum(beach["y"]) / 2.0 if beach["entry"] is None else (beach["entry"][1] + beach["y"][1]) / 2.0
    gx, gy = X_COAST + 2200.0, exit_mid
    sx, sy = X_CLIMB, first_y - size / 2.0 - 900.0
    dx, dy = sx - gx, sy - gy
    length = max(math.hypot(dx, dy), 1.0)
    px, py = -dy / length, dx / length
    ang = math.degrees(math.atan2(dy, dx))
    place_ruin("arch", gx, gy, 90.0, root, root + "_Puerta")
    k = 0
    for t in (0.3, 0.55, 0.8):
        for side in (-1.0, 1.0):
            k += 1
            place_ruin("wall", gx + dx * t + px * side * 800.0, gy + dy * t + py * side * 800.0,
                       ang + rng.uniform(-6.0, 6.0), root, "%s_Muro_%02d" % (root, k))
    for i, t in enumerate((0.2, 0.5, 0.85)):
        side, off = rng.choice((-1.0, 1.0)), rng.uniform(1300.0, 1700.0)
        place_ruin("column", gx + dx * t + px * side * off, gy + dy * t + py * side * off,
                   rng.uniform(0.0, 360.0), root, "%s_Columna_%02d" % (root, i + 1))
    zone_mid = (y0 + wy) / 2.0
    place_ruin("castle", X_INLAND - 2600.0, -8500.0 if n == 1 else zone_mid,
               rng.uniform(0.0, 360.0), root, root + "_Landmark")
    place_ruin("pillar", X_CLIMB + 1900.0, first_y - 800.0, rng.uniform(0.0, 360.0), root, root + "_Pilar")
    if n in (2, 4):
        place_ruin("window", X_COAST + 5200.0, zone_mid + 1500.0, 90.0 + rng.uniform(-10.0, 10.0),
                   root, root + "_Fachada")
    if n in (3, 5):
        place_ruin("colonnade", 40500.0, zone_mid - 1500.0, rng.uniform(0.0, 180.0), root, root + "_Arcada")
    # zona B: dos columnas marcando la entrada a la playa siguiente
    e0, e1 = BEACHES[n + 1]["entry"]
    place_ruin("column", X_COAST + 800.0, e0 + 300.0, 0.0, root, root + "_PortalA")
    place_ruin("column", X_COAST + 800.0, e1 - 300.0, 0.0, root, root + "_PortalB")


def build_final():
    rng = random.Random("%d-final" % SEED)
    root = "Final"
    y0, y1 = FINAL_Y
    fx, fy = FINAL_CENTER
    gz = ground(fx, fy)
    lim = {}
    wall_proxy(X_INLAND, X_INLAND + LIMIT_THICK, y0, y1, "Final_Interior_Col", root + "/Colision")
    wall_proxy(X_COAST, X_INLAND, Y_MAX, Y_MAX + LIMIT_THICK, "Final_Borde_Col", root + "/Colision")
    reserve(fx, fy, 450.0, 450.0)
    cliff_line(X_INLAND + 350.0, y0 + 300.0, X_INLAND + 350.0, y1 - 300.0, rng, lim)
    cliff_line(X_COAST + 600.0, Y_MAX, X_INLAND - 300.0, Y_MAX, rng, lim)
    hism_holder("Final_Limites", root + "/Limites", lim)
    C.veg_lines += [((X_INLAND - 600.0, y0 + 500.0), (X_INLAND - 600.0, y1 - 500.0)),
                    ((X_COAST + 1200.0, Y_MAX - 600.0), (X_INLAND - 600.0, Y_MAX - 600.0))]
    box(fx, fy, 800.0, 800.0, gz - 20.0, gz + 40.0, 0.0, "Final_Estrado", root + "/Plaza",
        ["Final"], material="mat_dais")
    for i, (ox, oy) in enumerate(((-750.0, -750.0), (750.0, -750.0), (-750.0, 750.0), (750.0, 750.0))):
        place_ruin("column", fx + ox, fy + oy, rng.uniform(0.0, 360.0), root, "Final_Columna_%d" % (i + 1))
    place_ruin("colonnade", X_INLAND - 2500.0, fy, 90.0, root, "Final_Arcada")
    place_ruin("arch", X_COAST + 2200.0, (BEACHES[6]["entry"][1] + BEACHES[6]["y"][1]) / 2.0,
               90.0, root, "Final_Puerta")
    trigger_box(fx, fy, gz + 190.0, (400.0, 400.0, 150.0), "Final_Trigger", "Gameplay/Final", ["Final"])


# ============================================================== VEGETACIÓN ==
def scatter_vegetation():
    rng = random.Random("%d-veg" % SEED)
    groups = {}

    def add(key, x, y):
        if key not in C.meshes:
            return
        lo, hi = SCALE_RANGE.get(key, (0.8, 1.3))
        groups.setdefault(key, []).append(inst(key, x, y, rng.uniform(0.0, 360.0), rng.uniform(lo, hi), 0.03))

    for (x0, y0), (x1, y1) in C.veg_lines:
        n = int(math.hypot(x1 - x0, y1 - y0) // 900.0)
        for i in range(n):
            t = (i + rng.random()) / max(n, 1)
            x = x0 + (x1 - x0) * t + rng.uniform(-250.0, 250.0)
            y = y0 + (y1 - y0) * t + rng.uniform(-250.0, 250.0)
            if x < 31000.0 or not free(x, y, 150.0):
                continue
            add(weighted(rng, BUSHES), x, y)
            if rng.random() < 0.35:
                add(weighted(rng, SMALL_ROCKS), x + rng.uniform(-200.0, 200.0), y + rng.uniform(-200.0, 200.0))
    for x, y, rad in C.veg_spots:
        for k in range(3):
            a = rng.uniform(0.0, 2.0 * math.pi)
            d = rad + rng.uniform(100.0, 400.0)
            px, py = x + math.cos(a) * d, y + math.sin(a) * d
            if px < 31000.0 or not free(px, py, 100.0):
                continue
            add(weighted(rng, BUSHES if k < 2 else SMALL_ROCKS), px, py)
    hism_holder("Vegetacion", "Vegetacion", groups)

    trunks, crowns = [], []
    for x, y, yaw, s in C.palms:
        g, h = ground(x, y), 650.0 * s
        trunks.append(unreal.Transform(location=V(x, y, g - 20.0), rotation=rot(yaw), scale=V(0.7, 0.7, h / 100.0)))
        crowns.append(unreal.Transform(location=V(x, y, g + h - 60.0), rotation=rot(yaw),
                                       scale=V(3.5 * s, 3.5 * s, 1.4 * s)))
    hism_holder("Palmeras_PLACEHOLDER", "Vegetacion/Palmeras_PLACEHOLDER", {"capsule": trunks, "sphere": crowns})


# ==================================================================== MAIN ==
def no_simple_collision_report():
    smes = attempt(lambda: unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem))
    if smes is None:
        return []
    out = []
    for key in sorted(C.used_meshes):
        mesh = C.meshes.get(key)
        cnt = attempt(lambda: smes.get_simple_collision_count(mesh))
        if mesh is not None and cnt == 0:
            out.append(mesh.get_path_name())
    return out


def build(task):
    task.enter_progress_frame(1, "Borrando el AutoBlockout anterior...")
    removed = cleanup()
    actors = list(C.eas.get_all_level_actors())
    C.ignore = [a for a in actors if not isinstance(a, unreal.LandscapeProxy)]

    task.enter_progress_frame(1, "Tags y reservas...")
    changes = retag_groups(actors) if RETAG_GRUPOS_EXISTENTES else []
    template = collect_existing(actors)
    if template is None:
        warn("no encuentro el BlockingVolume con tag BloqueoPlaya1 (plantilla de bloqueos)")

    task.enter_progress_frame(1, "Agua...")
    build_water()

    task.enter_progress_frame(1, "Playas y cabos...")
    for n, b in sorted(BEACHES.items()):
        build_beach(n, b, template)
    for idx, (yr, bn) in enumerate(HEADLANDS):
        build_headland(yr, bn, idx)

    for n, cfg in sorted(CAMINOS.items()):
        task.enter_progress_frame(1, "Camino %d..." % n)
        build_camino(n, cfg)

    task.enter_progress_frame(1, "Plaza final, conchas y vegetación...")
    build_final()
    shells = ensure_shells()
    scatter_vegetation()
    return removed, changes, shells


def main():
    C.world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    level = C.world.get_name() if C.world else None
    if level not in ALLOWED_LEVELS:
        unreal.log_error("[AutoBlockout] Nivel abierto '%s'. Solo trabajo sobre %s. No hago nada."
                         % (level, ", ".join(ALLOWED_LEVELS)))
        return
    C.eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)

    for key, path in ASSETS.items():
        obj = attempt(lambda: unreal.load_asset(path))
        if obj is None:
            C.missing.append(path)
        elif isinstance(obj, unreal.StaticMesh):
            C.meshes[key] = obj
        elif isinstance(obj, unreal.MaterialInterface):
            C.mats[key] = obj
    if "cube" not in C.meshes:
        unreal.log_error("[AutoBlockout] Falta Shape_Cube; sin él no hay blockout.")
        return

    with unreal.ScopedEditorTransaction("Soledad AutoBlockout"):
        with unreal.ScopedSlowTask(10, "AutoBlockout...") as task:
            task.make_dialog(False)
            removed, changes, shells = build(task)

    log = unreal.log
    log("[AutoBlockout] ===== OK en %s =====" % level)
    log("[AutoBlockout] Borrados de la vez anterior: %d" % removed)
    log("[AutoBlockout] Actores por carpeta: %s" % dict(
        (k, v) for k, v in sorted(C.counts.items()) if not k.startswith(("instancias", "bloqueo", "ruinas"))))
    log("[AutoBlockout] Instancias HISM: %d · Ruinas saltadas por falta de sitio: %d"
        % (C.counts["instancias_hism"], C.counts["ruinas_saltadas"]))
    log("[AutoBlockout] Bloqueos 2-6: spawn %d · duplicado %d · caja %d"
        % (C.counts["bloqueo_spawn"], C.counts["bloqueo_duplicado"], C.counts["bloqueo_caja"]))
    log("[AutoBlockout] Retag (%d cambios):" % len(changes))
    for c in changes:
        log("    " + c)
    log("[AutoBlockout] Conchas añadidas: %d" % shells)
    for n in C.notes:
        log("[AutoBlockout] " + n)
    if C.missing:
        unreal.log_warning("[AutoBlockout] Assets que no cargan: %s" % ", ".join(C.missing))
    no_col = no_simple_collision_report()
    if no_col:
        log("[AutoBlockout] Mallas usadas SIN colisión simple (las tapan cajas invisibles):")
        for p in no_col:
            log("    " + p)
    log("[AutoBlockout] Avisos: %d. Ctrl+Z deshace todo. El nivel NO se ha guardado." % len(C.warnings))


main()
