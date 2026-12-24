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
    assert run["analysis"]["mandatory"] == ["test_parcel.py::test_voucher"]
    assert "test_parcel.py::test_voucher" in run["failure_ids"]


def test_shared_test_setup_keeps_file_level_protection(tmp_path):
    base, candidate = build_demo(tmp_path)
    test = candidate / "test_parcel.py"
    test.write_text(test.read_text().replace("from pricing import net_price",
                                             "from pricing import net_price\n\nSHARED_INPUT = 42"))
    index = covered_index(base)
    graph = analyze(snapshot(base), snapshot(candidate), index, ROOT / "trace.yaml", True)
    assert set(graph["mandatory"]) == set(index["tests"])


def test_invalid_trace_and_hidden_configuration_force_review(tmp_path):
    base, candidate = build_demo(tmp_path)
    (candidate / ".env").write_text("APP_MODE=sample", encoding="utf-8")
    trace = tmp_path / "trace.yaml"
    trace.write_text("links: [invalid", encoding="utf-8")
    index = covered_index(base)
    run = run_agent(base, candidate, index, trace, backend="rules")
    assert {"invalid_trace", "unknown_or_shared_configuration"} <= set(run["analysis"]["reasons"])
    assert run["executed"] == sorted(index["tests"])


def test_all_call_skips_are_not_a_pass(tmp_path):
    test = tmp_path / "test_skip.py"
    test.write_text("import pytest\ndef test_deferred():\n    pytest.skip('not checked')\n")
    result = run_pytest(tmp_path, ["test_skip.py::test_deferred"])
    assert result["status"] == "all_skipped"
    assert result["outcomes"] == {"test_skip.py::test_deferred": "skipped"}


def test_requested_test_deselected_by_project_is_incomplete(tmp_path):
    (tmp_path / "test_case.py").write_text("def test_probe():\n    assert True\n")
    (tmp_path / "conftest.py").write_text(
        "def pytest_collection_modifyitems(items):\n    items.clear()\n"
    )
    result = run_pytest(tmp_path, ["test_case.py::test_probe"])
    assert result["status"] == "incomplete_selection"
    assert result["missing_requested"] == ["test_case.py::test_probe"]


def test_assertion_guard_covers_parameter_instances_and_test_caller(tmp_path):
    base, candidate = tmp_path / "base", tmp_path / "candidate"
    base.mkdir()
    candidate.mkdir()
    text = ("import pytest\n\n@pytest.mark.parametrize('value', [1, 2])\n"
            "def test_values(value):\n    assert value > 0\n\n"
            "def test_caller():\n    test_values(1)\n\n"
            "def test_unrelated():\n    assert True\n")
    (base / "test_example.py").write_text(text, encoding="utf-8")
    (candidate / "test_example.py").write_text(text.replace("value > 0", "value >= 0"), encoding="utf-8")
    index = covered_index(base)
    graph = analyze(snapshot(base), snapshot(candidate), index, None, False)
    assert set(graph["mandatory"]) == {
        "test_example.py::test_values[1]", "test_example.py::test_values[2]",
        "test_example.py::test_caller",
    }


def test_high_risk_review_has_one_model_round_after_full_execution(tmp_path):
    base, candidate = build_demo(tmp_path)
    (candidate / "settings.toml").write_text("mode = 'normal'", encoding="utf-8")
    index = covered_index(base)
    prompts = []

    def stub(context):
        prompts.append(context)
        assert context["remaining"] == 0
        assert context["prior_tool_feedback"][0]["outcomes"]["test_parcel.py::test_voucher"] == "failed"
        return {"backend": "stub", "result": {"action": "stop", "tests": [], "evidence": ["CHANGE"], "note": ""}}

    run = run_agent(base, candidate, index, ROOT / "trace.yaml", backend="stub", decider=stub)
    assert len(prompts) == 1
    assert run["termination"] == "guarded_review"
    assert run["executed"] == sorted(index["tests"])
    assert not run["validated_loop"]



def test_cli_reports_baseline_timeout(monkeypatch, capsys):
    import sys
    import pytest
    from butterfly_effect import __main__ as cli
    monkeypatch.setattr(sys, "argv", ["test", "--baseline", ".", "--candidate", "."])
    monkeypatch.setattr(cli, "covered_index", lambda _: {"status": "timeout", "run": {}})
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    assert "baseline index failed: timeout" in capsys.readouterr().err
