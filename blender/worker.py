"""Generic job worker: runs a job's features with ifcopenshell.api inside headless Blender and writes native.json.

The supervisor stages everything into the attempt folder first (job.json, inputs/*). This script only reads there and
writes there; it never touches the user's source files. Exit 0 = features ran (verification is a separate process).
"""
import importlib
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stepparts  # noqa: E402
from common import Measured, Resolver, cli, matrix_mm, placement, progress, quantify, quantities_si, write_json  # noqa: E402

START = time.time()
folder, job = cli()
native = {"status": "FAIL", "stage": "precondition", "job_id": job["job_id"]}
try:
    import ifcopenshell
    import ifcopenshell.api as api
    import ifcopenshell.util.element as ue
    import ifcopenshell.util.representation as ur
    for mod in ("project", "unit", "context", "root", "aggregate", "spatial", "geometry", "pset"):
        importlib.import_module(f"ifcopenshell.api.{mod}")
    import elements  # noqa: E402  (needs ifcopenshell, so imported here)
    import dormerparts  # noqa: E402
    import pipework  # noqa: E402
    from elements import curved_quantities, railing_length, ramp_quantities  # noqa: E402
    native["ifcopenshell"] = ifcopenshell.version
except Exception as exc:  # Bonsai/IfcOpenShell missing: the host is not ready
    native["error"] = f"{type(exc).__name__}: {exc}"
    write_json(folder / "native.json", native)
    raise SystemExit(3)

inputs = folder / "inputs"
aliases, removed, ifc = {}, [], None
base_roots = set()  # entity ids already in an opened base model
res = Resolver(None, job["parameters"], aliases)  # numbers/params work before the model exists (new_project)


def body_context(f):
    ctx = ur.get_context(f, "Model", "Body", "MODEL_VIEW")
    if ctx is None:
        model = ur.get_context(f, "Model") or api.context.add_context(f, context_type="Model")
        ctx = api.context.add_context(f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=model)
    return ctx


def op_new_project(f_):
    global ifc
    ifc = api.project.create_file(version=f_.get("schema", "IFC4"))
    aliases["project"] = api.root.create_entity(ifc, ifc_class="IfcProject", name=f_["name"])
    api.unit.assign_unit(ifc, units=[api.unit.add_si_unit(ifc, unit_type="LENGTHUNIT", prefix="MILLI"),
                                     api.unit.add_si_unit(ifc, unit_type="AREAUNIT"),
                                     api.unit.add_si_unit(ifc, unit_type="VOLUMEUNIT")])
    elements.declare_radians(ifc)
    aliases["body"] = body_context(ifc)
    if "true_north_deg" in f_:  # anticlockwise from +Y, as IfcOpenShell defines it
        import ifcopenshell.api.georeference  # noqa: F401  (loads api.georeference)
        api.georeference.edit_true_north(ifc, true_north=float(res.value(f_["true_north_deg"])))
    aliases["site"] = api.root.create_entity(ifc, ifc_class="IfcSite", name=f_.get("site", "Site"))
    aliases["building"] = api.root.create_entity(ifc, ifc_class="IfcBuilding", name=f_.get("building", "Building"))
    api.aggregate.assign_object(ifc, relating_object=aliases["project"], products=[aliases["site"]])
    api.aggregate.assign_object(ifc, relating_object=aliases["site"], products=[aliases["building"]])
    for s in f_.get("storeys", []):
        st = api.root.create_entity(ifc, ifc_class="IfcBuildingStorey", name=s["name"])
        elevation = float(res.value(s["elevation_mm"]))
        api.geometry.edit_object_placement(ifc, product=st, matrix=matrix_mm([0, 0, elevation]), is_si=True)
        st.Elevation = elevation
        api.aggregate.assign_object(ifc, relating_object=aliases["building"], products=[st])
        if "as" in s:
            aliases[s["as"]] = st


def op_open_model(f_):
    global ifc
    path = inputs / f"{f_['dependency']}.ifc"
    ifc = ifcopenshell.open(str(path))
    native["base_schema"] = ifc.schema
    projects = ifc.by_type("IfcProject")
    if len(projects) != 1:
        raise ValueError(f"base model has {len(projects)} IfcProject entities, expected 1")
    aliases["project"] = projects[0]
    aliases["body"] = body_context(ifc)
    base_roots.update(e.id() for e in ifc.by_type("IfcRoot"))
    for cls, name in (("IfcSite", "site"), ("IfcBuilding", "building")):
        found = ifc.by_type(cls)
        if len(found) == 1:
            aliases[name] = found[0]


