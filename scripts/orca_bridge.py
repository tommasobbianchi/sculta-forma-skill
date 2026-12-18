#!/usr/bin/env python3
"""Build a Forma script (the IR) in Orca CAD over its socket, export STL, compare.

orca_bridge.py MODEL.forma [--host H|local] [--sock PATH] [--fresh] [--out export.stl]
Exit 0 match, 1 differ, 2 refused/error. Prints one JSON object.
"""
import argparse, ast, json, os, re, shutil, socket, struct, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
OPS = {"cut": "subtract", "add": "union", "intersect": "intersect"}


class Refused(Exception):
    pass


def parse(ir_text):
    # Forma allows "\n  | op"; Python does not.
    joined = re.sub(r"(#[^\n]*)?\n[ \t]+\|", " |", ir_text)
    try:
        return ast.parse(joined).body
    except SyntaxError as e:
        raise Refused(f"cannot parse line {e.lineno}: {(e.text or '').strip()}")


def num(node, env):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        raise Refused(f"unknown name {node.id}")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -num(node.operand, env)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
        a, b = num(node.left, env), num(node.right, env)
        if isinstance(node.op, ast.Add):
            return a + b
        if isinstance(node.op, ast.Sub):
            return a - b
        if isinstance(node.op, ast.Mult):
            return a * b
        if b == 0:
            raise Refused("division by zero")
        return a / b
    raise Refused(f"unsupported expression: {ast.unparse(node)}")


def has_name(node):
    return any(isinstance(n, ast.Name) for n in ast.walk(node))


def call_of(node, allowed):
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in allowed):
        raise Refused(f"unsupported: {ast.unparse(node)}")
    return node.func.id, node.args, {k.arg: k.value for k in node.keywords}


def vec(node, env):
    if not (isinstance(node, ast.Tuple) and len(node.elts) == 3):
        raise Refused(f"at= must be (x,y,z), got {ast.unparse(node)}")
    return [num(e, env) for e in node.elts], node.elts


def chain(node):
    """a | cut(b) | add(c) -> [a, cut(b), add(c)]"""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return chain(node.left) + [node.right]
    return [node]


PLANES = {(0, 0, 0): ("XY", 0), (90, 0, 0): ("XZ", 1), (90, 0, 90): ("YZ", 2)}
PRIMS = ("box", "cyl", "extrude2d")


def part_steps(node, parts, used):
    """An expression -> [(mode, primitive call, at)], at = None or (values, nodes). The first mode is "new"."""
    items = chain(node)
    head = items[0]
    if isinstance(head, ast.Name) and head.id in parts:
        used.add(head.id)
        steps = list(parts[head.id])
    else:
        call_of(head, PRIMS)
        steps = expand("new", head, None)
    for op in items[1:]:
        steps = steps + op_steps(op, parts, used)
    return steps


def expand(mode, prim, at):
    """A list at= (inside the primitive) gives one step per position."""
    kind, args, kw = call_of(prim, PRIMS)
    if isinstance(kw.get("at"), ast.List):
        out = []
        for i, element in enumerate(kw["at"].elts):
            one = ast.Call(prim.func, args, [ast.keyword(k, element if k == "at" else v) for k, v in kw.items()])
            out.append(("union" if mode == "new" and i else mode, one, at))
        return out
    return [(mode, prim, at)]


def negate(node):
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return node.operand
    if isinstance(node, ast.Constant):
        return ast.Constant(-node.value)
    return ast.UnaryOp(ast.USub(), node)


