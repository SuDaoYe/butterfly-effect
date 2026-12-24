"""One-command demo with independently authored source and assertions."""
import argparse
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from butterfly_effect.agent import DISPLAY_NAME, run_agent, save_report
from butterfly_effect.evidence import covered_index
from butterfly_effect.runner import run_pytest

ROOT = Path(__file__).resolve().parent / "examples"


def build_demo(folder):
    baseline, candidate = folder / "base", folder / "candidate"
    ignore = shutil.ignore_patterns("__pycache__", ".pytest_cache")
    shutil.copytree(ROOT / "parcel_shop", baseline, ignore=ignore)
    shutil.copytree(baseline, candidate, ignore=ignore)
    pricing = candidate / "pricing.py"
    source = pricing.read_text(encoding="utf-8")
    assert source.count("subtotal - 8") == 1
    pricing.write_text(source.replace("subtotal - 8", "subtotal - 9"), encoding="utf-8")
    return baseline, candidate


def main():
    args = argparse.ArgumentParser(description=DISPLAY_NAME)
    args.add_argument("--backend", choices=("codex", "rules"), default="codex")
    args.add_argument("--out", type=Path, default=Path("runs/demo"))
    options = args.parse_args()
    with TemporaryDirectory(prefix="butterfly-demo-") as temp:
        baseline, candidate = build_demo(Path(temp))
        index = covered_index(baseline)
        assert index["status"] == "passed", index["run"]["stdout"]
        run = run_agent(baseline, candidate, index, ROOT / "trace.yaml", backend=options.backend)
        full = run_pytest(candidate, ["test_parcel.py"])
        run["full_reference"] = full
        run["cold_index_seconds"] = index["seconds"]
        save_report(run, options.out)
    print(f"{DISPLAY_NAME} | {run['backend']} | {len(run['executed'])} executed | "
          f"{len(run['failure_ids'])} failures | full={len(full['failure_ids'])} | {options.out}")
    if len(full["failure_ids"]) != 2 or not run["executed"] or not run["failure_ids"]:
        return 2
    return 0 if run["validated_loop"] or options.backend == "rules" else 2


if __name__ == "__main__":
    raise SystemExit(main())