def op_api(f_):
    module, fn = f_["call"].split(".")
    func = getattr(importlib.import_module(f"ifcopenshell.api.{module}"), fn)
    result = func(ifc, **res.value(f_.get("args", {})))
    if "as" in f_:
        if result is None:
            raise ValueError(f"{f_['call']} returned nothing to name as '{f_['as']}'")
        aliases[f_["as"]] = result


def op_place(f_):
    el = res.element(f_["element"])
    api.geometry.edit_object_placement(ifc, product=el, matrix=placement(res, f_), is_si=True)


def op_pset(f_):
    el = res.element(f_["element"])
    existing = ue.get_pset(el, f_["name"])
    pset = ifc.by_id(existing["id"]) if existing else api.pset.add_pset(ifc, product=el, name=f_["name"])
    api.pset.edit_pset(ifc, pset=pset, properties=res.value(f_["properties"]))


_geom_cache = {}


def step_geometry(dep):
    """The sidecar's geometry for `dep`, converted from mm to the model's length unit (e.g. metres in many exports)."""
    import ifcopenshell.api.unit
    import ifcopenshell.util.unit as uu
    if dep in _geom_cache:
        return _geom_cache[dep]
    geom = ifcopenshell.open(str(inputs / f"{dep}.geom.ifc"))
    scale = uu.calculate_unit_scale(ifc)  # metres per model unit
    if abs(scale - 0.001) > 1e-12:
        if not geom.by_type("IfcProject"):  # the sidecar writes bare geometry in mm: declare that, then convert
            api.root.create_entity(geom, ifc_class="IfcProject", name="step geometry")
            api.unit.assign_unit(geom, units=[api.unit.add_si_unit(geom, unit_type="LENGTHUNIT", prefix="MILLI")])
        target = uu.get_full_unit_name(uu.get_project_unit(ifc, "LENGTHUNIT"))
        geom = uu.convert_file_length_units(geom, target)  # keeps entity ids, so facts' item ids stay valid
        native.setdefault("unit_conversions", {})[dep] = f"mm -> {target}"
    _geom_cache[dep] = geom
    return geom


def copy_item(item, memo):
    """ifc.add() refuses instances from another schema (the sidecar writes IFC4). The faceted solid's entities
    (IfcFacetedBrep, IfcClosedShell, IfcFace, IfcFaceOuterBound, IfcPolyLoop, IfcCartesianPoint) are identical in
    IFC2X3, so rebuild them attribute by attribute; shared points stay shared through `memo`."""
    def conv(value):
        if isinstance(value, ifcopenshell.entity_instance):
            return copy_item(value, memo)
        if isinstance(value, (tuple, list)):
            return [conv(x) for x in value]
        return value

    key = item.id()
    if key not in memo:
        memo[key] = ifc.create_entity(item.is_a(), *[conv(a) for a in item])
    return memo[key]


def step_facts(dep):
    import json as _json
    return _json.loads((inputs / f"{dep}.facts.json").read_text(encoding="utf-8"))


def make_part(dep, facts, solid, ifc_class, name, matrix):
    """One STEP solid as a new element (not yet contained or aggregated), with its BlenderMCP_Source pset."""
    if not 0 <= solid < len(facts["solids"]):
        raise ValueError(f"{dep} has {len(facts['solids'])} solid(s); solid {solid} does not exist")
    info = facts["solids"][solid]
    geom = step_geometry(dep)
    # Exact B-rep when the schema has it (IFC4+) and the sidecar could write it; otherwise the triangulated solid.
    exact = ifc.schema != "IFC2X3" and info.get("exact_item_id") is not None
    if exact:
        reps = [(src.RepresentationType, src.Items) for src in geom.by_id(info["exact_item_id"]).Representations]
    else:
        reps = [("Brep", [geom.by_id(info["faceted_item_id"])])]
    el = api.root.create_entity(ifc, ifc_class=ifc_class, name=name)
    api.geometry.edit_object_placement(ifc, product=el, matrix=matrix, is_si=True)
    same_schema = geom.schema == ifc.schema
    for rep_type, items in reps:
        memo = {}
        copied = [ifc.add(i) if same_schema else copy_item(i, memo) for i in items]
        rep = ifc.createIfcShapeRepresentation(aliases["body"], "Body", rep_type, copied)
        api.geometry.assign_representation(ifc, product=el, representation=rep)
    pset = api.pset.add_pset(ifc, product=el, name="BlenderMCP_Source")
    props = {"SourceFile": facts["source"], "SourceSha256": facts["source_sha256"], "Solid": solid,
             "Geometry": "exact" if exact else "faceted"}
    if info.get("label"):
        props["SourcePart"] = info["label"]
    api.pset.edit_pset(ifc, pset=pset, properties=props)
    native.setdefault("step_parts", []).append({"guid": el.GlobalId, "dependency": dep, "solid": solid})
    return el


