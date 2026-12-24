import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

WORKER = Path(__file__).with_name("worker.py")
TIMEOUT = 45


def run_pytest(root, targets=(), *, index=False, testmon=False):
    settings = {"targets": list(targets), "index": index, "testmon": testmon}
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    for name in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "TESTMON_DATAFILE", "PYTHONPATH"):
        env.pop(name, None)
    with TemporaryDirectory(prefix="butterfly-pytest-") as temp:
        request, response = Path(temp) / "request.json", Path(temp) / "result.json"
        request.write_text(json.dumps(settings), encoding="utf-8")
        started = perf_counter()
        try:
            child = subprocess.run([sys.executable, str(WORKER), str(request), str(response)], cwd=root,
                                   env=env, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=TIMEOUT, check=False)
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "exit_code": None, "seconds": perf_counter() - started,
                    "settings": settings, "executed": [], "outcomes": {}, "failure_ids": []}
        seconds = perf_counter() - started
        result = {"collected": [], "phases": {}, "contexts": {}}
        if response.exists():
            result.update(json.loads(response.read_text(encoding="utf-8")))
        outcomes = {}
        for node, phases in result["phases"].items():
            if any(data["outcome"] == "failed" for phase, data in phases.items() if phase != "call"):
                outcomes[node] = "error"
            elif any(data["outcome"] == "failed" for data in phases.values()):
                outcomes[node] = "failed"
            elif any(data["outcome"] == "skipped" for data in phases.values()):
                outcomes[node] = "skipped"
            elif "call" in phases:
                outcomes[node] = "passed"
            else:
                outcomes[node] = "incomplete"
        executed = sorted(node for node, phases in result["phases"].items() if "call" in phases)
        requested_ids = {target for target in targets if "::" in target}
        missing_requested = sorted(target for target in requested_ids
                                   if not any(node == target or node.startswith((target + "[", target + "::"))
                                              for node in outcomes))
        failures = sorted(node for node, outcome in outcomes.items() if outcome == "failed")
        if child.returncode not in (0, 1, 5) or not response.exists():
            status = "tool_error"
        elif any(o in ("error", "incomplete") for o in outcomes.values()):
            status = "test_error"
        elif missing_requested:
            status = "incomplete_selection"
        elif failures:
            status = "failures"
        elif outcomes and all(outcome == "skipped" for outcome in outcomes.values()):
            status = "all_skipped"
        elif not executed:
            status = "zero_execution"
        elif child.returncode != 0:
            status = "tool_error"
        elif "skipped" in outcomes.values():
            status = "passed_with_skips"
        else:
            status = "passed"
        result.update(exit_code=child.returncode, executed=executed, outcomes=outcomes, failure_ids=failures,
                      missing_requested=missing_requested,
                      seconds=seconds, status=status, settings=settings, stdout=child.stdout, stderr=child.stderr)
        return result

