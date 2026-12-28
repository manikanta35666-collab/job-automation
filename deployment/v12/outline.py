"""Structural outline of the pinned private engines (names, signatures, call graph, short identifier
constants). Prints no function bodies, no knowledge, no data. Used once to place the V12 overlay."""
import ast, os, re, sys
from pathlib import Path

ENG = Path(os.environ["RUNNER_TEMP"]) / "v11-private" / "engines"
IDENT = re.compile(r"^[A-Za-z_][\w .:/-]{0,48}$")

def dotted(n):
    if isinstance(n, ast.Name): return n.id
    if isinstance(n, ast.Attribute):
        b = dotted(n.value); return (b + "." if b else "") + n.attr
    if isinstance(n, ast.Call): return dotted(n.func) + "()"
    return ""

def outline(fn, indent):
    calls, strs = [], []
    for n in ast.walk(fn):
        if isinstance(n, ast.Call):
            d = dotted(n.func)
            if d and d not in calls: calls.append(d)
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and IDENT.match(n.value) and n.value not in strs:
            strs.append(n.value)
    args = ast.unparse(fn.args)
    print(f"{indent}def {fn.name}({args})  [lines {fn.lineno}-{fn.end_lineno}]")
    print(f"{indent}   calls: {', '.join(calls)[:900]}")
    print(f"{indent}   ids:   {', '.join(repr(s) for s in strs)[:600]}")

for mod in sys.argv[1:]:
    tree = ast.parse((ENG / mod).read_text())
    print(f"\n===== {mod} ({len(tree.body)} top-level nodes)")
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            print("import", ast.unparse(node)[:200])
        elif isinstance(node, ast.Assign):
            names = [dotted(t) for t in node.targets]
            v = node.value
            shown = repr(v.value)[:60] if isinstance(v, ast.Constant) and isinstance(v.value, (str, int, float)) and len(str(v.value)) < 60 else type(v).__name__
            print("const", names, "=", shown)
        elif isinstance(node, ast.FunctionDef):
            outline(node, "")
        elif isinstance(node, ast.ClassDef):
            print(f"class {node.name}({', '.join(dotted(b) for b in node.bases)})")
            for m in node.body:
                if isinstance(m, ast.FunctionDef): outline(m, "   ")
