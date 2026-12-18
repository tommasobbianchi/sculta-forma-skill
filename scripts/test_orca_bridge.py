#!/usr/bin/env python3
"""Offline check of the IR -> Orca CAD plan. Run: python3 test_orca_bridge.py"""
import struct, sys, os, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orca_bridge as b

IR = '''# frame: mm
units("mm")
w = 40        # GIVEN
d = 30
h = 10
r = 5
plate = box(w, d, h, z0=0)
  | cut(cyl(r, h + 4, at=(0, 0, h/2)))
  | cut(cyl(1.5, h + 4), at=[(-15, -10, h/2), (15, 10, h/2)])
  | add(cyl(6, 8, at=(12, 0, h + 3.9)))
'''
p = b.plan(IR)
assert p["variables"] == [("w", "40"), ("d", "30"), ("h", "10"), ("r", "5")], f"variables: {p['variables']}"
c = p["commands"]
names = [x["command"] for x in c]
assert names == ["extrude_rect", "set_feature_expr",
                 "plane", "set_feature_expr", "extrude_circle", "set_feature_expr",
                 "extrude_circle", "set_feature_expr", "extrude_circle", "set_feature_expr",
                 "plane", "set_feature_expr", "extrude_circle"], f"order: {names}"
assert c[0]["params"] == {"plane": "XY", "width": 40, "height": 30, "distance": 10, "boolean": "new", "width_expr": "w", "height_expr": "d"}, f"rect: {c[0]}"
assert c[1]["params"] == {"feature": 1, "field": "distance", "expr": "h"}, f"rect distance: {c[1]}"
assert c[2]["params"] == {"base": 0, "offset": -2}, f"bore plane: {c[2]}"
assert c[3]["params"] == {"feature": 2, "field": "plane_offset", "expr": "(h / 2) - (h + 4)/2"}, f"bore plane bind: {c[3]}"
q = c[4]["params"]
assert q["plane"] == "datum:0" and q["diameter"] == 10 and q["distance"] == 14 and q["boolean"] == "subtract" and q["diameter_expr"] == "2*(r)", f"bore: {q}"
assert c[5]["params"] == {"feature": 4, "field": "distance", "expr": "h + 4"}, f"bore distance: {c[5]}"
assert c[6]["params"]["plane"] == c[8]["params"]["plane"] == "datum:0", "pins share the bore plane (same start expression)"
assert c[11]["params"]["expr"] == "(h + 3.9) - (8)/2", f"boss follows h: {c[11]}"
assert c[12]["params"]["plane"] == "datum:1" and c[12]["params"]["x"] == 12, f"boss: {c[12]}"
assert p["types"].count("Sketch") == 5 and p["types"].count("Plane") == 2 and len(p["types"]) == 12, f"types: {p['types']}"

for bad in ['p = sphere(3)', 'p = box(1,1,1) | bevel(vertical, 0.1)', 'p = cyl(1, 2, axis=x)',
            'units("m")\np = box(1,1,1)', 'p = box(1,1,1) | move(1,0,0)', 'def f(a) = box(a,a,a)', 'x = __import__("os")', 'a = 1']:
    src = bad if bad.startswith("units") else 'units("mm")\n' + bad
    try:
        b.plan(src)
    except b.Refused as e:
        assert str(e), "refusal needs a reason"
    else:
        raise AssertionError(f"must be refused: {bad!r}")

def plan(body):
    return b.plan('units("mm")\n' + body)

def names(q):
    return [x["command"] for x in q["commands"]]

def of(q, command):
    return [x["params"] for x in q["commands"] if x["command"] == command]

SK = ["sketch_begin", "sketch_add", "sketch_constrain", "sketch_commit"]

# XY polygon on the base plane, one variable corner
q = plan('a = 10\np = extrude2d([(0,0),(a,0),(a,5)], 0, 3)')
assert q["variables"] == [("a", "10")], f"xy vars: {q['variables']}"
assert names(q) == SK + ["set_feature_expr", "set_feature_expr", "extrude"], f"xy order: {names(q)}"
assert q["types"] == ["Sketch", "Extrude"], f"xy types: {q['types']}"
assert of(q, "sketch_begin") == [{"plane": "XY"}], f"xy plane: {of(q, 'sketch_begin')}"
add = of(q, "sketch_add")[0]
assert add["infer"] is False and add["entities"] == [
    {"type": "line", "p0": [0, 0], "p1": [10, 0]}, {"type": "line", "p0": [10, 0], "p1": [10, 5]},
    {"type": "line", "p0": [10, 5], "p1": [0, 0]}], f"entities: {add}"