def op_insert_step(f_):
    dep = f_["dependency"]
    el = make_part(dep, step_facts(dep), f_.get("solid", 0), f_["ifc_class"], f_["name"], placement(res, f_))
    api.spatial.assign_container(ifc, relating_structure=res.element(f_["container"]), products=[el])
    note_placed(el)
    if "as" in f_:
        aliases[f_["as"]] = el


def note_placed(el):
    """The drawings name what the job put in and list it; the verifier looks it up here."""
    import equipnames
    equipnames.PLACED.add(el.GlobalId)
    native.setdefault("placed", []).append(el.GlobalId)


def op_insert_assembly(f_):
    """A whole STEP assembly as one IfcElementAssembly: every solid (or `solids`) becomes a part named
    "<name>/<STEP part name>", aggregated under the assembly, all at the assembly's placement."""
    dep = f_["dependency"]
    facts = step_facts(dep)
    matrix = placement(res, f_)
    # NOTDEFINED, not a guess: IFC2X3 requires PredefinedType (and AssemblyPlace); IFC4 leaves them optional.
    asm = api.root.create_entity(ifc, ifc_class="IfcElementAssembly", name=f_["name"], predefined_type="NOTDEFINED")
    if hasattr(asm, "AssemblyPlace") and asm.AssemblyPlace is None:
        asm.AssemblyPlace = "NOTDEFINED"
    api.geometry.edit_object_placement(ifc, product=asm, matrix=matrix, is_si=True)
    api.spatial.assign_container(ifc, relating_structure=res.element(f_["container"]), products=[asm])
    parts = []
    for i in f_.get("solids", range(len(facts["solids"]))):
        label = facts["solids"][i].get("label") if 0 <= i < len(facts["solids"]) else None
        parts.append(make_part(dep, facts, i, f_.get("ifc_class", "IfcBuildingElementProxy"),
                               f"{f_['name']}/{label or f'Part {i}'}", matrix))
    api.aggregate.assign_object(ifc, relating_object=asm, products=parts)
    for p in parts:  # aggregation re-parents placements; keep every part exactly where the assembly put it
        api.geometry.edit_object_placement(ifc, product=p, matrix=matrix, is_si=True)
    native.setdefault("assemblies", {})[f_["name"]] = len(parts)
    note_placed(asm)
    if "as" in f_:
        aliases[f_["as"]] = asm


def op_remove(f_):
    el = res.element(f_["element"])
    removed.append(el.GlobalId)
    api.root.remove_product(ifc, product=el)
    for k in [k for k, v in aliases.items() if v is el]:
        del aliases[k]


_before = {}


def op_move_wall(f_):
    import moves
    if not _before:
        _before.update(moves.snapshot(ifc))
    made = {}
    changed = moves.move_wall(ifc, res, aliases["body"], f_, made)
    if made:
        native["bay_roof"] = {"slabs": [e.GlobalId for e in made["slabs"]], "gable": made["gable"].GlobalId} if "gable" in made else \
            {"slab": made["slab"].GlobalId, "cheeks": [e.GlobalId for e in made["cheeks"]]}
    own = [e.GlobalId for e in (*made.get("cheeks", ()), *([made["gable"]] if "gable" in made else ()))]
    native.setdefault("moved", []).extend(e.GlobalId for e in changed if hasattr(e, "GlobalId"))
    native.setdefault("new_walls", []).extend(e.GlobalId for e in changed if e.is_a("IfcWall") and e.GlobalId not in _before and e.GlobalId not in own)


def op_add_storey(f_):
    import moves
    import storeys
    before, made = moves.snapshot(ifc), {}
    storey = storeys.add_storey(ifc, res, aliases["body"], f_, made)
    if "as" in f_:
        aliases[f_["as"]] = storey
    native["new_storey"] = {**{k: made[k] for k in ("pairs", "left_out", "raised")}, "storey": storey.GlobalId}
    native["changes"] = moves.write_changes(ifc, before, folder / "changes.csv", brief=True)


