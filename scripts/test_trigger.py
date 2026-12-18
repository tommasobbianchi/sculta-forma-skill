#!/usr/bin/env python3
"""Trigger policy of forma-model, as cases. Run: python3 test_trigger.py"""
import json, os, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
ENV = dict(os.environ, FORMA_TRIGGER_STATE=tempfile.mkdtemp())

def hook(payload, raw=None):
    r = subprocess.run([sys.executable, os.path.join(HERE, "trigger.py")], input=raw if raw is not None else json.dumps(payload),
                       capture_output=True, text=True, env=ENV)
    assert r.returncode == 0, f"must always exit 0: {r.returncode} {r.stderr[-500:]}"
    return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

def prompt(text, sid):
    return hook({"hook_event_name": "UserPromptSubmit", "session_id": sid, "prompt": text})

def tool(name, inp, sid, event="PreToolUse", **extra):
    return hook({"hook_event_name": event, "session_id": sid, "tool_name": name, "tool_input": inp, **extra})

YES = ["reverse engineer this bracket", "reverse-engineering of the latch", "modella una staffa per il sensore",
       "design a case for the ESP32", "I need a 3D printable mount for the camera", "fammi il CAD di questo pezzo",
       "turn this scan into a STEP", "ricrea questo tappo dalla foto", "generate an STL of a knob",
       "disegna un supporto da stampare", "remodel part.stl with a larger hole", "progetta l'adattatore per l'aspiratore",
       "mi serve una staffa a L per il termistore", "questo pezzo è rotto, rifammelo uguale", "measure the scan and rebuild the latch",
       "fai un modello 3D del vano batteria", "modifica il supporto aggiungendo due fori", "replicate this hinge from the photos"]
NO = ["fix the data model in the API", "what model are you", "slice and print benchy.3mf", "fai il commit",
      "add support for dark mode", "write a test case for the parser", "mount the network share",
      "design the database schema", "the print failed, check the nozzle", "print part.stl on the P1S",
      "make a use case diagram", "add a part number column to the table", "create a holder class in python",
      "the case study needs a summary", "update the STEP export code", "crea un report delle spese", "one more step: create the user", "<task-notification> design a bracket </task-notification>"]
for i, t in enumerate(YES):
    o = prompt(t, f"y{i}")
    assert o and o["hookEventName"] == "UserPromptSubmit" and "forma-model" in o["additionalContext"], f"should fire: {t!r} got {o}"
for i, t in enumerate(NO):
    o = prompt(t, f"n{i}")
    assert o is None, f"should stay silent: {t!r} got {o}"

CAD = ["mcp__freecad-behemoth__create_object", "mcp__freecad-beast__execute_code", "mcp__freecad__edit_object",
       "mcp__scanruler__reverse_build", "mcp__scanruler__reverse_feature_add"]
for i, n in enumerate(CAD):
    o = tool(n, {}, f"c{i}")
    assert o and o["permissionDecision"] == "deny" and "forma-model" in o["permissionDecisionReason"], f"first {n} must be denied: {o}"
    assert tool(n, {}, f"c{i}") is None, f"second {n} must pass"
o = tool("Write", {"file_path": "/x/part.scad"}, "scad")
assert o and o["permissionDecision"] == "deny", f".scad write gated: {o}"
for n in ["mcp__freecad-beast__get_view", "mcp__scanruler__session_state", "mcp__bambu__slice_and_print"]:
    assert tool(n, {}, "ro") is None, f"read-only/other tool gated: {n}"
