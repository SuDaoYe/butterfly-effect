"""Bounded selection, test execution, feedback and report."""
from collections import Counter
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter

from .evidence import analyze, snapshot
from .model import PROMPT_VERSION, codex_decide
from .runner import run_pytest

LIMIT = 6
MAX_ROUNDS = 2
DISPLAY_NAME = "Butterfly）））Effect"
TASK = "Assess a version change against the frozen regression test pool. Prioritize impacted behaviors and explain residual risk."


def model_context(graph, feedback, used, remaining, round_number):
    evidence = {"CHANGE": {"files": graph["changes"], "symbols": graph["seeds"]}}
    for position, test in enumerate(graph["tests"], 1):
        hits = graph["coverage"][test]
        if hits["line_hits"] or hits["symbol_hits"] or test in graph["code_paths"]:
            evidence[f"C{position:02}"] = {
                "test": test, "baseline_covered_changed_lines": hits["line_hits"],
                "baseline_executed_changed_symbols": hits["symbol_hits"],
                "code_path": graph["code_paths"].get(test, []),
            }
    if graph["artifact_context"]:
        evidence["TRACE"] = graph["artifact_context"]
    if graph["trace_edges"]:
        evidence["LINKS"] = [{key: edge[key] for key in ("id", "from", "to", "kind")}
                             for edge in graph["trace_edges"]]
    if graph["trace_paths"]:
        evidence["PATHS"] = {node: path for node, path in graph["trace_paths"].items() if node in graph["tests"]}
        evidence["ASSERTION_LINKS"] = {node: links for node, links in graph["reverse_acceptance"].items() if links}
    return {"task": TASK, "test_pool": graph["tests"], "already_attempted": sorted(used),
            "remaining": remaining, "round": round_number, "protected": graph["mandatory"],
            "prior_tool_feedback": feedback, "evidence": evidence}


def validate(action, context):
    if not isinstance(action, dict) or set(action) != {"action", "tests", "evidence", "note"}:
        raise ValueError("schema")
    tests, evidence = action["tests"], action["evidence"]
    if (not isinstance(tests, list) or not isinstance(evidence, list)
            or not all(isinstance(item, str) for item in tests + evidence)
            or not isinstance(action["note"], str)):
        raise ValueError("schema_types")
    available = set(context["test_pool"]) - set(context["already_attempted"])
    if set(tests) - available or len(tests) != len(set(tests)) or len(tests) > context["remaining"]:
        raise ValueError("invalid_test_or_budget")
    available_evidence = set(context["evidence"])
    available_evidence.update(link["id"] for link in context["evidence"].get("LINKS", []))
    for item in context["evidence"].values():
        if isinstance(item, dict):
            available_evidence.update(item.get("code_path", []))
    for path in context["evidence"].get("PATHS", {}).values():
        available_evidence.update(path)
    if set(evidence) - available_evidence:
        raise ValueError("unknown_evidence")
    if action["action"] == "stop" and not tests and context["round"] > 1:
        return tests
    if action["action"] != "select" or not tests or not evidence:
        raise ValueError("action_without_tests_or_evidence")
    return tests


def rules_decide(graph, context):
    candidates = sorted(set(context["test_pool"]) - set(context["already_attempted"]))
    direct = {node for node in candidates if graph["coverage"][node]["line_hits"]}
    traced = {node for node in candidates if node in graph["trace_paths"]
              and any(part.startswith("R") for part in graph["trace_paths"][node])}
    ranked = sorted(candidates, key=lambda node: (node not in direct, node not in traced,
                                                  node not in graph["code_paths"], node))
    tests = ranked[:min(3, context["remaining"])] if context["round"] == 1 else []
    return {"backend": "rules", "result": {"action": "select" if tests else "stop", "tests": tests,
            "evidence": ["CHANGE"], "note": "离线排序优先覆盖变更行、显式追踪和静态依赖。"}}