def op_remove_wall(f_):
    import moves
    import takeout
    before = moves.snapshot(ifc)
    made = takeout.remove_wall(ifc, res, f_)
    native["taken_out"] = [x["guid"] for x in made["gone"]]
    native["changes"] = moves.write_changes(ifc, before, folder / "changes.csv", gone=made["gone"])
    native["old_quantities"] = moves.requantify(ifc, [r["guid"] for r in made["rooms"]])
    for k in [k for k, v in aliases.items() if hasattr(v, "is_a") and v.id() == 0]:
        del aliases[k]


def op_split_room(f_):
    import moves
    import splitroom
    before = moves.snapshot(ifc)
    made = native["split_room"] = splitroom.split_room(ifc, res, f_)
    if "as" in f_:
        aliases[f_["as"]] = ifc.by_guid(made["wall"])
    native["changes"] = moves.write_changes(ifc, before, folder / "changes.csv")
    native["old_quantities"] = moves.requantify(ifc, list(made.values()))


def op_change_opening(f_):
    import changeopening
    import moves
    if not _before:
        _before.update(moves.snapshot(ifc))
    made = changeopening.change_opening(ifc, res, f_)
    native.setdefault("changed_openings", []).append(made)
    native.setdefault("lost_symbols", []).extend(made["lost"])
    native["changes"] = moves.write_changes(ifc, _before, folder / "changes.csv")
    native["old_quantities"] = sorted({*native.get("old_quantities", []), *moves.requantify(ifc, [*made["leaves"], *made["fills"]])})


def finish_moves():
    """After the last move_wall: the list of changes, and new quantities where the model had some."""
    import moves
    native["changes"] = moves.write_changes(ifc, _before, folder / "changes.csv")
    native["old_quantities"] = moves.requantify(ifc, sorted(set(native["moved"])))


def fill_owner_history():
    """IFC2X3 requires OwnerHistory on every IfcRoot, but some IfcOpenShell 0.9 API calls (feature.add_filling)
    leave it empty. Give the job's own new entities the project's owner history; base-model issues stay as they are."""
    project = ifc.by_type("IfcProject")[0]
    owner = project.OwnerHistory or next(iter(ifc.by_type("IfcOwnerHistory")), None)
    if owner is None:
        return 0
    fixed = 0
    for e in ifc.by_type("IfcRoot"):
        if e.OwnerHistory is None and e.id() not in base_roots:
            e.OwnerHistory = owner
            fixed += 1
    return fixed


NOT_QUANTIFIED = ("IfcOpeningElement", "IfcVirtualElement", "IfcAnnotation", "IfcGrid")


