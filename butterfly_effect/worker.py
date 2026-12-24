"""Isolated pytest process. This module is invoked with a fixed argument list."""
import json
import sys
from pathlib import Path

from coverage import Coverage
import pytest


class Observer:
    def __init__(self, coverage):
        self.coverage = coverage
        self.collected = []
        self.phases = {}

    def pytest_collection_finish(self, session):
        self.collected = [item.nodeid for item in session.items]

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_protocol(self, item):
        if self.coverage:
            self.coverage.switch_context(item.nodeid)
        yield
        if self.coverage:
            self.coverage.switch_context("")

    def pytest_runtest_logreport(self, report):
        record = {"outcome": report.outcome, "seconds": report.duration}
        if report.failed or report.skipped:
            record["detail"] = report.longreprtext
        if hasattr(report, "wasxfail"):
            record["xfail"] = str(report.wasxfail)
        self.phases.setdefault(report.nodeid, {})[report.when] = record


def main():
    settings = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    root = Path.cwd()
    sys.path.insert(0, str(root))
    coverage = Coverage(data_file=None, source=[str(root)]) if settings["index"] else None
    observer = Observer(coverage)
    if coverage:
        coverage.start()
    args = ["-q", "-p", "no:cacheprovider", "--rootdir", str(root)]
    if settings["testmon"]:
        args += ["-p", "testmon.pytest_testmon", "--testmon"]
    args.extend(settings["targets"])
    code = int(pytest.main(args, plugins=[observer]))
    contexts = {}
    if coverage:
        coverage.stop()
        data = coverage.get_data()
        for filename in sorted(data.measured_files()):
            path = Path(filename).resolve()
            if not path.is_relative_to(root):
                continue
            for line, ids in data.contexts_by_lineno(filename).items():
                for nodeid in ids:
                    if nodeid:
                        contexts.setdefault(nodeid, {}).setdefault(path.relative_to(root).as_posix(), []).append(line)
    result = {"exit_code": code, "collected": observer.collected, "phases": observer.phases, "contexts": contexts}
    Path(sys.argv[2]).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())

