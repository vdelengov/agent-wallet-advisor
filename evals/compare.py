"""Side-by-side table of two or more saved eval runs. No API calls.

    uv run python -m evals.compare evals/results/2026-11-29-claude-haiku-5-5.json evals/results/2026-11-29-claude-sonnet-5-5.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from evals import scoring
from evals.run import pct


def table(results: list[dict[str, Any]]) -> str:
    names = [r["meta"]["model"] for r in results]
    head = "| | " + " | ".join(f"`{n}`" for n in names) + " |"
    rule = "|---|" + "---|" * len(names)
    lines = ["## Pass rate per check", "", head, rule]
    for c in scoring.CHECKS:
        lines.append(f"| `{c}` | " + " | ".join(pct(r["summary"]["checks"][c]["passed"], r["summary"]["checks"][c]["total"])
                                             for r in results) + " |")
    all_ok = []
    for r in results:
        runs = [run for s in r["scenarios"] for run in s["runs"]]
        all_ok.append(pct(sum(all(v for v in run["checks"].values() if v is not None) for run in runs), len(runs)))
    lines.append("| **All checks passed** | " + " | ".join(f"**{x}**" for x in all_ok) + " |")
    lines += ["", "Informational (not pass/fail), over runs with a `best_card` result:", "", head, rule]
    labels = {"date_reported": "Answer gives the data date", "requeried_category": "Re-queried with a different category"}
    for k, label in labels.items():
        lines.append(f"| {label} | " + " | ".join(pct(r["summary"]["info"][k]["passed"], r["summary"]["info"][k]["total"])
                                                for r in results) + " |")
    lines += ["", "## Per scenario (runs where every applicable check passed)", "",
              "| Scenario | Group | " + " | ".join(f"`{n}`" for n in names) + " |", "|---|---|" + "---|" * len(names)]
    by_model = [{s["id"]: s for s in r["scenarios"]} for r in results]
    for s in results[0]["scenarios"]:
        cells = []
        for m in by_model:
            runs = m.get(s["id"], {}).get("runs", [])
            ok = sum(all(v for v in run["checks"].values() if v is not None) for run in runs)
            cells.append(f"{ok}/{len(runs)}" if runs else "–")
        lines.append(f"| `{s['id']}` | {s['group']} | " + " | ".join(cells) + " |")
    lines += ["", "## Cost", "", head, rule]
    lines.append("| Tokens in / out | " + " | ".join(f"{r['meta']['input_tokens']:,} / {r['meta']['output_tokens']:,}"
                                                  for r in results) + " |")
    lines.append("| API calls | " + " | ".join(str(r["meta"]["api_calls"]) for r in results) + " |")
    lines.append("| Estimated cost | " + " | ".join(f"${r['meta']['estimated_usd']:.4f}" for r in results) + " |")
    return "\n".join(lines) + "\n"


def main() -> int:
    paths = [Path(p) for p in sys.argv[1:]]
    if len(paths) < 2:
        print("usage: python -m evals.compare <results.json> <results.json> [...]", file=sys.stderr)
        return 2
    results = [json.loads(p.read_text(encoding="utf-8")) for p in paths]
    meta = results[0]["meta"]
    title = (f"# Eval comparison: {' vs '.join(r['meta']['model'] for r in results)}\n\n"
             f"{meta['scenarios']} scenarios x {meta['runs']} runs each, same scenarios and scoring.\n\n")
    out = paths[0].parent / f"{meta['run_date']}-comparison.md"
    out.write_text(title + table(results), encoding="utf-8")
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