def operand(node, parts, used):
    """A primitive, a part name, or either `| mirror(x)` -> list of (mode, primitive, at)."""
    items = chain(node)
    head = items[0]
    if isinstance(head, ast.Name):
        if head.id not in parts:
            raise Refused(f"unknown part {head.id}")
        used.add(head.id)
        steps = list(parts[head.id])
    else:
        call_of(head, PRIMS)
        steps = expand("new", head, None)
    for op in items[1:]:
        _, args, kw = call_of(op, ("mirror",))
        if kw or len(args) != 1 or not (isinstance(args[0], ast.Name) and args[0].id == "x"):
            raise Refused(f"only mirror(x) is supported: {ast.unparse(op)}")
        copies = []
        for mode, prim, at in steps:
            kind, pargs, pkw = call_of(prim, PRIMS)
            if kind == "cyl" or at is not None:
                raise Refused(f"cannot mirror: {ast.unparse(prim)}")
            keywords, pargs = dict(pkw), list(pargs)
            if kind == "extrude2d":
                if "rot" in keywords and ast.unparse(keywords["rot"]) == "(90, 0, 90)":  # (y,z) profile, x = [z0,z1]
                    pargs[1], pargs[2] = negate(pargs[2]), negate(pargs[1])
                else:  # x is the first coordinate of the profile
                    if not (isinstance(pargs[0], ast.List) and all(isinstance(e, ast.Tuple) for e in pargs[0].elts)):
                        raise Refused(f"cannot mirror: {ast.unparse(prim)}")
                    pargs[0] = ast.List([ast.Tuple([negate(e.elts[0]), *e.elts[1:]], ast.Load()) for e in pargs[0].elts], ast.Load())
            if "at" in keywords:
                if not (isinstance(keywords["at"], ast.Tuple) and len(keywords["at"].elts) == 3):
                    raise Refused(f"at= must be (x,y,z), got {ast.unparse(keywords['at'])}")
                x, y, z = keywords["at"].elts
                keywords["at"] = ast.Tuple([negate(x), y, z], ast.Load())
            copies.append(("union", ast.Call(prim.func, pargs, [ast.keyword(k, v) for k, v in keywords.items()]), None))
        steps = steps + copies
    return steps


def op_steps(op, parts, used):
    opname, args, kw = call_of(op, tuple(OPS))
    if len(args) != 1 or set(kw) - {"at"}:
        raise Refused(f"unsupported arguments: {ast.unparse(op)}")
    mode = OPS[opname]
    tool = operand(args[0], parts, used)
    if len(tool) > 1:
        # a compound tool is only the same as its steps one by one when it is a plain union
        if any(m not in ("new", "union") for m, _, _ in tool) and isinstance(args[0], ast.Name):
            raise Refused(f"a part with cuts cannot be used as a tool: {ast.unparse(op)}")
        if mode == "intersect":
            raise Refused(f"intersect needs a single primitive: {ast.unparse(op)}")
    at = kw.get("at")
    ats = at.elts if isinstance(at, ast.List) else [at]
    if at is not None and any(own is not None for _, _, own in tool):
        raise Refused(f"at= on a part already placed with at= is not supported: {ast.unparse(op)}")
    return [(mode, prim, a if a is not None else own) for a in ats for _, prim, own in tool]


def bbox(prim, at, env):
    """((x0, x1), (y0, y1), (z0, z1)), or None when the arguments are not understood (emit refuses them)."""
    kind, args, kw = call_of(prim, PRIMS)
    try:
        if kind == "extrude2d":
            us, vs = zip(*((num(u, env), num(v, env)) for u, v in (e.elts for e in args[0].elts)))
            u, v, w = (min(us), max(us)), (min(vs), max(vs)), (num(args[1], env), num(args[2], env))
            rot = tuple(vec(kw["rot"], env)[0]) if "rot" in kw else (0, 0, 0)
            if rot == (90, 0, 0):
                return u, (-w[1], -w[0]), v
            return (w, u, v) if rot == (90, 0, 90) else (u, v, w)
        size = [num(a, env) for a in args]
        centre = list(vec(kw["at"], env)[0]) if "at" in kw else [0, 0, 0]
        if "z0" in kw:
            centre[2] = num(kw["z0"], env) + size[-1] / 2
        if at is not None:
            centre = [c + o for c, o in zip(centre, at[0])]
        span = size if kind == "box" else [2 * size[0], 2 * size[0], size[1]]
        return tuple((c - d / 2, c + d / 2) for c, d in zip(centre, span))
    except (Refused, AttributeError, ValueError, IndexError, TypeError):
        return None