def take_quantities(spec):
    """ifc5d base quantities (IFC4 rule set) for every element with geometry (or `select`): written into the model
    as Qto_* sets and listed in quantities.csv in SI units."""
    import csv
    import ifc5d.qto as qto
    import ifcopenshell.util.unit as uu
    import ifcopenshell.util.selector as sel
    import moves
    query = spec.get("select", "IfcElement, IfcSpace") if isinstance(spec, dict) else "IfcElement, IfcSpace"
    elements = {e for e in sel.filter_elements(ifc, query)
                if e.is_a("IfcProduct") and e.Representation and not any(e.is_a(c) for c in NOT_QUANTIFIED)}
    rules = qto.rules["IFC4QtoBaseQuantities"]
    results = quantify(ifc, elements, rules)
    for el in elements:  # a sloping slab along its slope, not on plan
        if el.is_a("IfcSlab") and "Qto_SlabBaseQuantities" in results.get(el, {}):
            moves.along_slope(ifc, el, results[el]["Qto_SlabBaseQuantities"])
    for el in elements:  # the rules leave a railing's length empty: along its rail
        if el.is_a("IfcRailing") and railing_length(el):
            results.setdefault(el, {})["Qto_RailingBaseQuantities"] = {"Length": railing_length(el) / uu.calculate_unit_scale(ifc)}
    for guid in native.get("built", {}).get("ramp", []):  # and a ramp's runs: along their slope
        for part in ue.get_parts(ifc.by_guid(guid)):
            if part.is_a("IfcRampFlight") and part in elements:
                m, m2, m3 = (uu.calculate_unit_scale(ifc, *k) for k in ((), ("AREAUNIT",), ("VOLUMEUNIT",)))
                results.setdefault(part, {})["Qto_RampFlightBaseQuantities"] = {
                    k: v / (m3 if "Volume" in k else m2 if "Area" in k else m) for k, v in ramp_quantities(ifc, part).items()}
    for el, sets in results.items():  # and curved walls along their curve, not by their bounding box
        sizes = sets.get("Qto_WallBaseQuantities")
        c = curved_quantities(ifc, el) if sizes else None
        if c:
            m, m2, m3 = (uu.calculate_unit_scale(ifc, *k) for k in ((), ("AREAUNIT",), ("VOLUMEUNIT",)))
            sizes.update(Length=c["length"] / m, Width=c["thickness"] / m, GrossSideArea=c["length"] * c["height"] / m2)
            if "NetVolume" in sizes:
                sizes["NetSideArea"] = sizes["NetVolume"] * m3 / c["thickness"] / m2
    qto.edit_qtos(ifc, results)
    rows = 0
    with open(folder / "quantities.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["GlobalId", "Class", "Name", "Container", "QuantitySet", "Quantity", "Value", "Unit"])
        for el in sorted(results, key=lambda e: (e.is_a(), e.Name or "", e.GlobalId)):
            container = ue.get_container(el) or ue.get_aggregate(el)
            for qset, values in quantities_si(ifc, el).items():
                if qset not in results[el]:
                    continue  # only the sets this run computed
                for name, (value, unit) in values.items():
                    w.writerow([el.GlobalId, el.is_a(), el.Name or "", getattr(container, "Name", "") or "", qset, name,
                                f"{value:.6g}", unit])
                    rows += 1
    return {"select": query, "elements": len(results), "rows": rows}


def export_step(spec):
    """Selected elements to STEP. Parts still like the STEP solid they came from are only listed here (`exact`): the supervisor adds
    those solids themselves. The rest goes out with IfcOpenShell's own serializer (exact B-rep where the IFC is exact). Geometry
    stays in the model's length unit and the file declares that unit (IfcConvert's approach); without that the
    serializer labels metre values as mm. Each STEP product is named product-<GlobalId as UUID>-body <n>."""
    import multiprocessing
    import ifcopenshell.geom as geom
    import ifcopenshell.util.selector as sel
    import ifcopenshell.util.unit as uu
    query = spec.get("select", "IfcElement")
    elements = [e for e in sel.filter_elements(ifc, query)
                if e.is_a("IfcProduct") and e.Representation and not any(e.is_a(c) for c in NOT_QUANTIFIED)]
    if not elements:
        raise ValueError(f"outputs.step: selector {query!r} matched no elements with geometry")
    unit = uu.get_project_unit(ifc, "LENGTHUNIT")
    name = ((getattr(unit, "Prefix", None) or "") + unit.Name) if unit.is_a("IfcSIUnit") else unit.Name
    facts = {n: step_facts(n) for n, d in job.get("dependencies", {}).items() if d["kind"] == "step"}
    measure = Measured(0.05, 0.0001)
    exact = stepparts.exact(ifc, elements, facts, lambda e: measure(e, world=False)) if facts else []
    taken = {p["guid"] for p in exact}
    said = {"file": spec["file"], "select": query, "unit": name, "unit_m": uu.calculate_unit_scale(ifc), "elements": len(elements), "written": 0,
            "exact": exact, "guids": sorted(e.GlobalId for e in elements)}
    elements = [e for e in elements if e.GlobalId not in taken]
    if not elements:
        return said
    s = geom.settings()
    s.set("convert-back-units", True)
    # Faceted geometry (IfcFacetedBrep, IFC2X3 parts) otherwise leaves as one STEP product per triangle
    # (8 skid parts became 13,724 products, 68 MB); reorienting sews each element's faces into one solid.
    s.set("reorient-shells", True)
    out = folder / spec["file"]
    ser = geom.serializers.step(str(out), s)
    ser.setUnitNameAndMagnitude(name, uu.calculate_unit_scale(ifc))
    ser.setFile(ifc)
    ser.writeHeader()
    it = geom.iterator(s, ifc, multiprocessing.cpu_count(), include=elements)
    if it.initialize():
        while True:
            ser.write(it.get())
            said["written"] += 1
            if not it.next():
                break
    ser.finalize()
    return said


def element_op(build):
    def op(f_):
        el = build(ifc, res, aliases["body"], f_)
        if "as" in f_:
            aliases[f_["as"]] = el
        if f_["op"] in ("slab_opening", "column", "beam", "stair", "ramp", "railing", "roof", "dormer", "roof_window", "pipe"):  # the verifier measures each of these against the job
            native.setdefault("built", {}).setdefault(f_["op"], []).append(el.GlobalId)
        elif f_["op"] == "wall" and "through_mm" in f_:
            native.setdefault("built", {}).setdefault("curved_wall", []).append(el.GlobalId)
        fill = f_.get("fill") or {}
        if fill.get("operation_type"):  # the verifier checks each of these swings in the model and on the plans
            native.setdefault("door_swings", []).append({"guid": el.GlobalId, "name": el.Name,
                                                         "operation_type": fill["operation_type"],
                                                         "opens_to": fill.get("opens_to", "left")})
    return op


def op_dormer(f_):
    """A dormer or a roof window: with what else was made for it, and which slab of an opened building has a new hole."""
    element_op(getattr(dormerparts, f_["op"]))(f_)
    native["dormers"] = dormerparts.PARTS
    slab = ifc.by_guid(dormerparts.PARTS[native["built"][f_["op"]][-1]]["slab"])
    if base_roots and slab.id() in base_roots:
        import moves
        native["old_quantities"] = sorted({*native.get("old_quantities", []), *moves.requantify(ifc, [slab.GlobalId])})


OPS = {"wall": element_op(elements.wall), "slab": element_op(elements.slab), "opening": element_op(elements.opening),
       "slab_opening": element_op(elements.slab_opening), "move_wall": op_move_wall, "add_storey": op_add_storey, "remove_wall": op_remove_wall, "split_room": op_split_room, "change_opening": op_change_opening, "stair": element_op(elements.stair), "ramp": element_op(elements.ramp),
       "railing": element_op(elements.railing), "roof": element_op(elements.roof), "dormer": op_dormer, "roof_window": op_dormer,
       "column": element_op(elements.column), "beam": element_op(elements.beam),
       "pipe": element_op(pipework.pipe),
       "new_project": op_new_project, "open_model": op_open_model, "api": op_api, "place": op_place,
       "pset": op_pset, "insert_step": op_insert_step, "insert_assembly": op_insert_assembly, "remove": op_remove}

try:
    for i, feature in enumerate(job["features"]):
        native["stage"] = f"features[{i}] {feature['op']}" + (f" {feature['call']}" if "call" in feature else "")
        progress(native["stage"], feature.get("call") or feature.get("name") or feature.get("dependency") or "")
        OPS[feature["op"]](feature)
        res = Resolver(ifc, job["parameters"], aliases)
        if feature["op"] == "move_wall" and all(f["op"] != "move_wall" for f in job["features"][i + 1:]):
            finish_moves()
    if any(f["op"] == "pipe" for f in job["features"]):
        native["stage"] = "pipes"
        ways = pipework.finish(ifc, pipework.kept_free(ifc, res, (job.get("validation") or {}).get("clearance", [])))
        native["ways_round"] = {name: pipework.say_way(name, way) for name, way in ways.items()}
        native["pipe_list_rows"] = pipework.write_list(ifc, folder / "pipes.csv")
    if job["outputs"].get("quantities"):
        progress("quantities", "ifc5d")
        native["quantities"] = take_quantities(job["outputs"]["quantities"])
    if ifc.schema == "IFC2X3":
        native["owner_history_filled"] = fill_owner_history()
    if job["outputs"].get("step"):
        progress("step_export", job["outputs"]["step"]["file"])
        native["step_export"] = export_step(job["outputs"]["step"])
    progress("save", job["outputs"]["model"])
    ifc.write(str(folder / job["outputs"]["model"]))
    if job["outputs"].get("drawings"):
        import drawings
        progress("drawings", "ifcopenshell.draw")
        native["stage"] = "drawings"
        native["drawings"] = drawings.make(ifc, folder, job["outputs"]["drawings"], job["job_id"], job["outputs"]["model"])
    named = {}
    for k, v in aliases.items():
        try:
            named[k] = v.GlobalId if hasattr(v, "GlobalId") and v.is_a("IfcRoot") else None
        except Exception:
            named[k] = None
    native.update(status="PASS", stage="complete", aliases=named, removed=removed, schema=ifc.schema,
                  entities=len(list(ifc)), seconds=round(time.time() - START, 2))
    write_json(folder / "native.json", native)
    progress("done", "ok")
except Exception as exc:
    native.update(error=f"{type(exc).__name__}: {exc}", trace=traceback.format_exc()[-1500:])
    write_json(folder / "native.json", native)
    progress("error", native["stage"])
    raise SystemExit(1)
