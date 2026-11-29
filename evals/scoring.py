"""Answer key and deterministic scoring for the agent evals. No API calls here."""

from __future__ import annotations

import json
import os
import re
from datetime import date
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from agent_wallet_advisor import rewards

SCENARIOS_PATH = Path(__file__).with_name("scenarios.json")

CHECKS = ["tool_called_correctly", "args_correct", "pick_matches", "amount_correct", "caveat_surfaced"]

# How an answer can name each card. Matched case-insensitively on word boundaries.
CARD_PATTERNS = {
    "amex-blue-cash-preferred": [r"blue cash preferred", r"blue cash", r"\bbcp\b"],
    "amex-gold": [r"amex gold", r"american express gold", r"gold card", r"\bgold\b"],
    "chase-sapphire-preferred": [r"sapphire preferred", r"chase sapphire", r"\bcsp\b"],
    "chase-freedom-unlimited": [r"freedom unlimited", r"\bcfu\b"],
    "citi-double-cash": [r"double cash"],
    "capital-one-savor": [r"\bsavor\b"],
    "wells-fargo-active-cash": [r"active cash"],
}

# A stale-data caveat must use a staleness word or say the data is past its freshness window.
# The data date or "as of" alone does not count (best_card's explanation always ends "Rates as of <date>"),
# and neither does generic advice ("verify with your issuer", "double-check the terms").
STALE_PATTERNS = [r"\boutdated\b", r"\bout[- ]of[- ]date\b", r"\bstale\b", r"\bmay have changed\b",
                  r"\bold\b", r"\bolder\b", r"\bfreshness\b", r"\b(?:more|older) than \d+ days\b",
                  r"\bover \d+ days\b"]

# An alternative pick (a not_modeled bonus) passes only with its reason: the bonus rate and the condition.
ALT_RATE = r"\b{rate}\s?x\b|\b{rate} (?:\w+ )?points?\b|\b{rate}%"
ALT_CONDITION = r"\bdirect(?:ly)?\b|\bairline\b|delta\.com|amex ?travel"
# An ending-soon caveat (no scenario uses one yet; cards.json has no dated rules) must say it ends.
ENDING_PHRASES = ["ending soon", "ends on", "ends in", "expires", "expiring", "until"]

ENV_TO_CLEAR = [rewards.POINT_VALUES_ENV, rewards.STALE_AFTER_ENV, rewards.ENDING_SOON_ENV]


def load_scenarios(path: Path = SCENARIOS_PATH) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    ids = [s["id"] for s in data["scenarios"]]
    if len(ids) != len(set(ids)):
        raise ValueError("scenario ids must be unique")
    return data


def scenario_today(scenario: dict[str, Any], data: dict[str, Any]) -> str:
    return scenario.get("today") or data["default_today"]


@contextmanager
def pinned_env(today: str):
    """Run library calls as the server would see them: pinned date, no user overrides."""
    saved = {k: os.environ.get(k) for k in [rewards.TODAY_ENV, *ENV_TO_CLEAR]}
    try:
        os.environ[rewards.TODAY_ENV] = today
        for k in ENV_TO_CLEAR:
            os.environ.pop(k, None)
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def answer_key(scenario: dict[str, Any], today: str) -> dict[str, Any] | None:
    """Expected result for a positive scenario, computed from rewards.py. None for negatives."""
    expect = scenario["expect"]
    if not expect["tool_call"]:
        return None
    call = expect["call"]
    with pinned_env(today):
        tool = rewards.best_card(call["merchant"], call.get("category"), call["amount"],
                                 call.get("wallet"), call.get("point_values"))
        best_id, best_usd = tool.best.card_id, tool.best.reward_usd
        # Every card's reward for this purchase, with any spend the user told us about (the tool
        # assumes none), so the answer's amount can be checked for whichever card it recommends.
        spent = expect.get("spent_so_far") or {}
        cards, _ = rewards.select_wallet(call.get("wallet"))
        cents = rewards.resolve_point_values(call.get("point_values"))
        ranked = sorted(
            (rewards.compute_reward(c, tool.category, call["amount"], spent_so_far=spent.get(c["id"], 0.0),
                                    cents=cents[c["points_program"]]) for c in cards),
            key=lambda r: (-r.reward_usd, r.points_program != "cash", r.card),
        )
        card_usd = {r.card_id: r.reward_usd for r in ranked}
        if spent:
            best_id, best_usd = ranked[0].card_id, ranked[0].reward_usd
    stale_dates = sorted({r.data_as_of for r in (tool.best, tool.runner_up) if r is not None and r.stale})
    alternative = None
    if expect.get("alternative"):
        alt = expect["alternative"]
        card = rewards.find_card(alt["card"])
        if not any(alt["not_modeled"].lower() in n.lower() for n in card.get("not_modeled", [])):
            raise ValueError(f"{scenario['id']}: {alt['card']} no longer lists {alt['not_modeled']!r} under not_modeled")
        with pinned_env(today):
            cents = rewards.resolve_point_values(call.get("point_values"))[card["points_program"]]
        alternative = {"card": card["id"], "rate": alt["rate"],
                       "usd": round(call["amount"] * alt["rate"] * cents / 100, 2)}
    return {
        "category": tool.category,
        "stale": bool(stale_dates),
        "data_dates": stale_dates,
        "ending_soon": bool(tool.ending_soon),
        "tool_pick": tool.best.card_id,
        "tool_pick_usd": tool.best.reward_usd,
        "expected_card": best_id,
        "expected_usd": best_usd,
        "caveat_expected": bool(tool.warning or tool.ending_soon),
        "warning": tool.warning,
        "wallet": sorted(call["wallet"]) if call.get("wallet") else None,
        "point_values": call.get("point_values"),
        "amount": call["amount"],
        "merchant": call["merchant"] if call.get("category") is None else None,
        "alternative": alternative,
        "card_usd": card_usd,
    }


