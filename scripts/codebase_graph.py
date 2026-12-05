"""Codebase graph indexing (Graphify-style AST map): emits docs/codebase_graph.json + .md so
contributors/agents can navigate module->symbol->import dependencies without full-file context stuffing."""
import ast, json
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
nodes, edges = [], []
for p in sorted((ROOT / "src").rglob("*.py")):
    mod = ".".join(p.relative_to(ROOT).with_suffix("").parts).replace(".__init__", "")
    t = ast.parse(p.read_text())
    syms = [n.name for n in t.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    nodes.append({"module": mod, "symbols": syms, "lines": len(p.read_text().splitlines())})
    for n in ast.walk(t):
        if isinstance(n, ast.ImportFrom) and n.level:
            base = mod.split(".")[: -n.level] if not p.name == "__init__.py" else mod.split(".")[: -n.level + 1]
            edges.append((mod, ".".join(base + ([n.module] if n.module else []))))
        elif isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("src"):
            edges.append((mod, n.module))
(ROOT / "docs").mkdir(exist_ok=True)
(ROOT / "docs" / "codebase_graph.json").write_text(json.dumps({"nodes": nodes, "edges": sorted(set(edges))}, indent=1))
md = ["# Codebase graph (AST map)", "", "```mermaid", "graph LR"] + [f'  {a.replace(".", "_")} --> {b.replace(".", "_")}' for a, b in sorted(set(edges)) if a != b] + ["```"]
(ROOT / "docs" / "codebase_graph.md").write_text("\n".join(md))
print(len(nodes), "modules,", len(set(edges)), "edges")