def touching_first(steps, env):
    """Within a run of unions, take first the one that touches what is already there: Orca booleans act on
    one body, so a union that touches nothing yet would open a second body and lose the later cuts."""
    out, solid, i = [], [], 0
    while i < len(steps):
        j = i + 1
        while j < len(steps) and steps[j][0] == steps[i][0]:
            j += 1
        # the same tool twice in one run changes nothing, and Orca refuses a cut that removes nothing
        unique = {(ast.dump(prim), repr(at and at[0])): (mode, prim, at) for mode, prim, at in steps[i:j]}
        run = [(step, bbox(step[1], step[2], env)) for step in unique.values()]
        while run:
            k = next((n for n, (step, b) in enumerate(run)
                      if step[0] != "union" or b is None or any(all(p[0] <= q[1] + 1e-6 and q[0] <= p[1] + 1e-6 for p, q in zip(b, o))
                                          for o in solid)), 0)
            step, b = run.pop(k)
            out.append(step)
            if b is not None and step[0] in ("new", "union"):
                solid.append(b)
        i = j
    return out


def plan(ir_text):
    env, variables, commands, datums, types = {}, [], [], {}, []
    features, mm = 0, False

    def named(node):
        return node is not None and has_name(node)

    def datum(base, offset, expr):
        """Name of the sketch plane at `offset` from base plane 0=XY, 1=XZ, 2=YZ."""
        nonlocal features
        if abs(offset) < 1e-9 and expr is None:
            return ("XY", "XZ", "YZ")[base]
        key = (base, round(offset, 9), expr)
        if key not in datums:
            datums[key] = len(datums)
            commands.append({"command": "plane", "params": {"base": base, "offset": offset}})
            types.append("Plane")
            if expr:
                commands.append({"command": "set_feature_expr",
                                 "params": {"feature": features, "field": "plane_offset", "expr": expr}})
            features += 1
        return f"datum:{datums[key]}"

    def polygon(plane, points, distance, mode, distance_expr):
        """points: [(u, v, u_node_or_None, v_node_or_None)]; a node is kept only to bind its expression."""
        nonlocal features
        n = len(points)
        entities = [{"type": "line", "p0": list(points[i][:2]), "p1": list(points[(i + 1) % n][:2])} for i in range(n)]
        constraints = [{"type": "coincident", "a": f"{i}.end", "b": f"{(i + 1) % n}.start"} for i in range(n)]
        binds = []
        for i, (u, v, un, vn) in enumerate(points):
            for orientation, relation, value, node in (("horizontal", "vertical_points", u, un),
                                                       ("vertical", "horizontal_points", v, vn)):
                if abs(value) < 1e-9:
                    if named(node):
                        raise Refused(f"cannot bind a zero coordinate to {ast.unparse(node)}")
                    constraints.append({"type": relation, "a": "origin", "b": f"{i}.start"})
                    continue
                if named(node):
                    binds.append((len(constraints), ast.unparse(node)))
                constraints.append({"type": "distance", "a": "origin", "b": f"{i}.start",
                                    "orientation": orientation, "value": value})
        sketch = features
        commands.extend([{"command": "sketch_begin", "params": {"plane": plane}},
                         {"command": "sketch_add", "params": {"entities": entities, "infer": False}},
                         {"command": "sketch_constrain", "params": {"atomic": True, "constraints": constraints}},
                         {"command": "sketch_commit", "params": {}}])
        commands.extend({"command": "set_feature_expr",
                         "params": {"feature": sketch, "field": f"dim:{k}", "expr": e}} for k, e in binds)
        commands.append({"command": "extrude", "params": {"sketch": sketch, "distance": distance, "boolean": mode}})
        if distance_expr:
            commands.append({"command": "set_feature_expr",
                             "params": {"feature": sketch + 1, "field": "distance", "expr": distance_expr}})
        types.extend(["Sketch", "Extrude"])
        features += 2

    def emit_polygon(prim, op_at, mode):
        _, args, kw = call_of(prim, ("extrude2d",))
        if len(args) != 3 or set(kw) - {"rot"} or op_at is not None:
            raise Refused(f"unsupported arguments: {ast.unparse(prim)}")
        rot = tuple(vec(kw["rot"], env)[0]) if "rot" in kw else (0, 0, 0)
        if rot not in PLANES:
            raise Refused(f"rot must be (0,0,0), (90,0,0) or (90,0,90): {ast.unparse(prim)}")
        name, base = PLANES[rot]
        if not (isinstance(args[0], ast.List) and len(args[0].elts) >= 3
                and all(isinstance(e, ast.Tuple) and len(e.elts) == 2 for e in args[0].elts)):
            raise Refused(f"extrude2d needs at least 3 (x,y) points: {ast.unparse(prim)}")
        points = [(num(u, env), num(v, env), u, v) for u, v in (e.elts for e in args[0].elts)]
        z0_node, z1_node = args[1], args[2]
        z0, z1 = num(z0_node, env), num(z1_node, env)
        if not z1 - z0 > 0:
            raise Refused(f"z1 must be above z0: {ast.unparse(prim)}")
        if name == "XZ":  # rot=(90,0,0) sends the extrusion to -Y
            offset, expr = -z1, f"-({ast.unparse(z1_node)})" if named(z1_node) else None
        else:
            offset, expr = z0, ast.unparse(z0_node) if named(z0_node) else None
        distance_expr = (f"{ast.unparse(z1_node)} - ({ast.unparse(z0_node)})"
                         if named(z0_node) or named(z1_node) else None)
        polygon(datum(base, offset, expr), points, z1 - z0, mode, distance_expr)

    def emit(prim, op_at, mode):
        nonlocal features
        kind, args, kw = call_of(prim, PRIMS)
        if kind == "extrude2d":
            return emit_polygon(prim, op_at, mode)
        n = 3 if kind == "box" else 2
        if len(args) != n or set(kw) - {"at", "z0"}:
            raise Refused(f"unsupported arguments: {ast.unparse(prim)}")
        size = [num(a, env) for a in args]
        centre, src = [0, 0, 0], [None, None, None]
        if "at" in kw:
            centre, src = vec(kw["at"], env)
            src = list(src)
        own = list(src)  # the primitive's own centre expressions
        height = size[-1]
        if "z0" in kw:
            centre[2] = num(kw["z0"], env) + height / 2
        # the start height as an expression, so a variable edit moves the tool too
        z_terms = [kw["z0"]] if "z0" in kw else [src[2]] if src[2] is not None else []
        half = [] if "z0" in kw else [args[-1]]
        if op_at is not None and op_at[1][2] is not None:
            z_terms.append(op_at[1][2])
        z_expr = None
        if any(has_name(t) for t in z_terms + half):
            z_expr = " + ".join(f"({ast.unparse(t)})" for t in z_terms) or "0"
            if half:
                z_expr += f" - ({ast.unparse(half[0])})/2"
        if op_at is not None:
            off, off_src = op_at
            for i in range(3):
                # two sources for one centre: no single expression to bind
                src[i] = off_src[i] if own[i] is None else None
                centre[i] += off[i]
        z = centre[2] - height / 2
        if kind == "box" and (abs(centre[0]) > 1e-9 or abs(centre[1]) > 1e-9):
            corners = []
            for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                point, nodes = [], []
                for i, sign in ((0, su), (1, sv)):
                    point.append(centre[i] + sign * size[i] / 2)
                    c = src[i] if src[i] is not None else ast.Constant(centre[i])
                    node = None
                    if named(src[i]) or named(args[i]):  # written out as "(centre) - (size)/2"
                        node = ast.Name(f"({ast.unparse(c)}) {'-' if sign < 0 else '+'} ({ast.unparse(args[i])})/2", ast.Load())
                    nodes.append(node)
                corners.append((*point, *nodes))
            polygon(datum(0, z, z_expr), corners, height, mode,
                    ast.unparse(args[-1]) if has_name(args[-1]) else None)
            return
        plane = datum(0, z, z_expr)
        if kind == "box":
            p = {"plane": plane, "width": size[0], "height": size[1], "distance": height, "boolean": mode}
            for field, a in (("width_expr", args[0]), ("height_expr", args[1])):
                if has_name(a):
                    p[field] = ast.unparse(a)
            command = "extrude_rect"
        else:
            p = {"plane": plane, "diameter": 2 * size[0], "x": centre[0], "y": centre[1],
                 "distance": height, "boolean": mode}
            if has_name(args[0]):
                p["diameter_expr"] = f"2*({ast.unparse(args[0])})"
            for field, node in (("x_expr", src[0]), ("y_expr", src[1])):
                if node is not None and has_name(node):
                    p[field] = ast.unparse(node)
            command = "extrude_circle"
        commands.append({"command": command, "params": p})
        extrude = features + 1
        types.extend(["Sketch", "Extrude"])
        features += 2
        if has_name(args[-1]):
            commands.append({"command": "set_feature_expr",
                             "params": {"feature": extrude, "field": "distance", "expr": ast.unparse(args[-1])}})

    parts, used, final = {}, set(), None
    body = parse(ir_text)
    for index, st in enumerate(body):
        if isinstance(st, ast.Expr):
            if isinstance(st.value, ast.Name):
                if index != len(body) - 1 or st.value.id not in parts:
                    raise Refused(f"unsupported statement: {st.value.id}")
                final = st.value.id
                continue
            _, args, _ = call_of(st.value, ("units",))
            if not (len(args) == 1 and isinstance(args[0], ast.Constant) and args[0].value == "mm"):
                raise Refused('only units("mm") is supported')
            mm = True
            continue
        if not (isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name)):
            raise Refused(f"unsupported statement: {ast.unparse(st)[:80]}")
        name, head = st.targets[0].id, chain(st.value)[0]
        if isinstance(head, ast.Call) or (isinstance(head, ast.Name) and head.id in parts):
            taken = set()
            steps = part_steps(st.value, parts, taken)
            used |= taken - {name}
            used.discard(name)
            parts[name] = steps
            continue
        env[name] = num(st.value, env)
        variables.append((name, ast.unparse(st.value)))
    if not mm:
        raise Refused('the IR must say units("mm")')
    roots = [final] if final else [n for n in parts if n not in used]
    if not roots:
        raise Refused("no part in the IR")
    for name in roots:
        steps = [(mode, prim, vec(at, env) if isinstance(at, ast.AST) else at) for mode, prim, at in parts[name]]
        for mode, prim, at in touching_first(steps, env):
            emit(prim, at, mode)
    return {"variables": variables, "commands": commands, "types": types}


