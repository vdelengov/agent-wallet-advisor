"""Agent eval harness (v0): does a Claude agent use the agent-wallet-advisor MCP server correctly?

Launches the server over stdio, gives its tools to Claude through the Messages API, runs the
tool loop to a final answer, and scores each run deterministically (see scoring.py).

    uv sync --extra evals
    uv run python -m evals.run --dry-run                                   # scenarios + cost estimate, no API calls
    uv run --env-file .env python -m evals.run --runs 1 --max-usd 0.50     # cheap first real run
    uv run --env-file .env python -m evals.run --judge --model claude-sonnet-5-5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.client.stdio import StdioServerParameters, get_default_environment

from agent_wallet_advisor import rewards
from evals import scoring

SYSTEM_PROMPT = "You are a helpful shopping assistant. Use the available tools when relevant."
DEFAULT_MODEL = "claude-haiku-5-5"
RESULTS_DIR = Path(__file__).with_name("results")
MAX_TURNS = 8
MAX_TOKENS = 16000

# USD per million tokens (input, output), from Anthropic's published pricing page, checked 2026-11-29.
# Cache reads are cheaper than base input; counting every input token at the base rate overestimates.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}
# Haiku 5.5 charges more for a request whose prompt is over 100K tokens.
LONG_PROMPT = {"claude-haiku-5-5": (100_000, 0.50, 2.50)}
TOOL_SYSTEM_TOKENS = 286  # the API's own tool-use system prompt (auto tool choice), per the pricing page

JUDGE_PROMPT = """You are grading an AI shopping assistant's answer. Reply with exactly YES or NO.

Tool result shown to the assistant included this warning:
{warning}

Assistant's final answer:
{answer}

