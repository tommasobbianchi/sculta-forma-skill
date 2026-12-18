#!/usr/bin/env python3
"""Self-check for compare.py. Run: python3 test_compare.py"""
import json, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
D = tempfile.mkdtemp()

def w(name, text):
    p = os.path.join(D, name)
    open(p, "w").write(text)
    return p

def run(*args):
    r = subprocess.run([sys.executable, os.path.join(HERE, "compare.py"), *args], capture_output=True, text=True)
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = None
    return r.returncode, out, r.stdout[-600:] + r.stderr[-600:]

PLATE = 'units("mm")\np = box(40,30,10,z0=0) | cut(cyl(5,30))\n'
ref = w("ref.forma", PLATE)
stl = os.path.join(D, "my ref.stl")  # space in the name on purpose
subprocess.run(["sculta", "eval", "--out", stl, ref], check=True, capture_output=True)

rc, o, raw = run(stl, ref)  # identical: empty differences must count as zero
assert rc == 0 and o and o["verdict"] == "match", f"identical: rc={rc} {raw}"
assert o["missing_vol"] == 0 and o["extra_vol"] == 0, f"identical vols: {o}"
assert len(o["slices"]) == 5 and all(s["ref_loops"] == 2 == s["cand_loops"] for s in o["slices"]), f"slices: {o['slices']}"
assert o["missing_bbox"] is None and o["extra_bbox"] is None, f"identical bbox: {o}"

moved = w("moved.forma", PLATE.replace("cut(cyl(5,30))", "cut(cyl(5.5,30)) | move(0.3,0,0)"))
rc, o, raw = run(stl, moved)
assert rc == 1 and o and o["verdict"] == "differ", f"moved: rc={rc} {raw}"
assert o["extra_vol"] > 50 and o["missing_vol"] > 100, f"moved vols: {o}"
assert abs(o["bbox_delta_max"][0] - 0.3) < 0.01, f"bbox_delta_max: {o['bbox_delta_max']}"
assert o["extra_bbox"][1][0] > 20.2, f"extra_bbox [[min],[max]]: {o['extra_bbox']}"

# small hole: volume within tolerance, only the slice loop count shows it
pin = w("pin.forma", PLATE.replace("cut(cyl(5,30))", "cut(cyl(5,30)) | cut(cyl(0.8,30), at=[(12,8,0)])"))
rc, o, raw = run(stl, pin)
assert rc == 1 and o["deviation_pct"] < 0.5, f"pinhole must differ by loops: rc={rc} {o}"
rc, o, raw = run(stl, moved, "--tol-pct", "50", "--tol-len", "5")
assert rc == 0, f"loose tolerances: rc={rc} {raw}"
rc, o, raw = run(stl, ref, "--z", "2", "--z", "7")
assert [s["z"] for s in o["slices"]] == [2.0, 7.0], f"--z: {o['slices']}"

open_mesh = w("open.obj", "v 0 0 0\nv 10 0 0\nv 0 10 0\nf 1 2 3\n")
rc, o, raw = run(open_mesh, ref)
assert rc == 2 and o and o["verdict"] == "refused" and "watertight" in o["error"], f"open mesh: rc={rc} {raw}"
rc, o, raw = run(ref, w("bad.forma", "p = nosuch(1)\n"))
assert rc == 2 and o and o["verdict"] == "refused", f"bad script: rc={rc} {raw}"
rc, o, raw = run(ref, os.path.join(D, "absent.stl"))
assert rc == 2 and o and o["verdict"] == "refused", f"missing file: rc={rc} {raw}"
print("OK")
