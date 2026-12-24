import argparse
from pathlib import Path

from .agent import DISPLAY_NAME, INCOMPLETE, run_agent, save_report
from .evidence import covered_index


def main():
    parser = argparse.ArgumentParser(description=DISPLAY_NAME)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--backend", choices=("codex", "rules"), default="codex")
    parser.add_argument("--out", type=Path, default=Path("runs/demo"))
    options = parser.parse_args()
    index = covered_index(options.baseline.resolve())
    if index["status"] not in ("passed", "passed_with_skips"):
        parser.exit(2, f"baseline index failed: {index['status']}\n{index['run'].get('stdout', '')}\n")
    run = run_agent(options.baseline.resolve(), options.candidate.resolve(), index, options.trace,
                    include_trace=options.trace is not None, backend=options.backend)
    save_report(run, options.out)
    print(f"{DISPLAY_NAME} | {run['backend']} | {len(run['executed'])} executed | "
          f"{len(run['failure_ids'])} failed | {run['termination']} | {options.out}")
    if options.backend == "codex" and not (run["validated_loop"] or run["validated_guard_review"]):
        return 2
    if run["termination"] in INCOMPLETE:
        return 2
    return 1 if run["failure_ids"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

