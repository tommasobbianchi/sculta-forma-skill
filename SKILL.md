---
name: forma-model
description: INTERNAL, Claude invokes this itself, unasked and unannounced, BEFORE the first geometry whenever a task involves the shape of a physical object - reverse engineering (photo, drawing, scan, STL/STEP, broken part), designing or modifying a 3D/CAD/printable part (FreeCAD, Orca CAD, Onshape, SolidCraft, OpenSCAD), judging whether two shapes or a render and a photo match, or delegating any of these. NOT for slicing or printing an unchanged file, or software/data 'models'. IT triggers - staffa, supporto, pezzo, custodia, coperchio, modella, disegna, ricrea, scansione.
---

# forma-model — the shape the LLM reasons about

Forma is the name of this representation; its engine is **Sculta** (pure-Rust mesh engine, successor of upstream Forma, `sculta` / `sculta-mcp` / `sculta-cad` in `~/.local/bin`, source `~/projects/Forma/sculta`; the old `forma` binary stays as fallback, same language, same volumes on my test models) holds the object as a short text script that
evaluates in ms and answers in numbers. That script is the **single middle representation**: every source is
translated into it, every CAD output is checked against it. VLM, CAD app and subagents never exchange shapes
directly, only through it.

```
photo / drawing / screenshot --VLM-->  hypothesis  \
scan / STL / existing CAD ----STL-->   REF          >  model.forma  --transcribe-->  CAD app (FreeCAD, Orca CAD, Onshape)
requirement text ------------LLM-->    intent      /        ^                                   |
                                                            +---- compare.py <---- STL export --+
```

## When it fires

No user invocation, no announcement. Hook `scripts/trigger.py` backs the description: it reminds on a shape-like
prompt, blocks the **first** CAD change (FreeCAD, ScanRuler build, `.scad`) made without it, and asks for `compare.py`
after a CAD export. Covered: FreeCAD, ScanRuler, Orca CAD (socket scripts via Bash/Write), SolidCraft (MCP
`call_command`/`batch`), `.scad`. Not covered: Onshape, and an existing Orca script run by name only.

| Moment | Do |
|---|---|
| A request about a physical shape arrives | write the IR header and what is known before touching anything |
| A new fact arrives (VLM reading, caliper value, user correction) | update the IR first, the CAD second |
| About to change CAD | the change must already exist in the IR and have been rendered |
| CAD exported or edited | `compare.py` IR vs export; report match or the differences |
| Handing part of it to a subagent or another model | pass IR + the compare command |
| "Is it right?" from anyone | answer from a compare or a render, never from memory of the script |

**Skip:** slicing/printing an unchanged file, a one-dimension tweak of an existing parametric CAD model, software
"models", 2D-only graphics.

## What each participant gets

| Who | Gives to the IR | Gets from the IR | Never |
|---|---|---|---|
| **Orchestrator (you)** | decisions, evidence tags, the frame | compact state: volume, bbox, genus, sections, clearances | holds the shape in prose |
| **VLM** (`/sauronseye`, `claude -p`, scanruler views) | primitives, counts, relations, visible differences, all `HYPOTHESIS` | a render in the same view as the photo, plus one precise question ("is the boss on the left face?") | supplies millimetres as fact |
| **CAD app** | exported STL; measurements read from it | feature list and named parameters to transcribe | becomes the source of truth for intent before `match` |
| **Subagent / Qwen** | a candidate IR or CAD script | IR text + compare command as its pass/fail check | gets a prose description only |
| **User** | one known dimension, corrections | a render and the list of `HYPOTHESIS` numbers to confirm, before CAD work | is asked what the IR or a measurement already answers |

## Glossary (use these names, nothing else)

| Term | Meaning |
|---|---|
| **IR** | `model.forma`: parametric script, the current belief about the shape |
| **REF** | measured truth: a watertight mesh (scan, vendor STL). Never edited |
| **hypothesis** | a dimension or feature read by a VLM or guessed; not REF |
| **frame** | mm, Z up, origin and axes chosen once and written in the IR header. All inputs must be in it |

## Where it lives

- Work in RAM: `/dev/shm/forma/<task>/`. **Lost at reboot**: copy `model.forma` (and REF) to the project at each
  milestone and at the end.
- Live in-RAM scene: MCP `forma` (now served by `sculta-mcp`: `eval`, `inspect`, `tx`, `export`) when the project has it
  (`~/.claude/scripts/mcp-scope install forma <dir>`, next session). Otherwise CLI: the script is the state, replaying
  it takes milliseconds.
- Language: `sculta spec` (core), `sculta spec --topic curves|deform|uv|remesh|scene`. Read it before writing the first
  script of a session.

## Writing the IR

One named part or scalar per real feature, evidence on every number. This header and these tags are what a CAD
transcription or a subagent reads:

```
# frame: mm, Z up, origin = centre of the bottom face, X = long side
units("mm")
w = 40        # MEASURED caliper
h = 10        # MEASURED REF section
bore_r = 5    # HYPOTHESIS photo 2, VLM
plate = box(w, 30, h, z0=0)
  | cut(cyl(bore_r, h + 4, at=(0,0,h/2)))
```

Tags: `MEASURED` (instrument or REF), `GIVEN` (user/datasheet), `HYPOTHESIS` (seen or inferred). Report them as such;
a HYPOTHESIS never becomes MEASURED because the model rendered.

## Tools on the IR