def shadow(candidate, before, pool, target):
    """Make a disposable working tree and preserve the original fixed assertions."""
    shutil.copytree(candidate, target, ignore=shutil.ignore_patterns(".*", "__pycache__"))
    for filename in sorted({node.partition("::")[0] for node in pool}):
        file = target / filename
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(before[filename])


def run_agent(baseline, candidate, index, trace, *, include_trace=True, backend="codex",
              decider=None):
    started = perf_counter()
    before, after = snapshot(baseline), snapshot(candidate)
    graph = analyze(before, after, index, trace, include_trace)
    turns, used, feedback = [], set(), []
    termination, remaining = "round_limit", LIMIT
    with TemporaryDirectory(prefix="butterfly-shadow-") as folder:
        root = Path(folder) / "candidate"
        shadow(candidate, before, graph["tests"], root)
        for round_number in range(1, MAX_ROUNDS + 1):
            context = model_context(graph, feedback.copy(), used, remaining, round_number)
            if decider:
                decision = decider(context)
            elif backend == "codex":
                decision = codex_decide(context)
            else:
                decision = rules_decide(graph, context)
            error = decision.get("error")
            try:
                if error:
                    raise ValueError(error)
                proposed = validate(decision["result"], context)
            except ValueError as invalid:
                proposed = []
                error = str(invalid)
            mandatory = [test for test in graph["mandatory"] if test not in used]
            extra = sorted(set(graph["tests"]) - used) if graph["reasons"] or error else []
            chosen = list(dict.fromkeys(proposed + mandatory + extra))
            event = {"round": round_number, "prompt_version": PROMPT_VERSION, "input": context,
                     "decision": decision, "validation_error": error, "accepted_model_ids": proposed,
                     "protected_ids": mandatory, "fallback_added": [x for x in extra if x not in proposed + mandatory],
                     "selected_ids": chosen, "tool": None}
            turns.append(event)
            if not chosen:
                termination = "model_stop" if not error else "decision_error"
                break
            result = run_pytest(root, chosen)
            used.update(chosen)
            remaining -= len(proposed)
            event["tool"] = result
            feedback.append({"round": round_number, "outcomes": result["outcomes"], "exit_code": result["exit_code"],
                             "status": result["status"]})
            if result["status"] in ("timeout", "tool_error", "test_error", "zero_execution"):
                termination = result["status"]
                break
            if not set(graph["tests"]) - used or remaining <= 0:
                if round_number < MAX_ROUNDS and decision["backend"] == "codex" and not error:
                    context = model_context(graph, feedback.copy(), used, 0, round_number + 1)
                    final = codex_decide(context) if not decider else decider(context)
                    try:
                        validate(final["result"], context)
                        final_error = None
                    except ValueError as invalid:
                        final_error = final.get("error") or str(invalid)
                    turns.append({"round": round_number + 1, "prompt_version": PROMPT_VERSION,
                                  "input": context, "decision": final, "validation_error": final_error,
                                  "accepted_model_ids": [], "protected_ids": [], "fallback_added": [],
                                  "selected_ids": [], "tool": None})
                termination = "pool_exhausted" if not set(graph["tests"]) - used else "selection_budget"
                break
    tools = [turn["tool"] for turn in turns if turn["tool"]]
    outcomes = {node: outcome for result in tools for node, outcome in result["outcomes"].items()}
    executed = sorted({node for result in tools for node in result["executed"]})
    failure_ids = sorted({node for result in tools for node in result["failure_ids"]})
    token_totals = Counter()
    for turn in turns:
        token_totals.update(turn["decision"].get("usage") or {})
    if not executed and termination == "model_stop":
        termination = "zero_execution"
    real_calls = sum(turn["decision"].get("usage") is not None for turn in turns)
    return {"product": DISPLAY_NAME, "backend": backend, "tracing": include_trace, "analysis": graph,
            "turns": turns, "executed": executed, "outcomes": outcomes, "failure_ids": failure_ids,
            "seconds": perf_counter() - started, "termination": termination, "real_calls": real_calls,
            "validated_loop": bool(len(turns) >= 2 and turns[0]["accepted_model_ids"]
                                   and turns[0]["tool"] and turns[0]["tool"]["executed"]
                                   and all(turn["validation_error"] is None for turn in turns)
                                   and real_calls == len(turns)),
            "token_totals": dict(token_totals) if real_calls else None}


