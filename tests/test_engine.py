from pathlib import Path

import pytest

from butterfly_effect.agent import render_report, run_agent, validate
from butterfly_effect.evidence import analyze, covered_index, snapshot
from butterfly_effect.runner import run_pytest
from demo import ROOT, build_demo


def test_demo_reports_two_independent_failures(tmp_path):
    base, candidate = build_demo(tmp_path)
    index = covered_index(base)
    assert index["status"] == "passed"
    report = run_agent(base, candidate, index, ROOT / "trace.yaml", backend="rules")
    expected = {"test_parcel.py::test_voucher", "test_parcel.py::test_after_voucher_boundary"}
    assert set(report["failure_ids"]) == expected
    assert report["analysis"]["reverse_acceptance"]["test_parcel.py::test_after_voucher_boundary"]
    markdown = render_report(report)
    assert "规则选择" in markdown
    assert "assert 39 == 40" in markdown


def test_unknown_config_forces_full_pool(tmp_path):
    base, candidate = build_demo(tmp_path)
    (candidate / "environment.toml").write_text("mode = 'development'", encoding="utf-8")
    index = covered_index(base)
    run = run_agent(base, candidate, index, ROOT / "trace.yaml", backend="rules")
    assert run["analysis"]["reasons"] == ["unknown_or_shared_configuration"]
    assert sorted(run["executed"]) == sorted(index["tests"])
    assert run["turns"][0]["fallback_added"]


def test_rejects_arbitrary_argument():
    context = {"test_pool": ["test_parcel.py::test_voucher"], "evidence": {"CHANGE": {}},
               "already_attempted": [], "remaining": 6, "round": 1}
    with pytest.raises(ValueError, match="invalid_test_or_budget"):
        validate({"action": "select", "tests": ["--collect-only"], "evidence": ["CHANGE"], "note": ""}, context)


def test_accepts_citations_to_supplied_edges_only():
    node = "test_parcel.py::test_voucher"
    context = {"test_pool": [node], "evidence": {"LINKS": [{"id": "R001"}], "PATHS": {node: ["E003"]}},
               "already_attempted": [], "remaining": 6, "round": 1}
    action = {"action": "select", "tests": [node], "evidence": ["R001", "E003"], "note": ""}
    assert validate(action, context) == [node]
    action["evidence"] = ["R999"]
    with pytest.raises(ValueError, match="unknown_evidence"):
        validate(action, context)


def test_stale_snapshot_and_zero_execution(tmp_path):
    base, candidate = build_demo(tmp_path)
    index = covered_index(base)
    index["snapshot"] = "wrong"
    graph = analyze(snapshot(base), snapshot(candidate), index, ROOT / "trace.yaml", True)
    assert "stale_or_incomplete_coverage" in graph["reasons"]
    empty = tmp_path / "empty"
    empty.mkdir()
    result = run_pytest(empty)
    assert result["executed"] == []
    assert result["status"] == "zero_execution"


def test_model_decisions_are_executed_and_feedback_drives_next_round(tmp_path):
    base, candidate = build_demo(tmp_path)
    index = covered_index(base)
    first = "test_parcel.py::test_voucher"
    next_id = "test_parcel.py::test_after_voucher_boundary"
    prompts = []

    def stub(context):
        prompts.append(context)
        assert context["round"] == len(prompts)
        if len(prompts) == 2:
            assert context["prior_tool_feedback"][0]["outcomes"] == {first: "failed"}
            assert context["prior_tool_feedback"][0]["exit_code"] == 1
        return {"backend": "stub", "result": {
            "action": "select", "tests": [first if len(prompts) == 1 else next_id],
            "evidence": ["CHANGE"], "note": "test double",
        }}

    run = run_agent(base, candidate, index, ROOT / "trace.yaml", backend="stub", decider=stub)
    assert set(run["failure_ids"]) == {first, next_id}
    assert run["real_calls"] == 0


def test_weakened_assertion_is_not_used_for_fixed_pool(tmp_path):
    base, candidate = build_demo(tmp_path)
    test = candidate / "test_parcel.py"
    test.write_text(test.read_text().replace("net_price(48, True) == 40", "net_price(48, True) >= 0"))
    index = covered_index(base)
    run = run_agent(base, candidate, index, ROOT / "trace.yaml", backend="rules")
    assert "test_parcel.py::test_voucher" in run["analysis"]["mandatory"]
    assert "test_parcel.py::test_voucher" in run["failure_ids"]