assert tool("Write", {"file_path": "/x/a.py"}, "ro") is None, "ordinary write gated"
# using the skill or writing the IR opens the gate
assert tool("Skill", {"skill": "forma-model"}, "s1") is None
assert tool(CAD[0], {}, "s1") is None, "skill used, must pass"
assert prompt(YES[0], "s1") is None, "skill used, no more reminders"
assert tool("Write", {"file_path": "/dev/shm/forma/t/model.forma"}, "s2") is None
assert tool(CAD[0], {}, "s2") is None, "IR written, must pass"
# a subagent has its own gate
assert tool(CAD[0], {}, "s1", agent_id="sub1")["permissionDecision"] == "deny", "subagent gated separately"
# after CAD export: ask for the comparison
for n, inp in [("mcp__scanruler__reverse_export_stl", {}), ("mcp__freecad-beast__execute_code", {"code": "Mesh.export([o], '/tmp/a.stl')"}),
               ("mcp__freecad-beast__execute_code", {"code": "shape.exportStl('a.stl')"})]:
    o = tool(n, inp, "p", event="PostToolUse")
    assert o and o["hookEventName"] == "PostToolUse" and "compare.py" in o["additionalContext"], f"export must ask compare: {n} {o}"
assert tool("mcp__freecad-beast__execute_code", {"code": "print(1)"}, "p", event="PostToolUse") is None, "no export, silent"
# Orca CAD (unix socket, via scripts/ssh) and SolidCraft (MCP or CLI)
ORCA = [("Bash", {"command": """ssh h 'python3 -c "call(\\"extrude\\", sock=\\"/tmp/orca-cad.sock\\")"'"""}),
        ("Write", {"file_path": "/x/build.py", "content": "S='/tmp/orca-cad.sock'\ncall('sketch_begin', {})"}),
        ("mcp__claude_ai_Claude_Nativedev_MCP__run_command", {"command": "echo '{\"method\":\"primitive\"}' | nc -U /tmp/orca-test.sock"}),
        ("mcp__solidcraft__call_command", {"id": "feature.extrude", "params": {}}),
        ("mcp__claude_ai_Solidcraft__batch", {"commands": [{"command": "sketch.create"}]}),
        ("mcp__solidcraft-live__batch", {"commands": [{"command": "feature.fillet"}]})]
for i, (n, inp) in enumerate(ORCA):
    o = tool(n, inp, f"oc{i}")
    assert o and o.get("permissionDecision") == "deny", f"Orca/SolidCraft change must be gated: {n} {inp} {o}"
for n, inp in [("Bash", {"command": "ssh h 'echo describe_scene | nc -U /tmp/orca-cad.sock'"}),
               ("Bash", {"command": "git log --grep extrude"}), ("Bash", {"command": "ls -l /tmp/orca-cad.sock"}),
               ("Write", {"file_path": "/x/notes.md", "content": "how to extrude in blender"}),
               ("mcp__solidcraft__inspect_design", {}), ("mcp__solidcraft__find_commands", {"query": "extrude"}),
               ("mcp__solidcraft__call_command", {"id": "inspect.compare"}),
               ("mcp__solidcraft__batch", {"commands": [{"command": "inspect.compare"}, {"command": "file.export_stl"}]})]:
    assert tool(n, inp, "ro2") is None, f"read-only must pass: {n} {inp}"
for n, inp in [("Bash", {"command": "python3 -c 'call(\"export\",{\"path\":\"/tmp/a.stl\"})' # /tmp/orca-cad.sock"}),
               ("mcp__solidcraft__call_command", {"id": "file.export_stl"}),
               ("mcp__solidcraft__batch", {"commands": [{"command": "file.export_step"}]})]:
    o = tool(n, inp, "p2", event="PostToolUse")
    assert o and "compare.py" in o["additionalContext"], f"export must ask compare: {n} {inp} {o}"
assert tool("Bash", {"command": "ssh h 'export DISPLAY=:10; ls /tmp/orca-test.sock'"}, "ex", event="PostToolUse") is None, "shell export is not a CAD export"
o = tool("mcp__plugin_context-mode_context-mode__ctx_execute", {"language": "python", "code": "s='/tmp/orca-cad.sock'; call('extrude')"}, "ctx")
assert o and o["permissionDecision"] == "deny", f"ctx_execute must be gated: {o}"
assert hook(None, raw="not json") is None, "garbage input is silent"
print("OK")
