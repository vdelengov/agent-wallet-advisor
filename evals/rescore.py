"""Re-score a saved eval run with the current scoring rules. No API calls.

    uv run python -m evals.rescore evals/results/2026-11-29-claude-haiku-5-5.json

Uses each run's saved final answer and tool-call arguments. Tool results are taken from the
saved scoring fields, or recomputed from the library with the scenario's pinned date when an
older results file doesn't have them. Judge verdicts already in the file are reused: a stale-data
caveat the judge accepted stays accepted; override verdicts are kept for review only.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

from evals import run as runner
from evals import scoring


def rescore(path: Path) -> dict[str, Any]:
    saved = json.loads(path.read_text(encoding="utf-8"))
    data = scoring.load_scenarios()
    by_id = {s["id"]: s for s in data["scenarios"]}
    per_scenario = []
    for entry in saved["scenarios"]:
        scenario = by_id[entry["id"]]
        today = scoring.scenario_today(scenario, data)
        key = scoring.answer_key(scenario, today)
        runs = []
        for old in entry["runs"]:
            calls = []
            for c in old["tool_calls"]:
                structured = c.get("structured")
                if structured is None and c["name"] == "best_card" and not c["is_error"]:
                    structured = scoring.reconstruct_result(c["arguments"], today)
                calls.append({**c, "structured": structured})
            scored = scoring.score_run(scenario, key, {"tool_calls": calls, "final_answer": old["final_answer"]})
            if old.get("judge_caveat") and key and key["caveat_expected"] and not scored["checks"]["caveat_surfaced"]:
                scored["checks"]["caveat_surfaced"] = True
                scored["failures"] = [f for f in scored["failures"] if not f.startswith("caveat")]
            judged = {k: old[k] for k in ("judge_caveat", "judge_override_reason") if k in old}
            keep = {k: old[k] for k in ("run", "stop_reason", "tool_errors", "final_answer", "input_tokens", "output_tokens")
                    if k in old}
            runs.append({**keep, **scored, **judged,
                         "tool_calls": [{k: c[k] for k in ("name", "arguments", "is_error", "structured")} for c in calls]})
        per_scenario.append({**{k: entry[k] for k in ("id", "group", "prompt", "today")}, "expected": key, "runs": runs})
    meta = {**saved["meta"], "rescored": date.today().isoformat()}
    return {"meta": meta, "summary": runner.summarize(per_scenario), "scenarios": per_scenario}


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: python -m evals.rescore <results.json>", file=sys.stderr)
        return 2
    path = Path(sys.argv[1])
    result = rescore(path)
    path.write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    path.with_suffix(".md").write_text(runner.markdown(result["meta"], result["summary"], result["scenarios"]),
                                       encoding="utf-8")
    print(f"Re-scored {path} and {path.with_suffix('.md')}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