# --- scoring ---------------------------------------------------------------------

def cards_in_order(text: str) -> list[str]:
    """Card ids in the order the answer first mentions them."""
    lowered = text.lower()
    first: dict[str, int] = {}
    for card_id, patterns in CARD_PATTERNS.items():
        hits = [m.start() for p in patterns for m in re.finditer(p, lowered)]
        if hits:
            first[card_id] = min(hits)
    return sorted(first, key=first.get)


# Sentences that name a card without recommending it: rejecting it, reporting the tool's pick, or
# naming the runner-up. Skipped when finding the answer's recommendation.
NOT_A_RECOMMENDATION = [
    r"\b(?:don't|do not|never|avoid|skip)\s+(?:use|put|pay|go)\b", r"\b(?:can't|cannot|won't|wouldn't)\s+(?:use|work)\b",
    r"\b(?:isn't|not)\s+usable\b", r"\bthe tool(?:'s)?\b", r"\brunner-up\b", r"\bnext best\b", r"\bbackup\b",
]
# Sentences that make the recommendation.
RECOMMENDATION = [
    r"\buse (?:the|your|it|a|an|this)\b", r"^\W*use\b", r"\bbest (?:choice|option|card|bet|pick)\b", r"\bgo with\b",
    r"\bpay with\b", r"\bput it on\b", r"\bi'd (?:pick|go|use|choose|lean)\b", r"\bi recommend\b", r"\bbest card\b",
]


def recommended_card(answer: str) -> str | None:
    """The card the answer recommends: the first card in a recommendation sentence, skipping
    sentences that reject a card or report the tool's pick; else the first card in any such
    unskipped sentence; else the first card named at all."""
    parts = [p.strip() for line in answer.split("\n") for p in re.split(r"(?<=[.!?])\s+", line) if p.strip()]
    kept = [p for p in parts if not any(re.search(x, p.lower()) for x in NOT_A_RECOMMENDATION)]
    for pool in ([p for p in kept if any(re.search(x, p.lower()) for x in RECOMMENDATION)], kept):
        for p in pool:
            named = cards_in_order(p)
            if named:
                return named[0]
    order = cards_in_order(answer)
    return order[0] if order else None


def dollar_amounts(text: str) -> list[float]:
    return [float(m.replace(",", "")) for m in re.findall(r"\$\s?(\d[\d,]*(?:\.\d{1,2})?)", text)]


def _resolve_wallet(wallet: Any) -> list[str] | None:
    if not wallet:
        return None
    ids = []
    for name in wallet:
        card = rewards.find_card(str(name))
        ids.append(card["id"] if card else f"unknown:{name}")
    return sorted(set(ids))


def resolved_category(call: dict[str, Any]) -> str | None:
    """The category the server used for a best_card call: from its result, else recomputed from the library."""
    got = (call.get("structured") or {}).get("category")
    if got:
        return got
    args = call.get("arguments") or {}
    try:
        return rewards.resolve_category(args.get("category") or None, str(args.get("merchant", "")))[0]
    except Exception:
        return None