con = of(q, "sketch_constrain")[0]
assert con["atomic"] is True, "atomic"
assert con["constraints"] == [
    {"type": "coincident", "a": "0.end", "b": "1.start"}, {"type": "coincident", "a": "1.end", "b": "2.start"},
    {"type": "coincident", "a": "2.end", "b": "0.start"},
    {"type": "vertical_points", "a": "origin", "b": "0.start"}, {"type": "horizontal_points", "a": "origin", "b": "0.start"},
    {"type": "distance", "a": "origin", "b": "1.start", "orientation": "horizontal", "value": 10},
    {"type": "horizontal_points", "a": "origin", "b": "1.start"},
    {"type": "distance", "a": "origin", "b": "2.start", "orientation": "horizontal", "value": 10},
    {"type": "distance", "a": "origin", "b": "2.start", "orientation": "vertical", "value": 5}], f"constraints: {con['constraints']}"
assert of(q, "set_feature_expr") == [{"feature": 0, "field": "dim:5", "expr": "a"}, {"feature": 0, "field": "dim:7", "expr": "a"}], f"dim binds: {of(q, 'set_feature_expr')}"
assert of(q, "extrude") == [{"sketch": 0, "distance": 3, "boolean": "new"}], f"extrude: {of(q, 'extrude')}"

# rot=(90,0,0): profile is (x,z), Forma y in [-z1,-z0]; offset and distance bound to variables
q = plan('d = 20\np = extrude2d([(-1,1),(1,1),(1,2)], -d, 0, rot=(90,0,0))')
assert of(q, "plane") == [], f"-z1 == 0 uses the named plane: {of(q, 'plane')}"
assert of(q, "sketch_begin") == [{"plane": "XZ"}], f"xz: {of(q, 'sketch_begin')}"
assert of(q, "extrude") == [{"sketch": 0, "distance": 20, "boolean": "new"}], f"xz extrude: {of(q, 'extrude')}"
assert of(q, "set_feature_expr") == [{"feature": 1, "field": "distance", "expr": "0 - (-d)"}], f"xz distance bind: {of(q, 'set_feature_expr')}"

q = plan('e = 4\np = extrude2d([(-1,1),(1,1),(1,2)], -(e+3), -e, rot=(90,0,0))')
assert of(q, "plane") == [{"base": 1, "offset": 4}], f"xz datum: {of(q, 'plane')}"
assert of(q, "set_feature_expr")[0] == {"feature": 0, "field": "plane_offset", "expr": "-(-e)"}, f"xz offset bind: {of(q, 'set_feature_expr')}"
assert of(q, "sketch_begin") == [{"plane": "datum:0"}] and of(q, "extrude")[0]["sketch"] == 1, f"xz datum sketch: {q['commands']}"
assert q["types"] == ["Plane", "Sketch", "Extrude"], f"xz types: {q['types']}"

# rot=(90,0,90): profile is (y,z), x in [z0,z1]
q = plan('p = extrude2d([(1,1),(2,1),(2,2)], -3, 4, rot=(90,0,90))')
assert of(q, "plane") == [{"base": 2, "offset": -3}] and of(q, "extrude")[0]["distance"] == 7, f"yz: {q['commands']}"
assert of(q, "set_feature_expr") == [], "no variables, no binds"

# named parts: only the roots are built, operands are expanded where used, intersect works
q = plan('_a = extrude2d([(0,0),(9,0),(9,9)], 0, 5)\n_b = extrude2d([(1,1),(8,1),(8,8)], 0, 5)\nbody = _a | intersect(_b)')
assert [x["boolean"] for x in of(q, "extrude")] == ["new", "intersect"], f"intersect: {of(q, 'extrude')}"

# a name reused as a tool, a re-assigned part, a trailing bare name
q = plan('_t = box(2,2,2)\n_t = _t | add(box(1,1,4))\nbody = box(9,9,9)\nbody = body | cut(_t)\nbody')
assert [x["boolean"] for x in of(q, "extrude_rect")] == ["new", "subtract", "subtract"], f"compound cut: {q['commands']}"
assert [x["width"] for x in of(q, "extrude_rect")] == [9, 2, 1], f"expansion order: {q['commands']}"

# unused scratch parts are not built when the script ends with a bare name
q = plan('_x = box(5,5,5)\nbody = box(9,9,9)\nbody')
assert [x["width"] for x in of(q, "extrude_rect")] == [9], f"only body: {q['commands']}"

# a box off the Z axis becomes an XY polygon
q = plan('s = 5\np = box(2,4,6, at=(s,0,3))')
assert of(q, "extrude_rect") == [], "off-axis box is a sketch"
assert of(q, "sketch_add")[0]["entities"][0] == {"type": "line", "p0": [4, -2], "p1": [6, -2]}, f"box corners: {of(q, 'sketch_add')}"
assert of(q, "sketch_begin") == [{"plane": "XY"}] and of(q, "extrude")[0]["distance"] == 6, f"box extrude: {q['commands']}"
assert any(x["expr"] == "(s) - (2)/2" for x in of(q, "set_feature_expr")), f"box corner bind: {of(q, 'set_feature_expr')}"