class FinerCircles(ast.NodeTransformer):
    def visit_Call(self, node):
        self.generic_visit(node)
        if isinstance(node.func, ast.Name) and node.func.id == "cyl":
            node.keywords.append(ast.keyword(arg="segs", value=ast.Constant(128)))
        return node


def reference_ir(ir_text):
    """The IR with fine circles, so the compare measures the CAD and not Forma's 32 segments."""
    tree = FinerCircles().visit(ast.Module(body=parse(ir_text), type_ignores=[]))
    return ast.unparse(ast.fix_missing_locations(tree)).replace("units('mm')", 'units("mm")') + "\n"


def shift_stl(path, origin):
    data = bytearray(open(path, "rb").read())
    count = struct.unpack_from("<I", data, 80)[0]
    if len(data) != 84 + 50 * count:
        raise Refused("export is not a binary STL")
    for tri in range(count):
        for v in range(3):
            at = 84 + 50 * tri + 12 + 12 * v
            xyz = struct.unpack_from("<3f", data, at)
            struct.pack_into("<3f", data, at, *(c - o for c, o in zip(xyz, origin)))
    open(path, "wb").write(data)


class Orca:
    def __init__(self, path):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(120)
        self.sock.connect(path)
        self.file = self.sock.makefile("rw")
        self.id = 0

    def call(self, method, **params):
        self.id += 1
        self.file.write(json.dumps({"jsonrpc": "2.0", "id": self.id, "method": method, "params": params}) + "\n")
        self.file.flush()
        reply = json.loads(self.file.readline() or '{"error": {"message": "socket closed"}}')
        result = reply.get("result")
        if "error" in reply:
            raise Refused(f"{method}: {reply['error'].get('message')}")
        if isinstance(result, dict) and result.get("ok") is False:
            raise Refused(f"{method}: {result.get('error') or json.dumps(result)[:300]}")
        return result