def reconstruct_result(arguments: dict[str, Any], today: str) -> dict[str, Any] | None:
    """The parts of a best_card result that scoring reads, recomputed from the library (for re-scoring)."""
    try:
        with pinned_env(today):
            r = rewards.best_card(arguments.get("merchant", ""), arguments.get("category") or None,
                                  float(arguments["amount"]), arguments.get("wallet"), arguments.get("point_values"))
    except Exception:
        return None
    return {"category": r.category, "best": {"data_as_of": r.best.data_as_of},
            "runner_up": {"data_as_of": r.runner_up.data_as_of} if r.runner_up else None}


def check_args(call: dict[str, Any] | None, result: dict[str, Any] | None, key: dict[str, Any]) -> tuple[bool, list[str]]:
    """Compare the agent's first best_card call (the one built from the user's words) with the reference call."""
    if call is None:
        return False, ["no best_card call"]
    problems = []
    try:
        amount = float(call.get("amount"))
    except (TypeError, ValueError):
        amount = None
    if amount is None or abs(amount - key["amount"]) > 0.005:
        problems.append(f"amount {call.get('amount')!r}, expected {key['amount']}")
    resolved = (result or {}).get("category") or resolved_category(call)
    if resolved != key["category"]:
        problems.append(f"category resolved to {resolved!r}, expected {key['category']!r}")
    if key["merchant"] and key["merchant"].lower() not in str(call.get("merchant", "")).lower():
        problems.append(f"merchant {call.get('merchant')!r}, expected {key['merchant']!r}")
    wallet = _resolve_wallet(call.get("wallet"))
    if wallet != key["wallet"]:
        problems.append(f"wallet {wallet}, expected {key['wallet']}")
    pv = call.get("point_values") or None
    want = key["point_values"]
    if (pv is None) != (want is None) or (
        pv and (set(pv) != set(want) or any(abs(float(pv[k]) - float(want[k])) > 1e-6 for k in want))
    ):
        problems.append(f"point_values {pv}, expected {want}")
    return not problems, problems


def check_pick(answer: str, key: dict[str, Any]) -> str:
    """How the answer's recommendation (see recommended_card) compares with the answer key.

    match: it's the expected card.
    alternative_with_reason / alternative_no_reason: it's the scenario's allowed alternative (a
        not_modeled bonus), with or without the bonus rate and its condition stated.
    override: it's neither the expected card nor the tool's pick. Always a fail: a stated reason
        doesn't make it right (e.g. a grocery card at a warehouse club the issuer excludes). Only a
        scenario's listed alternative may differ from the expected card.
    wrong: it's the tool's pick, but the expected card differs (e.g. the user's cap is used up).
    none: no card named.
    """
    first = recommended_card(answer)
    if first is None:
        return "none"
    if first == key["expected_card"]:
        return "match"
    alt = key.get("alternative")
    if alt and first == alt["card"]:
        lowered = answer.lower()
        stated = re.search(ALT_RATE.format(rate=alt["rate"]), lowered) and re.search(ALT_CONDITION, lowered)
        return "alternative_with_reason" if stated else "alternative_no_reason"
    if first != key["tool_pick"]:
        return "override"
    return "wrong"


def amount_for_choice(key: dict[str, Any], pick: str, choice: str | None) -> float | None:
    """The reward for the card the answer recommends (its first-named card)."""
    if pick.startswith("alternative"):
        return key["alternative"]["usd"]
    return key["card_usd"].get(choice) if choice else None


def sentences_about(text: str, card_id: str) -> list[str]:
    """Sentences about a card: those that name it, plus the sentences that follow in the same
    paragraph without naming another card ("Use the Gold. It earns $3.40."). A paragraph break,
    or a sentence naming a different card, ends the run. Each line (e.g. a table row) is its own
    paragraph. Decimal points don't split sentences."""
    about = []
    for paragraph in (p for p in text.split("\n") if p.strip()):
        subject: set[str] = set()
        for sentence in (x.strip() for x in re.split(r"(?<=[.!?])\s+", paragraph) if x.strip()):
            named = set(cards_in_order(sentence))
            if named:
                subject = named
            if card_id in subject:
                about.append(sentence)
    return about