# mirror(x) keeps the original and adds the mirrored copy
q = plan('_s = box(2,2,2, at=(5,0,1))\nbody = box(20,20,2, z0=0) | cut(_s | mirror(x))')
starts = [x["entities"][0]["p0"] for x in of(q, "sketch_add")]
assert starts == [[4, -1], [-6, -1]], f"mirror copies: {starts}"
assert [x["boolean"] for x in of(q, "extrude")] == ["subtract", "subtract"], f"mirror cuts: {of(q, 'extrude')}"

q = plan('_t = extrude2d([(1,0),(3,0),(3,2)], 0, 1, rot=(90,0,0))\nbody = box(20,20,9) | cut(_t | mirror(x))')
assert [x["entities"][0] for x in of(q, "sketch_add")] == [{"type": "line", "p0": [1, 0], "p1": [3, 0]}, {"type": "line", "p0": [-1, 0], "p1": [-3, 0]}], f"mirrored xz polygon: {of(q, 'sketch_add')}"
q = plan('_t = extrude2d([(1,0),(3,0),(3,2)], 2, 5, rot=(90,0,90))\nbody = box(20,20,9) | cut(_t | mirror(x))')
assert [x for x in of(q, "plane") if x["base"] == 2] == [{"base": 2, "offset": 2}, {"base": 2, "offset": -5}], f"mirrored yz range: {of(q, 'plane')}"

# unions that do not touch yet wait for their bridge piece (Orca would open a second body)
q = plan('body = box(10,10,10, z0=0) | add(box(10,10,2, z0=14)) | add(cyl(2, 6, at=(0,0,12))) | cut(cyl(1,3)) | add(box(1,1,1, z0=50))')
assert [(x["distance"], x["boolean"]) for x in of(q, "extrude_rect")] == [(10, "new"), (2, "union"), (1, "union")], f"rects: {q['commands']}"
assert names(q).index("extrude_circle") < [i for i, n in enumerate(names(q)) if n == "extrude_rect"][1], f"bridge piece first: {names(q)}"

# a tool repeated inside one run of cuts is cut once (Orca refuses a cut that removes nothing)
q = plan('_s = box(1,1,1, at=(5,0,0))\nbody = box(20,20,2) | cut(_s) | cut(_s | mirror(x))')
assert [x["entities"][0]["p0"] for x in of(q, "sketch_add")] == [[4.5, -0.5], [-5.5, -0.5]], f"no double cut: {of(q, 'sketch_add')}"
q = plan('_s = box(1,1,1)\nbody = box(20,20,2) | cut(_s) | add(cyl(3,3)) | cut(_s)')
assert [x["boolean"] for x in of(q, "extrude_rect")] == ["new", "subtract", "subtract"], f"a cut after an add stays: {q['commands']}"

for bad in ['p = box(9,9,9) | cut(cyl(1,5) | mirror(x))', 'p = extrude2d([(0,0),(1,0),(1,1)], 0, 1, rot=(0,90,0))', 'p = extrude2d([(0,0),(1,0),(1,1)], 0, 1, holes=[])',
            'p = extrude2d([(0,0),(1,0)], 0, 1)', 'p = extrude2d([(0,0),(1,0),(1,1)], 1, 1)',
            'a = 0\np = extrude2d([(a,0),(1,0),(1,1)], 0, 1)',
            '_a = box(9,9,9) | intersect(box(1,1,1))\np = box(9,9,9) | cut(_a)',
            'p = box(9,9,9) | cut(extrude2d([(0,0),(1,0),(1,1)], 0, 1), at=(1,0,0))',
            'p = box(9,9,9) | cut(nothing)', 'p = box(9,9,9)\nother']:
    try:
        plan(bad)
    except b.Refused as e:
        assert str(e), "refusal needs a reason"
    else:
        raise AssertionError(f"must be refused: {bad!r}")

ref = b.reference_ir(IR)
assert ref.count("segs=128") == 3 and ref.startswith('units("mm")'), f"finer reference: {ref}"

tri = struct.pack("<12fH", 0, 0, 1, 100, 100, 0, 110, 100, 0, 100, 110, 5, 0)
path = os.path.join(tempfile.mkdtemp(), "a.stl")
open(path, "wb").write(b"\0" * 80 + struct.pack("<I", 1) + tri)
b.shift_stl(path, (100.0, 100.0, 0.0))
v = struct.unpack("<12f", open(path, "rb").read()[84:132])
assert v[:3] == (0, 0, 1) and v[3:6] == (0, 0, 0) and v[9:12] == (0, 10, 5), f"shift moves vertices, not the normal: {v}"
print("OK")
