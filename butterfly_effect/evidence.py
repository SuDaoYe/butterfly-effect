"""Versioned snapshot diff, approximate AST dependencies and coverage contexts."""
import ast
from collections import defaultdict, deque
from difflib import SequenceMatcher
import hashlib
from pathlib import Path
from time import perf_counter

import yaml

from .runner import run_pytest


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and not any(part.startswith(".") or part == "__pycache__"
                                       for part in p.relative_to(root).parts)}


def fingerprint(files):
    h = hashlib.sha256()
    for path, data in sorted(files.items()):
        h.update(path.encode() + b"\0" + hashlib.sha256(data).digest())
    return h.hexdigest()


def changes(before, after):
    result = {}
    for path in sorted(before.keys() | after.keys()):
        if before.get(path) == after.get(path):
            continue
        old = before.get(path, b"").decode("utf-8", errors="replace").splitlines()
        new = after.get(path, b"").decode("utf-8", errors="replace").splitlines()
        ops = SequenceMatcher(a=old, b=new, autojunk=False).get_opcodes()
        result[path] = {
            "old_lines": [n for op, a, b, _, _ in ops if op != "equal" for n in range(a+1, b+1)],
            "new_lines": [n for op, _, _, a, b in ops if op != "equal" for n in range(a+1, b+1)],
            "state": "added" if path not in before else "deleted" if path not in after else "modified",
        }
    return result


def symbols(files):
    spans, references, imported_modules, errors = {}, {}, {}, []
    modules = {path.removesuffix(".py").replace("/", "."): path for path in files if path.endswith(".py")}
    for path, source in files.items():
        if not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            errors.append(path)
            continue
        imports = {}
        module_refs = set()
        for statement in tree.body:
            if isinstance(statement, ast.ImportFrom):
                name = statement.module or ""
                if statement.level:
                    parts = path.removesuffix(".py").split("/")[:-statement.level]
                    name = ".".join(parts + ([name] if name else []))
                if name in modules:
                    module_refs.add(modules[name])
                    for alias in statement.names:
                        imports[alias.asname or alias.name] = (modules[name], alias.name)
            if isinstance(statement, ast.Import):
                for alias in statement.names:
                    if alias.name in modules:
                        module_refs.add(modules[alias.name])
                        imports[alias.asname or alias.name] = (modules[alias.name], "")
        imported_modules[path] = module_refs
        for statement in tree.body:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names = [statement.name]
            elif isinstance(statement, (ast.Assign, ast.AnnAssign)):
                targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                names = [target.id for target in targets if isinstance(target, ast.Name)]
            else:
                continue
            refs = set()
            called = {node.func for node in ast.walk(statement) if isinstance(node, ast.Call)}
            for node in ast.walk(statement):
                ref, dependency = None, "reads"
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                    module, name = imports.get(node.id, (path, node.id))
                    if name:
                        ref = f"{module}::{name}"
                elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                    target = imports.get(node.value.id)
                    if target and not target[1]:
                        ref = f"{target[0]}::{node.attr}"
                if node in called:
                    dependency = "calls"
                if ref:
                    refs.add((ref, dependency))
            for name in names:
                key = f"{path}::{name}"
                spans[key] = (path, statement.lineno, statement.end_lineno)
                references[key] = refs
    edges = sorted((ref, user, kind) for user, refs in references.items()
                   for ref, kind in refs if ref in spans and ref != user)
    return spans, edges, imported_modules, errors


def covered_index(root):
    started = perf_counter()
    before = snapshot(root)
    result = run_pytest(root, index=True)
    return {"snapshot": fingerprint(before), "tests": result["collected"], "contexts": result["contexts"],
            "status": result["status"], "seconds": perf_counter() - started, "run": result}


def _paths(seeds, edges):
    neighbors = defaultdict(list)
    for edge in edges:
        neighbors[edge["from"]].append(edge)
    paths = {seed: [] for seed in seeds}
    queue = deque(sorted(seeds))
    while queue:
        node = queue.popleft()
        for edge in neighbors[node]:
            if edge["to"] not in paths:
                paths[edge["to"]] = paths[node] + [edge["id"]]
                queue.append(edge["to"])
    return paths