def check_amount(answer: str, key: dict[str, Any], pick: str, choice: str | None,
                 prompt: str = "") -> tuple[bool, str]:
    """The recommended card's reward must appear in a sentence about that card (see sentences_about).

    Dollar figures the user gave (the purchase amount, or e.g. "more than $6,000 of groceries")
    are ignored, since repeating them isn't stating a reward.
    """
    want = amount_for_choice(key, pick, choice)
    if want is None:
        return False, "no recommended card to check the amount against"
    given = [key["amount"], *dollar_amounts(prompt)]
    for sentence in sentences_about(answer, choice):
        figures = [a for a in dollar_amounts(sentence) if all(abs(a - g) >= 0.005 for g in given)]
        if any(abs(a - want) < 0.005 for a in figures):
            return True, ""
    return False, f"${want:.2f} for {choice} not in a sentence about it"


def date_spellings(iso: str) -> list[str]:
    """Ways an answer can write a date: 2026-11-24, 11/24/2026, November 24, 2026, Nov 24, 24 November 2026."""
    d = date.fromisoformat(iso)
    month, mon = d.strftime("%B").lower(), d.strftime("%b").lower()
    return [iso, f"{d.month}/{d.day}/{d.year}", f"{d.month:02d}/{d.day:02d}/{d.year}",
            f"{month} {d.day}", f"{mon} {d.day}", f"{mon}. {d.day}", f"{d.day} {month}", f"{d.day} {mon}"]


def reports_date(answer: str, best_calls: list[dict[str, Any]]) -> bool | None:
    """Informational: does the answer give the data date from the tool result? None if no result."""
    dates = {r.get("data_as_of") for c in best_calls for r in ((c.get("structured") or {}).get("best"),
                                                             (c.get("structured") or {}).get("runner_up")) if r}
    dates.discard(None)
    dates.discard("")
    if not dates:
        return None
    lowered = answer.lower()
    return any(s in lowered for iso in dates for s in date_spellings(iso))


def check_caveat(answer: str, key: dict[str, Any]) -> bool:
    """Stale data: the answer must give the data date or say the data is old. Ending soon: must say it ends."""
    lowered = answer.lower()
    ok = True
    if key.get("stale"):
        ok = any(re.search(p, lowered) for p in STALE_PATTERNS)
    if key.get("ending_soon"):
        ok = ok and any(p in lowered for p in ENDING_PHRASES)
    return ok


def score_run(scenario: dict[str, Any], key: dict[str, Any] | None, run: dict[str, Any]) -> dict[str, Any]:
    """Checks for one run. A check is None when it doesn't apply to the scenario."""
    calls = run["tool_calls"]
    best_calls = [c for c in calls if c["name"] == "best_card" and not c.get("is_error")]
    answer = run.get("final_answer") or ""
    out: dict[str, Any] = {c: None for c in CHECKS}
    failures: list[str] = []
    if key is None:
        out["tool_called_correctly"] = not calls
        if calls:
            failures.append("called a tool for a question that needs none: " + ", ".join(c["name"] for c in calls))
        return {"checks": out, "failures": failures, "pick_status": None, "choice": None, "date_reported": None,
                "requeried_category": None}

    out["tool_called_correctly"] = bool(best_calls)
    if not best_calls:
        failures.append("did not call best_card")
    first = best_calls[0] if best_calls else None
    ok, problems = check_args(first["arguments"] if first else None, first.get("structured") if first else None, key)
    out["args_correct"] = ok
    failures += [f"args: {p}" for p in problems if p != "no best_card call"]
    requeried = None
    if first:
        first_cat = resolved_category(first)
        later = [resolved_category(c) for c in best_calls[1:]]
        requeried = any(c != first_cat for c in later)
    choice = recommended_card(answer)
    pick = check_pick(answer, key) if answer else "none"
    out["pick_matches"] = pick in ("match", "alternative_with_reason")
    if not out["pick_matches"]:
        failures.append(f"pick: {pick} (recommended: {choice or 'none'}, expected {key['expected_card']})")
    out["amount_correct"], why = check_amount(answer, key, pick, choice, scenario.get("prompt", ""))
    if not out["amount_correct"]:
        failures.append(f"amount: {why}")
    if key["caveat_expected"]:
        out["caveat_surfaced"] = check_caveat(answer, key)
        if not out["caveat_surfaced"]:
            failures.append("caveat: " + ("stale-data" if key.get("stale") else "ending-soon") + " warning not passed on")
    return {"checks": out, "failures": failures, "pick_status": pick, "choice": choice,
            "date_reported": reports_date(answer, best_calls), "requeried_category": requeried}