```bash
sculta eval --strict --critique model.forma          # volume, bbox, genus, watertight, lint
sculta eval --scene --render view.png --view quad model.forma   # front|back|right|left|top|iso: show it to a VLM
sculta eval --scene --draw views.svg model.forma     # 3-view drawing
sculta eval --out model.stl model.forma              # .step: Sculta writes analytic B-rep faces (bores = cylinders); forma's was faceted. Open-in-CAD not yet verified
~/.claude/skills/forma-model/scripts/compare.py REF CAND [--z Z]... [--tol-pct 0.5] [--tol-len 0.2]
```
In scripts: `section(part, z)` (loops, area), `clearance(a, b)`, `load("file.stl")`.

`compare.py` takes `.forma` or mesh files and prints JSON: exit 0 match, 1 differ, 2 refused. `missing_*` = in REF
but not in CAND, `extra_*` = the reverse; their bboxes say **where** to look; `slices` loop counts catch small holes
that volume misses. It only sees 5 Z slices by default: add `--z` through each known feature, and features smaller
than the volume tolerance between slices stay invisible.

## Fitting and native verbs

**Forma does not fit.** It constructs and verifies. Delegate fitting to a fitter and write the result back into the IR
with its residual: `r = 4.98  # MEASURED scanruler cylinder fit, rms 0.03`.

| Where | Mesh in | Fit / measure | Verify |
|---|---|---|---|
| ScanRuler | `scan_open` | `element_fit`, `scan_segment`, `reverse_section_fit` | `reverse_body_compare` |
| SolidCraft (`solidcraft-cli mcp` on behemoth; `find_commands`, `call_command`, `batch`) | `file.insert_mesh` | `sketch.fit_curves_to_section`, `measure` | `inspect.compare` |
| Orca CAD (`/tmp/orca-cad.sock` on behemoth, `describe_tools`) | `import_mesh` | `query_topology`, `slice_body`, `measure` | `validate_against` |

The CAD's own compare checks CAD against the scan; `compare.py` checks the IR against either, before and after.

## Orca CAD bridge (use it instead of hand-writing socket calls)

```bash
~/.claude/skills/forma-model/scripts/orca_bridge.py model.forma --fresh            # build + export + compare
~/.claude/skills/forma-model/scripts/orca_bridge.py model.forma                    # variables changed: edit in place
~/.claude/skills/forma-model/scripts/orca_bridge.py model.forma --sock /tmp/orca-cad.sock   # the window the user sees
```
Default socket is the rig on behemoth (`/tmp/orca-test.sock`, start it with the `orca-cad-rig` skill's `rigstart.sh`;
its profile needs `enable_cad_feature`). Design work the user asked to see goes to the live socket. `--fresh`
**discards the open document**: never on the live one without the user saying so.
Supported IR: `units("mm")`, scalar variables, `box`, `cyl`, `extrude2d` (no holes; `rot` none, (90,0,0) or (90,0,90)),
`cut`/`add`/`intersect`, named parts as tools, `mirror(x)` (boxes, polygons), a trailing bare name to pick the part,
`at=`/`z0=`. Anything else is refused before the CAD is touched. It reorders unions so each touches the body and drops
a repeated tool. **In-place edits carry variables only**: a changed literal number shows as `differ`, so make editable
numbers variables. Frame offset (`modeling_origin`) is handled. Examples: `scripts/example.forma`,
`~/projects/Forma/calicat/model.forma` (43 features, built and matched in 2 s).

## Loops

**Reverse engineer from a mesh.** Check REF is watertight and in mm and in the frame (align first, e.g. ScanRuler)
→ read `section(ref, z)` at several heights → write the IR → `compare.py REF model.forma` → fix the biggest
difference → repeat until `match`.

**Reverse engineer from images.** VLM (`/sauronseye`, or `claude -p` with the image) lists primitives, counts and
relations as HYPOTHESIS → IR → render the matching view → VLM names the visible differences → fix. No numeric match
is possible without one known length: ask for it or measure it.

**Generate CAD.** Settle the IR first (cheap), show the render, then transcribe: scalars → `App::VarSet`, each part
and boolean → Sketch/Pad/Pocket/Pattern (FreeCAD rules in the global CLAUDE.md), in the CAD window the user watches.
Then export STL from the CAD and `compare.py model.forma cad.stl`. Done only on `match`, or with the differences
listed (fillets and threads the IR lacks).

**Delegation.** A subagent gets the IR text plus the compare command as its check, not a prose description.

## Limits

- Mesh engine: no sketches, constraints or true B-rep. Curves are polygons (`segs=`), so a CAD cylinder differs
  slightly from the IR one; raise `segs` or the tolerance, do not chase it.
- Import caps: **200,000 triangles / 32 MB**. Above it `load()` says only "STL is neither valid binary nor UTF-8 ASCII":
  decimate outside Forma first. `compare.py` also refuses non-watertight input: repair first.
- `load()` in an IR compared by `compare.py` needs an absolute path (the script is run from a RAM copy).
- No automatic alignment: an offset frame shows up as large missing + extra.
- **A real scan never gives `match`** at the default tolerance: surface noise alone was 2.5 % (calicat, 2026-12-16). Judge
  by mean error `(missing_vol + extra_vol) / area` (0.08 mm there, good) and a deviation heat map (ScanRuler
  `deviation_align` + `deviation_hotspots`). CAD vs IR must still `match`.
- Scan to REF: align and reduce in ScanRuler (`align_auto`, `align_datum`, `mesh_reduce`), drop sliver components, then
  `pymeshfix` if Forma reports self-intersection.
- FreeCAD transcription: `VarSet` properties named `h` or `d` break expressions (time units); write `* 1 mm`.