def render_report(run):
    graph = run["analysis"]
    lines = [f"# {DISPLAY_NAME} 回归报告", "", f"运行后端 {run['backend']}，真实模型响应 {run['real_calls']}。",
             f"终止原因 {run['termination']}，实际执行 {len(run['executed'])}/{len(graph['tests'])}，"
             f"发现 {len(run['failure_ids'])} 条失败断言。", "",
             "## 波及证据", "", "变化文件 " + "、".join(graph["changes"]),
             "变更符号 " + ("、".join(graph["seeds"]) or "无"),
             "保守扩测原因 " + ("、".join(graph["reasons"]) or "无"), ""]
    edges = {edge["id"]: edge for edge in graph["trace_edges"] + graph["code_edges"]}
    for test in run["executed"]:
        path = graph["trace_paths"].get(test) or graph["code_paths"].get(test, [])
        steps = " → ".join([edges[path[0]]["from"]] + [edges[p]["to"] for p in path]) if path else "无连续证据"
        links = graph["reverse_acceptance"].get(test, [])
        lines.append(f"- {test}，{run['outcomes'][test]}。{steps}。逆向验收关系 {', '.join(links) or '无'}。")
    lines.extend(["", "## 决策与后续核验", ""])
    for turn in run["turns"]:
        decision = turn["decision"].get("result") or {}
        label = "模型接受" if turn["decision"]["backend"] == "codex" else "规则选择"
        lines.append(f"- 第 {turn['round']} 轮。{label} {len(turn['accepted_model_ids'])}，"
                     f"保护测试 {len(turn['protected_ids'])}，回退新增 {len(turn['fallback_added'])}。"
                     f"{decision.get('note', '')}")
        for key, kind in (("protected_ids", "按历史断言保护"), ("fallback_added", "保守扩测")):
            if turn[key]:
                lines.append(f"  - {kind}：" + "、".join(turn[key]))
    if run["failure_ids"]:
        lines.extend(["", "## 失败断言与修订线索", ""])
        for turn in run["turns"]:
            result = turn["tool"]
            if not result:
                continue
            for test in result["failure_ids"]:
                detail = result["phases"][test]["call"]["detail"]
                assertion = [line[1:].strip() for line in detail.splitlines() if line.startswith("E ")]
                explanation = " / ".join(assertion[:3]) or detail.strip().splitlines()[-1]
                lines.append(f"- 第 {turn['round']} 轮 {test}。{explanation}")
        lines.append("先核对失败字段对应的验收关系，沿变更符号和数据使用路径定位逻辑。"
                     "在修订实现后重跑历史断言，并对失败字段补一组临界点和相邻通过点。"
                     "完整堆栈位于 trace.json 的 turns.tool.phases。")
    if graph["requirement_changes"]:
        lines.append("需求文档发生变化。按批准版本编写独立断言并验证；固定池通过仍需核验新要求。")
    unrun = sorted(set(graph["tests"]) - set(run["executed"]))
    if unrun:
        lines.append(f"尚有 {len(unrun)} 条用例未执行：" + "、".join(unrun))
    lines.append("函数粒度会混合不同业务分支。实际参数、失败和跳过详情见 trace.json。")
    return "\n".join(lines) + "\n"


def save_report(run, out):
    out.mkdir(parents=True, exist_ok=True)
    (out / "trace.json").write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "report.md").write_text(render_report(run), encoding="utf-8")