def run(args):
    start = time.time()
    text = open(args.model).read()
    todo = plan(text)  # refuse before touching the CAD
    tmp = tempfile.mkdtemp(prefix="orca-bridge-")
    tunnel = None
    local = args.host == "local"
    try:
        path = args.sock
        if not local:
            path = os.path.join(tmp, "orca.sock")
            mux = os.path.join(tmp, "mux")
            tunnel = subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-nNT", "-M", "-S", mux,
                                       "-o", "ExitOnForwardFailure=yes", "-L", f"{path}:{args.sock}", args.host])
            for _ in range(100):
                if os.path.exists(path):
                    break
                time.sleep(0.1)
        orca = Orca(path)
        batch = [{"command": "set_variable", "params": {"name": n, "expr": e}} for n, e in todo["variables"]]
        design = orca.call("inspect_design")
        same = (not args.fresh and [f.get("type") for f in design.get("features", [])] == todo["types"]
                and set(design.get("variables") or {}) == {n for n, _ in todo["variables"]})
        if same:  # edit the part that is open, never rebuild it
            batch = [c for c in batch if design["variables"][c["params"]["name"]] != c["params"]["expr"]]
        else:
            orca.call("new_document", **({"discard_changes": True} if args.fresh else {}))
            batch += todo["commands"]
        origin = orca.call("describe_scene")["modeling_origin"]
        if batch:
            orca.call("batch", commands=batch, rollback=True, verbose=False)
        design = orca.call("inspect_design")
        if design.get("error_feature", -1) != -1:
            raise Refused(f"feature {design['error_feature']} failed to build")
        remote = f"/tmp/forma-bridge-{os.getpid()}.stl"
        orca.call("export", path=remote)
        out = args.out or os.path.splitext(args.model)[0] + ".orca.stl"
        if local:
            shutil.copyfile(remote, out)
        else:
            subprocess.run(["scp", "-q", "-o", "BatchMode=yes", "-o", f"ControlPath={mux}", f"{args.host}:{remote}", out], check=True)
        shift_stl(out, origin)
        ref = os.path.join(tmp, "ref.forma")
        open(ref, "w").write(reference_ir(text))
        cmp = subprocess.run([sys.executable, os.path.join(HERE, "compare.py"), ref, out],
                             capture_output=True, text=True)
        verdict = json.loads(cmp.stdout)
        bodies = [{"volume": b.get("volume"),
                   "bbox": {k: [c - o for c, o in zip(b["bbox"][k], origin)] for k in ("min", "max")}}
                  for b in design.get("bodies", [])]
        print(json.dumps({"ok": cmp.returncode != 2, "features": len(design.get("features", [])), "bodies": bodies,
                          "variables": len(todo["variables"]), "mode": "update" if same else "build",
                          "calls": len(batch), "export": out, "compare": verdict,
                          "seconds": round(time.time() - start, 2)}))
        return cmp.returncode
    finally:
        if tunnel:
            tunnel.terminate()
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("model")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--sock", default="/tmp/orca-test.sock", help="the live window is /tmp/orca-cad.sock")
    ap.add_argument("--fresh", action="store_true", help="discard whatever the document holds")
    ap.add_argument("--out")
    try:
        return run(ap.parse_args())
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e) or type(e).__name__}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
