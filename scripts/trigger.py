#!/usr/bin/env python3
import sys
import os
import re
import json

PROMPT_TEXT = (
    "SHAPE TASK: invoke Skill forma-model before the first geometry, "
    "measurement interpretation or CAD call (no announcement, no permission). "
    "If this prompt is not about a physical 3D shape, ignore this line."
)
PRE_TEXT = (
    "forma-model: CAD change without an IR. Invoke Skill forma-model, write "
    "model.forma (dimensions tagged MEASURED/GIVEN/HYPOTHESIS), then repeat "
    "this call. For a trivial edit of an existing model just repeat the call; "
    "this gate fires once."
)
POST_TEXT = (
    "forma-model: CAD exported. Run "
    "~/.claude/skills/forma-model/scripts/compare.py <model.forma> "
    "<export.stl> and report match or the differences before calling it done."
)

VERBS = [
    "model", "remodel", "design", "draw", "generate", "create", "make",
    "recreate", "rebuild", "need", "turn", "convert", "modella", "modellami",
    "rimodella", "disegna", "disegnami", "progetta", "genera", "crea",
    "ricrea", "ricostruisci", "fammi",
    "serve", "modifica", "rifai", "rifammelo", "rifare", "fai", "replicate",
    "copy", "measure", "misura", "misurare", "modify", "fix", "print", "stampare",
]
NOUNS = [
    "3d", "stl", "step", "stp", "bracket", "enclosure", "mount", "knob",
    "gear", "adapter", "adaptor", "housing", "part", "case", "holder",
    "clip", "cap", "spacer", "flange", "staffa", "supporto", "pezzo",
    "scatola", "custodia", "tappo", "manopola", "ingranaggio", "adattatore",
    "distanziale", "flangia",
    "hinge", "latch", "lid", "lever", "scan", "scansione", "modello",
    "cerniera", "coperchio", "leva", "gancio", "vano", "ghiera", "perno",
]
# ponytail: word lists; add the missed word (and a case in test_trigger.py) when one slips through.
# software talk that reuses shape words
SOFTWARE = r"\b(class|column|table|code|codice|python|function|funzione|api|database|schema|parser|commit)\b"

CAD_TOOL_RE = re.compile(
    r'^mcp__freecad[\w-]*__(create_object|edit_object|execute_code|insert_part_from_library)$'
)
SCANRULER_CAD_RE = re.compile(
    r'^mcp__scanruler__reverse_(build|feature_add|plan_set)$'
)
SCANRULER_EXPORT_RE = re.compile(
    r'^mcp__scanruler__reverse_export_(stl|step)$'
)
FREECAD_EXEC_RE = re.compile(r'^mcp__freecad[\w-]*__execute_code$')
SOLIDCRAFT_TOOL_RE = re.compile(
    r'^mcp__(claude_ai_)?[Ss]olid[Cc]raft[\w-]*__(call_command|batch)$'
)
SOLIDCRAFT_READONLY_PREFIXES = ("inspect.", "file.export", "engine.")
SOLIDCRAFT_READONLY_COMMANDS = (
    "inspect_design", "measure", "body_topology", "list_commands", "describe_command",
)
# Orca CAD is driven by JSON-RPC on a unix socket, so its calls hide in shell/Write text.
ORCA_SOCK_MARKERS = ("orca-cad.sock", "orca-test.sock")
ORCA_COMMAND_TOOLS = (
    "Bash",
    "mcp__claude_ai_Claude_Nativedev_MCP__run_command",
)
ORCA_CHANGE_RE = re.compile(
    r'\b(?:extrude|revolve|fillet|chamfer|hole|hole_styled|boolean|pattern|shell'
    r'|draft|mirror|transform|sketch_begin|sketch_add|sketch_commit|primitive'
    r'|loft|sweep|cut|thread|set_feature_expr|set_variable|set_parameter'
    r'|import_step|import_mesh|push_pull|extrude_circle|extrude_rect)\b'
)


def state_directory():
    d = os.environ.get("FORMA_TRIGGER_STATE")
    if d:
        return d
    try:
        uid = os.getuid()
    except AttributeError:
        uid = 0
    return "/tmp/forma-trigger-%d" % uid


def make_key(session_id, agent_id):
    raw = "" if session_id is None else str(session_id)
    if agent_id:
        raw = raw + "-" + str(agent_id)
    key = re.sub(r'[^A-Za-z0-9_-]', '', raw)
    if not key:
        key = "session"
    return key


def marker_path(state_dir, key):
    return os.path.join(state_dir, key)


def marker_exists(state_dir, key):
    return os.path.exists(marker_path(state_dir, key))


def open_key(state_dir, key):
    try:
        os.makedirs(state_dir, exist_ok=True)
        with open(marker_path(state_dir, key), "a"):
            pass
    except Exception:
        pass


def write_path(tool_input):
    p = tool_input.get("file_path")
    if p is None:
        p = tool_input.get("path")
    return "" if p is None else str(p)


def output(obj):
    try:
        print(json.dumps(obj))
        sys.stdout.flush()
    except Exception:
        pass


def emit_pre_deny():
    output({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": PRE_TEXT,
        }
    })


def emit_prompt(text):
    output({
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": text,
        }
    })


def emit_post():
    output({
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": POST_TEXT,
        }
    })


def is_cad_tool(tool_name):
    if CAD_TOOL_RE.match(tool_name):
        return True
    if SCANRULER_CAD_RE.match(tool_name):
        return True
    return False


