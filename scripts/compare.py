#!/usr/bin/env python3
"""Compare a reference solid with a candidate solid using the Forma CLI.

compare.py REF CAND [--unit mm] [--tol-pct 0.5] [--tol-len 0.2]
                    [--z Z ...] [--forma forma]

REF and CAND are mesh files (.stl .obj .glb) or Forma-Pipe scripts (.forma).
Exactly one JSON object is written to stdout; the exit status is 0 when the
solids match, 1 when they differ and 2 when the comparison is refused.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

MESH_EXTENSIONS = (".stl", ".obj", ".glb")
SCRIPT_EXTENSIONS = (".forma",)
SUPPORTED_EXTENSIONS = MESH_EXTENSIONS + SCRIPT_EXTENSIONS

DEFAULT_UNIT = "mm"
DEFAULT_TOL_PCT = 0.5
DEFAULT_TOL_LEN = 0.2
DEFAULT_SLICE_COUNT = 5
FORMA_TIMEOUT = 600.0
SANITY_ABSOLUTE = 1e-6
SANITY_RELATIVE = 1e-3

SECTION_RE = re.compile(
    r"query:\s*section\(\s*(?P<name>[A-Za-z_]\w*)\s*,\s*z=(?P<z>[-+0-9.eE]+)\s*\)\s*:\s*"
    r"loops=(?P<loops>[-+0-9]+)"
    r"(?:\s+area=(?P<area>[-+0-9.eE]+))?"
)


class Refused(Exception):
    """Raised when a comparison cannot be carried out."""


def refuse(message):
    raise Refused(message)


def forma_detail(proc):
    for stream in (proc.stderr, proc.stdout):
        if stream:
            lines = [line for line in stream.strip().splitlines() if line.strip()]
            if lines:
                return lines[0][:200]
    return "no output"


def run_forma(forma, workdir, arguments, script_name):
    """Run `forma <arguments> <script_name>` with cwd=workdir."""
    try:
        return subprocess.run(
            [forma] + list(arguments) + [script_name],
            cwd=workdir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=FORMA_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        refuse("forma timed out after %.0f s" % FORMA_TIMEOUT)
    except OSError as exc:
        refuse("could not run forma: %s" % exc)


def parse_json(text):
    text = (text or "").strip()
    for candidate in (text, text[text.find("{"):text.rfind("}") + 1] if "{" in text else None):
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def build_mesh(forma, workdir, script_name, mesh_name):
    proc = run_forma(forma, workdir, ["eval", "--scene", "--out", mesh_name], script_name)
    if proc.returncode != 0:
        refuse("forma failed to build %s (exit %d): %s"
               % (script_name, proc.returncode, forma_detail(proc)))


def eval_json(forma, workdir, script_name):
    proc = run_forma(forma, workdir, ["eval", "--no-strict", "--json"], script_name)
    if proc.returncode != 0:
        refuse("forma eval failed (exit %d) for %s: %s"
               % (proc.returncode, script_name, forma_detail(proc)))
    data = parse_json(proc.stdout)
    if data is None:
        refuse("forma did not return JSON for %s: %s" % (script_name, forma_detail(proc)))
    error = data.get("error")
    if error:
        refuse("forma script error: %s" % error)
    return data


def write_script(workdir, name, lines):
    path = os.path.join(workdir, name)
    try:
        with open(path, "w") as handle:
            handle.write("\n".join(lines) + "\n")
    except OSError as exc:
        refuse("could not write %s: %s" % (name, exc))
    return name


def prepare_input(path, workdir, base, forma):
    """Copy or build one input into workdir under a fixed name, return the mesh name."""
    if not os.path.isfile(path):
        refuse("input file not found: %s" % path)
    extension = os.path.splitext(path)[1].lower()
    if extension not in SUPPORTED_EXTENSIONS:
        refuse("unsupported extension %s for input %s (expected one of %s)"
               % (extension or "(none)", path, ", ".join(SUPPORTED_EXTENSIONS)))
    target = base + extension
    try:
        shutil.copyfile(path, os.path.join(workdir, target))
    except OSError as exc:
        refuse("could not copy %s: %s" % (path, exc))
    if extension != ".forma":
        return target
    mesh = base + ".stl"
    build_mesh(forma, workdir, target, mesh)
    if not os.path.isfile(os.path.join(workdir, mesh)):
        refuse("forma did not produce %s for %s" % (mesh, path))
    return mesh


def part_of(data, name):
    parts = data.get("parts")
    part = parts.get(name) if isinstance(parts, dict) else None
    if not isinstance(part, dict):
        refuse("forma returned no geometry for part %r" % name)
    return part


def face_count(part):
    try:
        return int(part.get("faces") or 0)
    except (TypeError, ValueError):
        return 0


def part_volume(part):
    if face_count(part) <= 0:
        return 0.0
    try:
        return float(part.get("volume") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def part_bbox(part):
    low = part.get("bbox_min")
    high = part.get("bbox_max")
    for value in (low, high):
        if not isinstance(value, (list, tuple)) or len(value) < 3:
            refuse("forma returned no bounding box for a compared solid")
    try:
        return [float(low[i]) for i in range(3)], [float(high[i]) for i in range(3)]
    except (TypeError, ValueError, IndexError):
        refuse("forma returned an unusable bounding box for a compared solid")


def collect_sections(data):
    found = {}
    for match in SECTION_RE.finditer(data.get("text") or ""):
        try:
            loops = int(match.group("loops"))
            area = float(match.group("area")) if match.group("area") else 0.0
        except ValueError:
            continue
        found.setdefault(match.group("name"), []).append((loops, area))
    return found


def section_at(entries, index):
    if 0 <= index < len(entries):
        return entries[index]
    return 0, 0.0


def default_slice_zs(zmin, zmax):
    if not zmax > zmin:
        return [zmin]
    span = zmax - zmin
    return [zmin + span * (i + 0.5) / DEFAULT_SLICE_COUNT for i in range(DEFAULT_SLICE_COUNT)]


def z_text(z):
    return repr(float(z))


def make_workdir():
    base = "/dev/shm" if os.path.isdir("/dev/shm") else None
    try:
        return tempfile.mkdtemp(prefix="forma-compare-", dir=base)
    except OSError as exc:
        refuse("could not create a working directory: %s" % exc)


def run_comparison(ref_path, cand_path, unit, tol_pct, tol_len, zs, forma):
    if not unit:
        refuse("empty unit")
    exe = shutil.which(forma)
    if exe is None:
        refuse("forma binary not found: %s" % forma)

    workdir = make_workdir()
    try:
        ref_mesh = prepare_input(ref_path, workdir, "ref", exe)
        cand_mesh = prepare_input(cand_path, workdir, "cand", exe)

        header = ['units("%s")' % unit]
        loads = [
            'ref_part = load("%s")' % ref_mesh,
            'cand_part = load("%s")' % cand_mesh,
        ]
        data = eval_json(exe, workdir, write_script(workdir, "load.forma", header + loads))
        ref_part = part_of(data, "ref_part")
        cand_part = part_of(data, "cand_part")
        for label, part, path in (("reference", ref_part, ref_path),
                                  ("candidate", cand_part, cand_path)):
            faces = face_count(part)
            if faces <= 0 or not part.get("watertight"):
                refuse("%s input %s is not watertight (faces=%d)" % (label, path, faces))
        ref_lo, ref_hi = part_bbox(ref_part)
        cand_lo, cand_hi = part_bbox(cand_part)

        slice_zs = list(zs) if zs else default_slice_zs(ref_lo[2], ref_hi[2])
        lines = header + loads + [
            "missing_part = ref_part | cut(cand_part)",
            "extra_part = cand_part | cut(ref_part)",
        ]
        for z in slice_zs:
            lines.append("section(ref_part, %s)" % z_text(z))
            lines.append("section(cand_part, %s)" % z_text(z))
        data = eval_json(exe, workdir, write_script(workdir, "compare.forma", lines))

        vol_ref = part_volume(ref_part)
        vol_cand = part_volume(cand_part)
        missing_part = part_of(data, "missing_part")
        extra_part = part_of(data, "extra_part")
        missing_vol = part_volume(missing_part)
        extra_vol = part_volume(extra_part)

        expected = vol_ref - vol_cand
        actual = missing_vol - extra_vol
        tolerance = max(SANITY_ABSOLUTE, SANITY_RELATIVE * abs(vol_ref))
        if abs(expected - actual) > tolerance:
            refuse("boolean result inconsistent (ref-cand=%.6f, missing-extra=%.6f)"
                   % (expected, actual))

        sections = collect_sections(data)
        ref_entries = sections.get("ref_part", [])
        cand_entries = sections.get("cand_part", [])
        slices = []
        for index, z in enumerate(slice_zs):
            ref_loops, ref_area = section_at(ref_entries, index)
            cand_loops, cand_area = section_at(cand_entries, index)
            slices.append({"z": z, "ref_loops": ref_loops, "cand_loops": cand_loops,
                           "ref_area": ref_area, "cand_area": cand_area})

        delta_min = [cand_lo[i] - ref_lo[i] for i in range(3)]
        delta_max = [cand_hi[i] - ref_hi[i] for i in range(3)]
        denom = vol_ref if abs(vol_ref) > 1e-12 else 1e-12
        deviation_pct = 100.0 * (missing_vol + extra_vol) / denom

        matched = (deviation_pct <= tol_pct
                   and all(abs(delta) <= tol_len for delta in delta_min + delta_max)
                   and (missing_vol + extra_vol < 0.01  # identical solids: a loop mismatch is a sliver
                        or all(s["ref_loops"] == s["cand_loops"] for s in slices)))
        return {
            "verdict": "match" if matched else "differ",
            "vol_ref": vol_ref,
            "vol_cand": vol_cand,
            "missing_vol": missing_vol,
            "extra_vol": extra_vol,
            "deviation_pct": deviation_pct,
            "bbox_delta_min": delta_min,
            "bbox_delta_max": delta_max,
            "missing_bbox": None if face_count(missing_part) <= 0 else part_bbox(missing_part),
            "extra_bbox": None if face_count(extra_part) <= 0 else part_bbox(extra_part),
            "slices": slices,
        }
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="compare.py",
        description="Compare a reference solid with a candidate solid using the Forma CLI.",
    )
    parser.add_argument("ref", metavar="REF",
                        help="reference mesh (.stl .obj .glb) or Forma-Pipe script (.forma)")
    parser.add_argument("cand", metavar="CAND",
                        help="candidate mesh (.stl .obj .glb) or Forma-Pipe script (.forma)")
    parser.add_argument("--unit", default=DEFAULT_UNIT, metavar="UNIT",
                        help="length unit used by the scripts (default: %(default)s)")
    parser.add_argument("--tol-pct", type=float, default=DEFAULT_TOL_PCT, metavar="PCT",
                        help="volume deviation tolerance in percent (default: %(default)s)")
    parser.add_argument("--tol-len", type=float, default=DEFAULT_TOL_LEN, metavar="LEN",
                        help="bounding box tolerance (default: %(default)s)")
    parser.add_argument("--z", dest="z", type=float, action="append", default=None, metavar="Z",
                        help="section height, repeatable (default: %d evenly spaced values)"
                             % DEFAULT_SLICE_COUNT)
    parser.add_argument("--forma", default="sculta" if shutil.which("sculta") else "forma",
                        metavar="ENGINE",
                        help="engine executable, sculta or forma (default: %(default)s)")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        result = run_comparison(args.ref, args.cand, args.unit.strip(),
                                args.tol_pct, args.tol_len, args.z, args.forma)
    except Refused as exc:
        result = {"verdict": "refused", "error": str(exc)}
    except Exception as exc:  # never let a traceback escape
        result = {"verdict": "refused", "error": "%s: %s" % (type(exc).__name__, exc)}
    print(json.dumps(result))
    return {"match": 0, "differ": 1, "refused": 2}.get(result["verdict"], 2)


if __name__ == "__main__":
    sys.exit(main())
