# SPDX-License-Identifier: Apache-2.0
"""Generate a small synthetic scenario matrix for demonstrating ``livingproof-results junit``."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from livingproof_results import GOLDEN_RUN_ID, ROLE_EVALUATOR_RESULT, RunWriter, copy_golden


def build_demo_matrix(root: Path) -> dict[str, str]:
    """Create demo PASS, FAIL, and missing-planned-trial inputs under ``root``."""
    root.mkdir(parents=True, exist_ok=True)
    golden_dir = root / "golden"
    if golden_dir.exists():
        shutil.rmtree(golden_dir)
    golden_store = copy_golden(golden_dir)
    pass_run = golden_store / "runs" / GOLDEN_RUN_ID

    fail_run = root / "runs" / "demo-fail"
    if fail_run.exists():
        shutil.rmtree(fail_run)
    eval_file = root / "demo-fail-result.json"
    eval_file.write_text(
        json.dumps({"verdict": "FAIL", "note": "Synthetic demo failure fixture."}, indent=2) + "\n",
        encoding="utf-8",
    )
    writer = RunWriter(fail_run, run_id="0193a8f0-0000-7000-8000-000000000099")
    writer.add_evaluator(
        "demo-evaluator",
        title="Demo evaluator",
        version="1.0.0",
        verdict="FAIL",
        participation="grading",
        reasons=["Synthetic fixture failure for JUnit CI display demo."],
    )
    writer.add_file(
        eval_file,
        ROLE_EVALUATOR_RESULT,
        title="Demo evaluator result",
        description="Synthetic demo JSON result used to demonstrate JUnit failure rendering.",
        producer="demo-evaluator",
    )
    writer.finish(
        trial="demo-stair-climb-fixture-bot-mock",
        verdict="FAIL",
        started_at="2026-12-07T06:00:00Z",
        scenario={"id": "demo-stair-climb", "version": "1.0.0", "sha256": "a" * 64},
        provenance={
            "verifier_version": "demo-fixture",
            "robot": {"name": "fixture-bot", "version": "1.0.0"},
            "simulator": {"name": "mock", "version": "1.0.0"},
            "completed_at": "2026-12-07T06:00:12.500Z",
        },
    )

    planned_path = root / "planned.json"
    planned_path.write_text(
        json.dumps(
            [
                {
                    "run_id": GOLDEN_RUN_ID,
                    "trial": "walk-hallway",
                    "scenario": "demo-walk-hallway",
                    "robot": "fixture-bot",
                    "variant": "golden-pass-demo",
                },
                {
                    "run_id": "0193a8f0-0000-7000-8000-000000000099",
                    "trial": "demo-stair-climb-fixture-bot-mock",
                    "scenario": "demo-stair-climb",
                    "robot": "fixture-bot",
                    "simulator": "mock",
                    "execution_mode": "simulation",
                    "variant": "synthetic-fail-demo",
                },
                {
                    "trial": "demo-missing-run",
                    "scenario": "demo-missing-trial",
                    "robot": "fixture-bot",
                    "simulator": "mock",
                    "execution_mode": "simulation",
                    "variant": "synthetic-infra-error-demo",
                },
            ],
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return {
        "pass_run": str(pass_run),
        "fail_run": str(fail_run),
        "planned": str(planned_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    paths = build_demo_matrix(args.out_dir)
    print(json.dumps(paths, indent=2))


if __name__ == "__main__":
    main()