def is_orca_text(text):
    return any(marker in text for marker in ORCA_SOCK_MARKERS)


def orca_change(text):
    return is_orca_text(text) and bool(ORCA_CHANGE_RE.search(text))


def solidcraft_command_ids(tool_name, tool_input):
    match = SOLIDCRAFT_TOOL_RE.match(tool_name)
    if not match:
        return []
    if match.group(2) == "call_command":
        command_id = tool_input.get("id")
        return [command_id] if isinstance(command_id, str) else []
    commands = tool_input.get("commands")
    if not isinstance(commands, list):
        return []
    return [
        c["command"] for c in commands
        if isinstance(c, dict) and isinstance(c.get("command"), str)
    ]


def solidcraft_readonly(command_id):
    if command_id in SOLIDCRAFT_READONLY_COMMANDS:
        return True
    return command_id.startswith(SOLIDCRAFT_READONLY_PREFIXES)


def shape_intent(text):
    low = text.lower()
    if re.search(r'reverse[\s\-]?engineer(?:ing)?', low):
        return True
    if "reverse ingegneria" in low:
        return True
    if re.search(r'\bcad\b', low):
        return True

    t = text
    for phrase in ("test case", "use case", "edge case", "one more step", "next step"):
        t = re.sub(re.escape(phrase), " ", t, flags=re.IGNORECASE)
    tl = t.lower()

    verb = any(re.search(r'\b' + re.escape(v) + r'\b', tl) for v in VERBS)
    noun = any(
        re.search(r'\b' + re.escape(n) + r'\b', tl)
        for n in NOUNS if n != "step"
    )
    if re.search(r'\bSTEP\b', t) or ".step" in tl:
        noun = True
    if re.search(SOFTWARE, tl) or re.search(r'\bprint(ing)?\b.*\.(stl|3mf|gcode)\b|print failed', tl):
        return False
    return verb and noun


def handle_pre(data, state_dir, key):
    tool_name = data.get("tool_name") or ""
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}

    if tool_name == "Skill":
        if tool_input.get("skill") == "forma-model":
            open_key(state_dir, key)
        return

    if tool_name == "Write":
        path = write_path(tool_input)
        if path.endswith(".forma"):
            open_key(state_dir, key)
            return
        content = tool_input.get("content")
        if isinstance(content, str) and orca_change(content):
            if not marker_exists(state_dir, key):
                open_key(state_dir, key)
                emit_pre_deny()
            return
        if path.endswith(".scad") or path.endswith(".FCMacro"):
            if not marker_exists(state_dir, key):
                open_key(state_dir, key)
                emit_pre_deny()
            return
        return

    if tool_name in ORCA_COMMAND_TOOLS:
        command = tool_input.get("command")
        if isinstance(command, str) and orca_change(command):
            if not marker_exists(state_dir, key):
                open_key(state_dir, key)
                emit_pre_deny()
        return

    if SOLIDCRAFT_TOOL_RE.match(tool_name):
        if any(
            not solidcraft_readonly(command_id)
            for command_id in solidcraft_command_ids(tool_name, tool_input)
        ):
            if not marker_exists(state_dir, key):
                open_key(state_dir, key)
                emit_pre_deny()
        return

    if is_cad_tool(tool_name):
        if not marker_exists(state_dir, key):
            open_key(state_dir, key)
            emit_pre_deny()
        return


def handle_prompt(data, state_dir, key):
    prompt = data.get("prompt")
    if not isinstance(prompt, str):
        return
    if marker_exists(state_dir, key):
        return
    if prompt.startswith("<"):
        return
    if shape_intent(prompt):
        emit_prompt(PROMPT_TEXT)


def handle_post(data):
    tool_name = data.get("tool_name") or ""
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}

    if tool_name in ORCA_COMMAND_TOOLS:
        command = tool_input.get("command")
        if isinstance(command, str) and is_orca_text(command) \
                and re.search(r'''\\*["']export\\*["']''', command):
            emit_post()
            return

    if SOLIDCRAFT_TOOL_RE.match(tool_name):
        if any(
            command_id.startswith("file.export")
            for command_id in solidcraft_command_ids(tool_name, tool_input)
        ):
            emit_post()
            return

    if SCANRULER_EXPORT_RE.match(tool_name):
        emit_post()
        return

    if FREECAD_EXEC_RE.match(tool_name):
        code = tool_input.get("code")
        if isinstance(code, str):
            for marker in ("Mesh.export", "exportStl", "exportStep", "Import.export"):
                if marker in code:
                    emit_post()
                    return


def run():
    try:
        data = as_bash(json.load(sys.stdin))
    except Exception:
        return
    if not isinstance(data, dict):
        return
    event = data.get("hook_event_name")
    state_dir = state_directory()
    key = make_key(data.get("session_id"), data.get("agent_id"))

    if event == "PreToolUse":
        handle_pre(data, state_dir, key)
    elif event == "UserPromptSubmit":
        handle_prompt(data, state_dir, key)
    elif event == "PostToolUse":
        handle_post(data)


CTX_TOOL = "mcp__plugin_context-mode_context-mode__ctx_execute"


def as_bash(data):
    if isinstance(data, dict) and data.get("tool_name") == CTX_TOOL:
        code = (data.get("tool_input") or {}).get("code", "")
        data = dict(data, tool_name="Bash", tool_input={"command": code})
    return data


def main():
    try:
        run()
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
