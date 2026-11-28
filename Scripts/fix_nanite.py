# -*- coding: utf-8 -*-
"""
Soledad y el Mar — fix_nanite.py (OPCIONAL, lo ejecutas tú cuando decidas).

Activa Nanite en las StaticMesh pesadas que no lo tienen:
  - las que se llamen como FORCE_NAMES (searsia_burchellii*, SM_Grass_Clump_A)
  - y cualquier otra de más de THRESHOLD triángulos.

POR DEFECTO SOLO LISTA (APPLY = False): no cambia nada, te enseña qué cambiaría.
Con APPLY = True modifica y GUARDA esos .uasset (saldrán en git como modificados).

USO (Output Log en modo Cmd):
  py "C:/Users/jonyc/Desktop/SOLEDADES/SOLEDADUE5/Scripts/fix_nanite.py"
"""

import unreal

APPLY = False
THRESHOLD = 100000
FORCE_NAMES = ("searsia_burchellii", "SM_Grass_Clump_A")
SKIP_PREFIXES = ("/Game/__ExternalActors__", "/Game/__ExternalObjects__", "/Game/Developers")
# En vegetación activa también "Preserve Area" (recomendado para follaje con Nanite)
FOLIAGE_HINTS = ("grass", "searsia", "shrub", "bush", "flower", "heliophila",
                 "dandelion", "foliage", "tree", "palm", "fern")


def attempt(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def blend_modes(sm):
    out = set()
    for m in attempt(lambda: list(sm.get_editor_property("static_materials")), []):
        mi = attempt(lambda: m.get_editor_property("material_interface"))
        base = attempt(lambda: mi.get_base_material()) if mi else None
        bm = attempt(lambda: base.get_editor_property("blend_mode")) if base else None
        if bm is not None:
            out.add(getattr(bm, "name", str(bm)).replace("BLEND_", ""))
    return out


def find_candidates():
    ar = unreal.AssetRegistryHelpers.get_asset_registry()
    attempt(lambda: ar.search_all_assets(True))
    out = []
    for ad in ar.get_assets_by_path("/Game", recursive=True):
        pkg = str(ad.package_name)
        if pkg.startswith(SKIP_PREFIXES):
            continue
        cls = attempt(lambda: str(ad.asset_class_path.asset_name)) or attempt(lambda: str(ad.asset_class))
        if cls != "StaticMesh":
            continue
        sm = unreal.load_asset("%s.%s" % (pkg, ad.asset_name))
        if sm is None:
            continue
        nan = attempt(lambda: sm.get_editor_property("nanite_settings"))
        if nan is None or attempt(lambda: nan.enabled, False):
            continue
        tris = attempt(lambda: sm.get_num_triangles(0), 0) or 0
        name = str(ad.asset_name)
        forced = any(k.lower() in name.lower() for k in FORCE_NAMES)
        if forced or tris > THRESHOLD:
            out.append({"mesh": sm, "path": sm.get_path_name(), "name": name, "tris": tris,
                        "forced": forced, "blend": blend_modes(sm),
                        "foliage": any(h in pkg.lower() for h in FOLIAGE_HINTS)})
    out.sort(key=lambda c: -c["tris"])
    return out


def enable_nanite(c, smes):
    sm = c["mesh"]
    settings = sm.get_editor_property("nanite_settings")
    settings.enabled = True
    if c["foliage"]:
        attempt(lambda: settings.set_editor_property("preserve_area", True))
    done = smes is not None and attempt(lambda: smes.set_nanite_settings(sm, settings, True) or True)
    if not done:
        sm.set_editor_property("nanite_settings", settings, unreal.PropertyAccessChangeNotifyMode.ALWAYS)
    return unreal.EditorAssetLibrary.save_loaded_asset(sm, False)


def main():
    cands = find_candidates()
    log = unreal.log
    log("[fix_nanite] %d mallas sin Nanite que cumplen el criterio (> %d tris o forzadas):"
        % (len(cands), THRESHOLD))
    for c in cands:
        notes = []
        if c["forced"]:
            notes.append("forzada por nombre")
        if c["foliage"]:
            notes.append("follaje: Preserve Area")
        if c["blend"] & {"TRANSLUCENT", "ADDITIVE", "MODULATE"}:
            notes.append("OJO material translúcido: Nanite no lo soporta, se quedará con fallback")
        elif "MASKED" in c["blend"]:
            notes.append("masked: soportado, algo más caro")
        log("    %9d tris  %s%s" % (c["tris"], c["path"], ("  (" + "; ".join(notes) + ")") if notes else ""))
    if not APPLY:
        log("[fix_nanite] VISTA PREVIA: no he cambiado nada. Pon APPLY = True arriba y relánzalo para aplicar.")
        return
    smes = attempt(lambda: unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem))
    ok, fail = 0, []
    with unreal.ScopedSlowTask(len(cands), "Activando Nanite...") as task:
        task.make_dialog(True)
        for c in cands:
            if task.should_cancel():
                break
            task.enter_progress_frame(1, c["name"])
            try:
                if enable_nanite(c, smes):
                    ok += 1
                else:
                    fail.append(c["path"] + " (no se pudo guardar)")
            except Exception as exc:
                fail.append("%s (%s)" % (c["path"], exc))
    log("[fix_nanite] Nanite activado y guardado en %d mallas." % ok)
    for f in fail:
        unreal.log_warning("[fix_nanite] Falló: " + f)


main()