def analyze(before, after, index, trace_path, include_trace):
    old_spans, old_edges, _, old_errors = symbols(before)
    new_spans, new_edges, _, new_errors = symbols(after)
    diff = changes(before, after)
    version, candidate = fingerprint(before), fingerprint(after)
    tests = sorted(index["tests"])
    base_paths = {node.partition("::")[0] for node in tests}
    changed_test_files = {p for p in diff if p in base_paths or Path(p).name.startswith("test_")}
    known_docs = {p for p in diff if p.startswith(("requirements/", "design/")) and p.endswith(".md")}
    danger = sorted(p for p in diff if p not in known_docs and (
        not p.endswith(".py") or Path(p).name in ("conftest.py", "__init__.py", "settings.py", "config.py")
        or p in changed_test_files - base_paths))
    reasons = []
    if danger:
        reasons.append("unknown_or_shared_configuration")
    if old_errors or new_errors:
        reasons.append("source_parse_error")
    if index["snapshot"] != version or index["status"] != "passed" or set(tests) - index["contexts"].keys():
        reasons.append("stale_or_incomplete_coverage")
    guards = sorted(node for node in tests if node.partition("::")[0] in changed_test_files)
    seeds = set()
    unresolved = []
    for path, change in diff.items():
        if path in changed_test_files or not path.endswith(".py"):
            continue
        hits = set()
        for spans, lines in ((old_spans, change["old_lines"]), (new_spans, change["new_lines"])):
            hits.update(node for node, (file, lo, hi) in spans.items()
                        if file == path and any(lo <= line <= hi for line in lines))
        seeds.update(hits)
        if not hits:
            unresolved.append(path)
    if unresolved:
        reasons.append("unresolved_code_change")
    code_edges, trace_edges = [], []

    def edge(bucket, src, dst, kind, source, rev):
        prefix = "E" if bucket is code_edges else "R"
        bucket.append({"id": f"{prefix}{len(bucket)+1:03}", "from": src, "to": dst,
                       "kind": kind, "source": source, "revision": rev})

    for src, dst, kind in sorted(set(old_edges) | set(new_edges)):
        present = []
        if (src, dst, kind) in old_edges:
            present.append(version)
        if (src, dst, kind) in new_edges:
            present.append(candidate)
        edge(code_edges, src, dst, kind, "AST", present)
    evidence_tests = {test: {"line_hits": [], "symbol_hits": []} for test in tests}
    for test, files in sorted(index["contexts"].items()):
        if test not in evidence_tests:
            continue
        for path, lines in sorted(files.items()):
            if path in diff and path not in changed_test_files:
                overlap = sorted(set(lines) & set(diff[path]["old_lines"]))
                if overlap:
                    evidence_tests[test]["line_hits"].append([path, overlap])
            if path in base_paths:
                continue
            for node, (file, lo, hi) in old_spans.items():
                if path == file and any(lo <= line <= hi for line in lines):
                    edge(code_edges, node, test, "executed_by", "coverage context", [version])
                    if node in seeds:
                        evidence_tests[test]["symbol_hits"].append(node)
        candidate_sym = test.split("[", 1)[0]
        if candidate_sym in old_spans and candidate_sym != test:
            edge(code_edges, candidate_sym, test, "parameter_case", "pytest collection", [version])
    for start in sorted(seeds):
        if not any(e["from"] == start for e in code_edges):
            reasons.append("unlinked_changed_symbol")
    code_paths = _paths(seeds, code_edges)
    trace_paths, artifacts, reverse_paths = {}, {}, {}
    if include_trace:
        if not trace_path or not trace_path.is_file():
            reasons.append("missing_trace")
        else:
            raw = trace_path.read_bytes()
            revision = hashlib.sha256(raw).hexdigest()
            trace = yaml.safe_load(raw)
            artifacts = trace["artifacts"]
            valid = old_spans.keys() | new_spans.keys() | set(tests) | artifacts.keys()
            for src, dst, kind in trace["links"]:
                if src not in valid or dst not in valid:
                    reasons.append("dangling_trace")
                    continue
                edge(trace_edges, src, dst, kind, "YAML (manual)", [revision, version])
                if dst in old_spans or dst in new_spans:
                    edge(trace_edges, dst, src, "affected_design", "YAML inverse (derived)", [revision, version])
            if known_docs - artifacts.keys():
                reasons.append("unlinked_document")
            trace_paths = _paths(seeds | (known_docs & artifacts.keys()), trace_edges + code_edges)
            for test in tests:
                reverse_paths[test] = [e["from"] for e in trace_edges if e["to"] == test and e["kind"] == "verifies"]
    return {
        "baseline": version, "candidate": candidate, "changes": diff, "seeds": sorted(seeds), "tests": tests,
        "code_edges": code_edges, "code_paths": code_paths, "coverage": evidence_tests, "mandatory": guards,
        "trace_edges": trace_edges, "trace_paths": trace_paths, "reverse_acceptance": reverse_paths,
        "artifact_context": {p: after[p].decode("utf-8", errors="replace")[:500] for p in known_docs & artifacts.keys() if p in after},
        "requirement_changes": sorted(p for p in known_docs if p.startswith("requirements/")),
        "reasons": sorted(set(reasons)), "limitations": ["Top-level AST names are approximate",
                                                           "Symbol-level coverage cannot distinguish order subrules"],
    }

