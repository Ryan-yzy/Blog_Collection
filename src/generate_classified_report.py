from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_step(args: list[str]) -> None:
    print("+ " + " ".join(args))
    subprocess.run(args, cwd=ROOT, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run collection, classification, and PDF report generation.")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--model", default=None)
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args()

    python = sys.executable
    collect_cmd = [python, "src/collector.py", "run-all", "--days", str(args.days), "--limit", str(args.limit)]
    classify_cmd = [python, "src/classify_items.py", "--days", str(args.days)]
    if args.model:
        classify_cmd.extend(["--model", args.model])
    if args.no_llm:
        classify_cmd.append("--no-llm")
    render_cmd = [python, "src/render_pdf_report.py", "--latest"]

    run_step(collect_cmd)
    run_step(classify_cmd)
    run_step(render_cmd)


if __name__ == "__main__":
    main()