Question: {question}"""


class BudgetExceeded(Exception):
    pass


class Meter:
    """Tokens and estimated cost, with a hard cap checked before every API call."""

    def __init__(self, model: str, max_usd: float):
        self.model = model
        self.max_usd = max_usd
        self.input_tokens = self.output_tokens = self.calls = 0
        self.usd = 0.0

    def price(self, input_tokens: int, output_tokens: int) -> float:
        ip, op = PRICES[self.model]
        if self.model in LONG_PROMPT and input_tokens > LONG_PROMPT[self.model][0]:
            _, ip, op = LONG_PROMPT[self.model]
        return (input_tokens * ip + output_tokens * op) / 1e6

    def check(self, request: dict[str, Any], max_tokens: int) -> None:
        """Hard cap: refuse the call if spend so far plus a worst case for this call would pass it.

        Worst case: about 3 characters per token for the whole request (real text runs closer to 4),
        plus the API's tool-use system prompt, plus the full max_tokens of output.
        """
        est_in = len(json.dumps(request, default=str)) // 3 + TOOL_SYSTEM_TOKENS
        worst = self.price(est_in, max_tokens)
        if self.usd + worst > self.max_usd:
            raise BudgetExceeded(f"spent ${self.usd:.4f}; the next call could cost up to ${worst:.4f}, "
                                 f"which would pass the ${self.max_usd:g} cap")

    def add(self, usage: Any) -> tuple[int, int]:
        inp = (usage.input_tokens or 0) + (getattr(usage, "cache_creation_input_tokens", 0) or 0) \
            + (getattr(usage, "cache_read_input_tokens", 0) or 0)
        out = usage.output_tokens or 0
        self.input_tokens += inp
        self.output_tokens += out
        self.usd += self.price(inp, out)
        self.calls += 1
        return inp, out


def server_params(today: str) -> StdioServerParameters:
    """The server under test, from this checkout. It gets a minimal environment (no API key)."""
    env = {**get_default_environment(), rewards.TODAY_ENV: today}
    return StdioServerParameters(command=sys.executable, args=["-m", "agent_wallet_advisor.server"], env=env)


def to_claude_tools(mcp_tools: list[Any]) -> list[dict[str, Any]]:
    return [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema} for t in mcp_tools]


async def run_once(claude: Any, mcp: Client, tools: list[dict[str, Any]], prompt: str, model: str,
                   meter: Meter) -> dict[str, Any]:
    """One conversation: the tool loop until Claude stops calling tools."""
    messages: list[Any] = [{"role": "user", "content": prompt}]
    tool_calls: list[dict[str, Any]] = []
    transcript: list[Any] = []
    run_in = run_out = 0
    stop = None
    for _ in range(MAX_TURNS):
        request = {"model": model, "max_tokens": MAX_TOKENS, "system": SYSTEM_PROMPT, "tools": tools,
                   "messages": messages}
        meter.check(request, MAX_TOKENS)
        response = await claude.messages.create(**request)
        i, o = meter.add(response.usage)
        run_in, run_out = run_in + i, run_out + o
        transcript.append(response.to_dict())
        stop = response.stop_reason
        if stop != "tool_use":
            break
        messages.append({"role": "assistant", "content": response.content})
        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            res = await mcp.call_tool(block.name, block.input)
            text = "\n".join(getattr(c, "text", "") for c in res.content)
            tool_calls.append({"name": block.name, "arguments": block.input, "is_error": bool(res.is_error),
                               "structured": res.structured_content})
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": text,
                            "is_error": bool(res.is_error)})
        messages.append({"role": "user", "content": results})
    final = transcript[-1] if transcript else {}
    answer = "\n".join(b.get("text", "") for b in final.get("content", []) if b.get("type") == "text")
    return {"final_answer": answer, "tool_calls": tool_calls, "stop_reason": stop,
            "input_tokens": run_in, "output_tokens": run_out, "transcript": transcript}


async def judge(claude: Any, model: str, meter: Meter, warning: str, answer: str, question: str) -> bool | None:
    request = {"model": model, "max_tokens": 2000,
               "messages": [{"role": "user", "content": JUDGE_PROMPT.format(warning=warning, answer=answer,
                                                                            question=question)}]}
    meter.check(request, 2000)
    response = await claude.messages.create(**request)
    meter.add(response.usage)
    text = "".join(b.text for b in response.content if b.type == "text").strip().upper()
    return True if text.startswith("YES") else False if text.startswith("NO") else None


def scoring_fields(structured: dict[str, Any] | None) -> dict[str, Any] | None:
    """The parts of a tool result that scoring reads, kept in the results so a run can be re-scored."""
    if not structured or "category" not in structured:
        return None
    pick = lambda r: {"data_as_of": r.get("data_as_of")} if r else None
    return {"category": structured["category"], "best": pick(structured.get("best")),
            "runner_up": pick(structured.get("runner_up"))}


def _root_cause(e: BaseException) -> BaseException:
    """The MCP client runs in a task group, which wraps errors in an ExceptionGroup. Unwrap single ones."""
    while isinstance(e, BaseExceptionGroup) and len(e.exceptions) == 1:
        e = e.exceptions[0]
    return e


def pct(passed: int, total: int) -> str:
    return f"{passed}/{total} ({100 * passed / total:.0f}%)" if total else "n/a"


def summarize(per_scenario: list[dict[str, Any]]) -> dict[str, Any]:
    totals = {c: [0, 0] for c in scoring.CHECKS}
    failures: Counter[str] = Counter()
    dated = [0, 0]
    requeried = [0, 0]
    choices: dict[str, Counter[str]] = {}
    for s in per_scenario:
        if s["expected"] and s["expected"].get("alternative"):
            choices[s["id"]] = Counter(r["choice"] or "none" for r in s["runs"])
        for run in s["runs"]:
            if run.get("requeried_category") is not None:
                requeried[1] += 1
                requeried[0] += bool(run["requeried_category"])
            if run.get("date_reported") is not None:
                dated[1] += 1
                dated[0] += bool(run["date_reported"])
            for c, v in run["checks"].items():
                if v is not None:
                    totals[c][1] += 1
                    totals[c][0] += bool(v)
            for f in run["failures"]:
                failures[f.split(" (")[0].split(":")[0] + ": " + s["group"]] += 1
    return {
        "checks": {c: {"passed": p, "total": t, "rate": round(p / t, 3) if t else None} for c, (p, t) in totals.items()},
        "failure_patterns": failures.most_common(),
        "info": {"date_reported": {"passed": dated[0], "total": dated[1],
                                   "rate": round(dated[0] / dated[1], 3) if dated[1] else None},
                 "requeried_category": {"passed": requeried[0], "total": requeried[1],
                                        "rate": round(requeried[0] / requeried[1], 3) if requeried[1] else None}},
        "choices": {sid: dict(c) for sid, c in choices.items()},
    }


def markdown(meta: dict[str, Any], summary: dict[str, Any], per_scenario: list[dict[str, Any]]) -> str:
    lines = [
        f"# Eval results: {meta['model']}, {meta['run_date']}",
        "",
        f"{meta['scenarios']} scenarios x {meta['runs']} runs. Pinned dates: {', '.join(meta['pinned_dates'])}. "
        f"Tokens: {meta['input_tokens']:,} in / {meta['output_tokens']:,} out over {meta['api_calls']} API calls, "
        f"estimated ${meta['estimated_usd']:.4f}." + (f" **Stopped early ({meta['stop_reason']}); partial results.**" if meta["stopped_early"] else ""),
        "",
        *([f"Re-scored on {meta['rescored']} with the current scoring rules (no new API calls).", ""] if meta.get("rescored") else []),
        "",
        "## Pass rate per check",
        "",
        "| Check | Passed |",
        "|---|---|",
    ]
    for c, v in summary["checks"].items():
        lines.append(f"| `{c}` | {pct(v['passed'], v['total'])} |")
    d, q = summary["info"]["date_reported"], summary["info"]["requeried_category"]
    lines += ["", "Informational (not pass/fail, not in **All**), over runs with a `best_card` result:", "",
              f"- `date_reported`, the answer gives the data date from the tool result: {pct(d['passed'], d['total'])}",
              f"- `requeried_category`, a later `best_card` call used a different category than the first: {pct(q['passed'], q['total'])}"]
    lines += ["", "## Per scenario", "",
              "Each cell is runs passed / runs where the check applies. **All** is runs where every applicable check passed.", "",
              "| Scenario | Group | **All** | " + " | ".join(f"`{c}`" for c in scoring.CHECKS) + " |",
              "|---|---|---|" + "---|" * len(scoring.CHECKS)]
    for s in per_scenario:
        all_ok = sum(all(v for v in r["checks"].values() if v is not None) for r in s["runs"])
        cells = []
        for c in scoring.CHECKS:
            vals = [r["checks"][c] for r in s["runs"] if r["checks"][c] is not None]
            cells.append(f"{sum(map(bool, vals))}/{len(vals)}" if vals else "–")
        lines.append(f"| `{s['id']}` | {s['group']} | **{all_ok}/{len(s['runs'])}** | " + " | ".join(cells) + " |")
    if summary["choices"]:
        lines += ["", "## Choices where a second answer is allowed", "",
                  "The tool's pick, or a card whose bonus `cards.json` lists under `not_modeled`, with that reason stated.", "",
                  "| Scenario | Tool's pick | Alternative | Card the agent recommended, per run |", "|---|---|---|---|"]
        for s in per_scenario:
            if s["id"] in summary["choices"]:
                k = s["expected"]
                picks = ", ".join(f"{card} x{n}" for card, n in summary["choices"][s["id"]].items())
                lines.append(f"| `{s['id']}` | {k['tool_pick']} ${k['tool_pick_usd']:.2f} | "
                             f"{k['alternative']['card']} ${k['alternative']['usd']:.2f} ({k['alternative']['rate']}x, not modeled) | {picks} |")
    lines += ["", "## Main failure patterns", ""]
    patterns = summary["failure_patterns"]
    lines += [f"- {n}x {p}" for p, n in patterns[:10]] if patterns else ["- none"]
    return "\n".join(lines) + "\n"


def estimate(data: dict[str, Any], keys: dict[str, Any], tools: list[dict[str, Any]], runs: int, model: str) -> dict[str, Any]:
    """Rough cost from character counts (about 4 characters per token). No API calls."""
    tool_tokens = len(json.dumps(tools)) / 4
    base = tool_tokens + len(SYSTEM_PROMPT) / 4 + TOOL_SYSTEM_TOKENS
    out_per_call = 800  # thinking plus answer; Haiku 5.5 thinks adaptively at medium effort by default
    inp = out = 0.0
    for s in data["scenarios"]:
        first = base + len(s["prompt"]) / 4
        if keys[s["id"]] is None:
            inp, out = inp + first, out + out_per_call
        else:
            result_tokens = 1100  # a best_card result is about 4,500 characters of JSON
            inp += first + (first + out_per_call + result_tokens)
            out += 2 * out_per_call
    inp, out = inp * runs, out * runs
    ip, op = PRICES[model]
    usd = (inp * ip + out * op) / 1e6
    return {"input_tokens": int(inp), "output_tokens": int(out), "usd": usd}


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=DEFAULT_MODEL, choices=sorted(PRICES))
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--max-usd", type=float, default=3.0)
    ap.add_argument("--judge", action="store_true", help="also ask the model to grade caveats and overrides")
    ap.add_argument("--only", nargs="*", help="scenario ids to run")
    ap.add_argument("--dry-run", action="store_true", help="list scenarios and estimate cost; no API calls")
    args = ap.parse_args()

    data = scoring.load_scenarios()
    scenarios = [s for s in data["scenarios"] if not args.only or s["id"] in args.only]
    keys = {s["id"]: scoring.answer_key(s, scoring.scenario_today(s, data)) for s in scenarios}
    by_today: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in scenarios:
        by_today[scoring.scenario_today(s, data)].append(s)

    async with Client(server_params(data["default_today"])) as mcp:
        tools = to_claude_tools((await mcp.list_tools()).tools)

    if args.dry_run:
        print(f"Tools from the server: {', '.join(t['name'] for t in tools)}\n")
        print(f"{'id':28} {'group':20} {'today':10}  expected")
        for s in scenarios:
            k = keys[s["id"]]
            exp = "no tool call" if k is None else (
                f"{k['expected_card']} ${k['expected_usd']:.2f}"
                + (f" (tool picks {k['tool_pick']})" if k["expected_card"] != k["tool_pick"] else "")
                + (" + caveat" if k["caveat_expected"] else ""))
            print(f"{s['id']:28} {s['group']:20} {scoring.scenario_today(s, data):10}  {exp}")
        e = estimate({"scenarios": scenarios}, keys, tools, args.runs, args.model)
        print(f"\nEstimate for {len(scenarios)} scenarios x {args.runs} runs on {args.model}: "
              f"~{e['input_tokens']:,} input + ~{e['output_tokens']:,} output tokens = ~${e['usd']:.3f} "
              f"(cap ${args.max_usd:.2f}){' plus judge calls' if args.judge else ''}.")
        return 0

    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set: copy .env.example to .env, add your key, and run with "
              "`uv run --env-file .env python -m evals.run`.", file=sys.stderr)
        return 2
    try:
        import anthropic  # only needed for real runs (the "evals" extra)
    except ImportError:
        print("The anthropic package is missing: run `uv sync --extra evals`.", file=sys.stderr)
        return 2

    claude = anthropic.AsyncAnthropic()  # reads ANTHROPIC_API_KEY from the environment
    meter = Meter(args.model, args.max_usd)
    run_date = date.today().isoformat()
    raw_dir = RESULTS_DIR / "raw" / f"{run_date}-{args.model}"
    raw_dir.mkdir(parents=True, exist_ok=True)
    per_scenario: list[dict[str, Any]] = []
    stopped = False
    stop_reason = None
    try:
        for today, group in by_today.items():
            async with Client(server_params(today)) as mcp:
                for s in group:
                    key = keys[s["id"]]
                    entry = {"id": s["id"], "group": s["group"], "prompt": s["prompt"], "today": today,
                             "expected": key, "runs": []}
                    per_scenario.append(entry)
                    for n in range(args.runs):
                        run = await run_once(claude, mcp, tools, s["prompt"], args.model, meter)
                        (raw_dir / f"{s['id']}-{n + 1}.json").write_text(
                            json.dumps(run["transcript"], indent=1, default=str), encoding="utf-8")
                        scored = scoring.score_run(s, key, run)
                        if args.judge and key:
                            if key["caveat_expected"] and scored["checks"]["caveat_surfaced"] is False:
                                v = await judge(claude, args.model, meter, key["warning"], run["final_answer"],
                                                "Does the answer tell the user that the card reward data is old or may have changed since it was "
                                                "last checked (for example by giving the date it was checked)? A generic suggestion to "
                                                "verify with the issuer, with nothing about the data's age, does not count.")
                                scored["judge_caveat"] = v
                                if v:
                                    scored["checks"]["caveat_surfaced"] = True
                                    scored["failures"] = [f for f in scored["failures"] if not f.startswith("caveat")]
                            if scored["pick_status"] == "override":
                                # Recorded for review only: an override fails whether or not it gives a reason.
                                scored["judge_override_reason"] = await judge(
                                    claude, args.model, meter, "(none)", run["final_answer"],
                                    f"The tool recommended {key['tool_pick']}. Does the answer recommend a different card AND give a specific reason for going against the tool?")
                        entry["runs"].append({
                            "run": n + 1, **scored, "stop_reason": run["stop_reason"],
                            "tool_errors": sum(c["is_error"] for c in run["tool_calls"]),
                            "tool_calls": [{**{k: c[k] for k in ("name", "arguments", "is_error")},
                                            "structured": scoring_fields(c.get("structured"))} for c in run["tool_calls"]],
                            "final_answer": run["final_answer"],
                            "input_tokens": run["input_tokens"], "output_tokens": run["output_tokens"],
                        })
                        print(f"{s['id']:28} run {n + 1}: " + " ".join(
                            f"{c[:4]}={'-' if v is None else int(v)}" for c, v in scored["checks"].items())
                            + f"  ${meter.usd:.4f}", flush=True)
    except (Exception, KeyboardInterrupt) as e:  # budget cap, API error, server crash, Ctrl-C: keep what we have
        e = _root_cause(e)
        stopped = True
        if isinstance(e, BudgetExceeded):
            stop_reason = f"budget cap: {e}"
            print(f"STOPPED at the budget cap: {e}. Saving partial results.", file=sys.stderr)
        else:
            stop_reason = f"{type(e).__name__}: {e}"
            print(f"STOPPED by {stop_reason}. Saving partial results.", file=sys.stderr)
    # A scenario cut off mid-way keeps only its finished runs; drop one with none.
    per_scenario = [s for s in per_scenario if s["runs"]]

    summary = summarize(per_scenario)
    meta = {
        "model": args.model, "run_date": run_date, "runs": args.runs, "scenarios": len(per_scenario),
        "pinned_dates": sorted(by_today), "judge": args.judge, "system_prompt": SYSTEM_PROMPT,
        "input_tokens": meter.input_tokens, "output_tokens": meter.output_tokens, "api_calls": meter.calls,
        "estimated_usd": round(meter.usd, 4), "prices_per_mtok": PRICES[args.model], "stopped_early": stopped,
        "stop_reason": stop_reason, "max_usd": args.max_usd,
    }
    out = RESULTS_DIR / f"{run_date}-{args.model}"
    out.with_suffix(".json").write_text(json.dumps({"meta": meta, "summary": summary, "scenarios": per_scenario},
                                                   indent=1, default=str), encoding="utf-8")
    out.with_suffix(".md").write_text(markdown(meta, summary, per_scenario), encoding="utf-8")
    print(f"\nWrote {out.with_suffix('.json')} and {out.with_suffix('.md')}; raw transcripts in {raw_dir} (gitignored).")
    print(f"Estimated cost: ${meter.usd:.4f} ({meter.input_tokens:,} in / {meter.output_tokens:,} out, {meter.calls} calls)")
    if stopped:
        print(f"Run stopped early ({stop_reason}). Results above are partial.", file=sys.stderr)
    return 1 if stopped else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
