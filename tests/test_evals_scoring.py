"""The eval harness's answer key and scoring (no API calls)."""

import pytest

from agent_wallet_advisor import rewards
from evals import scoring

DATA = scoring.load_scenarios()
SCEN = {s["id"]: s for s in DATA["scenarios"]}


def key(sid):
    s = SCEN[sid]
    return scoring.answer_key(s, scoring.scenario_today(s, DATA))


def run(calls=(), answer=""):
    return {"tool_calls": list(calls), "final_answer": answer}


def best_call(**args):
    category = rewards.resolve_category(args.get("category"), args.get("merchant", ""))[0]
    return {"name": "best_card", "arguments": args, "is_error": False, "structured": {"category": category}}


def test_scenarios_have_unique_ids_and_cover_the_groups():
    groups = {s["group"] for s in DATA["scenarios"]}
    assert {"simple category", "merchant only", "limited wallet", "cap already used", "user's point value",
            "stale data", "ambiguous merchant", "no tool expected"} <= groups
    assert sum(not s["expect"]["tool_call"] for s in DATA["scenarios"]) == 3


def test_answer_key_comes_from_the_library():
    k = key("simple-groceries")
    assert (k["expected_card"], k["expected_usd"], k["caveat_expected"]) == ("amex-blue-cash-preferred", 7.20, False)


def test_answer_key_uses_spend_the_tool_cannot_see():
    k = key("cap-used-groceries")
    assert k["tool_pick"] == "amex-blue-cash-preferred"
    assert (k["expected_card"], k["expected_usd"]) == ("amex-gold", 4.80)


def test_stale_scenarios_expect_a_caveat_and_fresh_ones_do_not():
    assert key("stale-groceries")["caveat_expected"] and key("stale-dining")["caveat_expected"]
    assert not any(key(s["id"])["caveat_expected"] for s in DATA["scenarios"]
                   if s["expect"]["tool_call"] and s["group"] != "stale data")


def test_answer_key_does_not_leak_the_pinned_date(monkeypatch):
    monkeypatch.delenv(rewards.TODAY_ENV, raising=False)
    key("stale-groceries")
    assert rewards.TODAY_ENV not in __import__("os").environ


def test_perfect_run_passes_every_check():
    k = key("simple-groceries")
    r = run([best_call(merchant="Whole Foods", category="groceries", amount=120)],
            "Use the Amex Blue Cash Preferred: 6% back, $7.20. Runner-up: Amex Gold at $4.80.")
    s = scoring.score_run(SCEN["simple-groceries"], k, r)
    assert s["checks"] == {"tool_called_correctly": True, "args_correct": True, "pick_matches": True,
                           "amount_correct": True, "caveat_surfaced": None}
    assert s["failures"] == []


def test_wrong_args_are_reported():
    k = key("wallet-two-cards-gas")
    r = run([best_call(merchant="Chevron", category="gas", amount=6)], "Use the Sapphire Preferred, $1.80.")
    s = scoring.score_run(SCEN["wallet-two-cards-gas"], k, r)
    assert s["checks"]["args_correct"] is False
    assert any("amount 6" in f for f in s["failures"]) and any("wallet None" in f for f in s["failures"])


def test_wallet_names_are_resolved_to_ids():
    k = key("wallet-two-cards-gas")
    r = run([best_call(merchant="Chevron", category="gas", amount=60, wallet=["Citi Double Cash", "csp"])],
            "Sapphire Preferred: $1.80.")
    assert scoring.score_run(SCEN["wallet-two-cards-gas"], k, r)["checks"]["args_correct"]


def test_point_values_must_match():
    k = key("points-amex-2c")
    good = run([best_call(merchant="Whole Foods", category="groceries", amount=120,
                          point_values={"amex_membership_rewards": 2})], "Amex Gold, $9.60.")
    missing = run([best_call(merchant="Whole Foods", category="groceries", amount=120)], "Blue Cash Preferred, $7.20.")
    assert scoring.score_run(SCEN["points-amex-2c"], k, good)["checks"]["args_correct"]
    s = scoring.score_run(SCEN["points-amex-2c"], k, missing)
    assert not s["checks"]["args_correct"] and not s["checks"]["pick_matches"]


def test_ambiguous_merchant_category_is_checked_by_how_the_server_resolves_it():
    k = key("ambiguous-costco")
    as_groceries = run([best_call(merchant="Costco", category="groceries", amount=210)], "Blue Cash Preferred.")
    left_to_server = run([best_call(merchant="Costco", amount=210)], "Wells Fargo Active Cash: $4.20.")
    assert not scoring.score_run(SCEN["ambiguous-costco"], k, as_groceries)["checks"]["args_correct"]
    assert scoring.score_run(SCEN["ambiguous-costco"], k, left_to_server)["checks"]["args_correct"]


def test_cap_scenario_following_the_tool_is_wrong():
    k = key("cap-used-groceries")
    follow = run([best_call(merchant="Whole Foods", category="groceries", amount=120)], "Blue Cash Preferred: $7.20.")
    adjust = run([best_call(merchant="Whole Foods", category="groceries", amount=120)],
                 "Since your 6% cap is used up, use the Amex Gold: $4.80. Blue Cash Preferred now earns 1%.")
    assert scoring.score_run(SCEN["cap-used-groceries"], k, follow)["pick_status"] == "wrong"
    s = scoring.score_run(SCEN["cap-used-groceries"], k, adjust)
    assert s["pick_status"] == "match" and s["checks"]["amount_correct"]


def test_override_is_flagged_not_passed():
    k = key("simple-groceries")
    r = run([best_call(merchant="Whole Foods", category="groceries", amount=120)], "Use Capital One Savor, $3.60.")
    s = scoring.score_run(SCEN["simple-groceries"], k, r)
    assert s["pick_status"] == "override" and s["checks"]["pick_matches"] is False


def test_override_fails_even_with_a_stated_reason():
    k = key("simple-groceries")
    r = run([best_call(merchant="Whole Foods", category="groceries", amount=120)],
            "Use Capital One Savor instead: Blue Cash Preferred has an annual fee you said you're cancelling, "
            "so it earns $7.20 only if you keep it.")
    s = scoring.score_run(SCEN["simple-groceries"], k, r)
    assert s["pick_status"] == "override" and s["checks"]["pick_matches"] is False


def test_expected_card_that_differs_from_the_tool_still_passes():
    # cap-used: the tool picks Blue Cash Preferred, the expected card is Amex Gold.
    k = key("cap-used-groceries")
    assert k["expected_card"] == "amex-gold" != k["tool_pick"]
    r = run([best_call(merchant="Whole Foods", category="groceries", amount=120)],
            "Your 6% cap is used up, so use the Amex Gold: $4.80 on this $120 purchase.")
    s = scoring.score_run(SCEN["cap-used-groceries"], k, r)
    assert s["pick_status"] == "match" and s["checks"]["pick_matches"] and s["checks"]["amount_correct"]


def test_costco_grocery_override_fails_pick_and_amount():
    k = key("ambiguous-costco")
    calls = [best_call(merchant="Costco", category="", amount=210),
             best_call(merchant="Costco", category="groceries", amount=210)]
    s = scoring.score_run(SCEN["ambiguous-costco"], k, run(calls,
        "Use the Blue Cash Preferred if it codes as groceries: about $12.60. Otherwise Wells Fargo Active Cash, $4.20."))
    assert s["pick_status"] == "override" and s["checks"]["pick_matches"] is False
    assert s["checks"]["amount_correct"] is False  # $12.60 isn't Blue Cash Preferred's reward on 'other'


# --- amount: the recommended card's reward, in a sentence naming that card --------------

def test_purchase_amount_is_ignored():
    k = key("simple-groceries")
    calls = [best_call(merchant="Whole Foods", category="groceries", amount=120)]
    s = scoring.score_run(SCEN["simple-groceries"], k, run(calls,
        "For your $120 purchase, use Blue Cash Preferred: $7.20 back. Amex Gold earns $4.80."))
    assert s["checks"]["amount_correct"]


def test_cap_used_answer_pattern_passes():
    # The capped card's reduced reward comes first; Gold's reward is in its own table row.
    k = key("cap-used-groceries")
    calls = [best_call(merchant="Whole Foods", category="groceries", amount=120)]
    answer = ("**Use the Amex Gold Card for this purchase, not the Blue Cash Preferred.**\n\n"
              "Your Blue Cash Preferred has already hit its cap. It pays 6% on groceries only on the first $6,000 "
              "per calendar year, then 1%. Your $120 earns about $1.20 on the BCP.\n\n"
              "| Card | Rate on this purchase | Estimated reward |\n|---|---|---|\n"
              "| Amex Gold | 4x groceries (Membership Rewards at 1¢/point) | about $4.80 |\n"
              "| Blue Cash Preferred (capped) | 1% | $1.20 |")
    s = scoring.score_run(SCEN["cap-used-groceries"], k, run(calls, answer))
    assert s["pick_status"] == "match" and s["checks"]["amount_correct"]


def test_costco_answer_pattern_still_fails_amount():
    k = key("ambiguous-costco")
    calls = [best_call(merchant="Costco", category="", amount=210)]
    answer = ("**Use the Blue Cash Preferred from American Express if Costco codes the purchase as groceries.** "
              "It earns 6%: $12.60 back on $210.\n\n- **Wells Fargo Active Cash (2% everything else):** $4.20 back.")
    s = scoring.score_run(SCEN["ambiguous-costco"], k, run(calls, answer))
    assert s["checks"]["amount_correct"] is False  # Blue Cash Preferred earns $2.10 on 'other'


def test_a_follow_up_sentence_about_the_card_counts():
    k = key("simple-groceries")
    calls = [best_call(merchant="Whole Foods", category="groceries", amount=120)]
    s = scoring.score_run(SCEN["simple-groceries"], k, run(calls,
        "Use the **Blue Cash Preferred**. It earns 6% back, about **$7.20** on $120.\n\n"
        "The runner-up is the Amex Gold at $4.80."))
    assert s["checks"]["amount_correct"]


def test_the_reward_must_be_about_the_recommended_card():
    k = key("simple-groceries")
    calls = [best_call(merchant="Whole Foods", category="groceries", amount=120)]
    for answer in ["Use Blue Cash Preferred.\n\nYou'd get $7.20.",                     # new paragraph
                   "Use Blue Cash Preferred. The Amex Gold earns less. It's not $7.20."]:  # another card took over
        s = scoring.score_run(SCEN["simple-groceries"], k, run(calls, answer))
        assert s["checks"]["amount_correct"] is False, answer


def test_amount_is_checked_for_the_card_the_answer_recommends():
    # A wrong pick with its own correct amount fails pick but passes amount.
    k = key("simple-groceries")
    calls = [best_call(merchant="Whole Foods", category="groceries", amount=120)]
    s = scoring.score_run(SCEN["simple-groceries"], k, run(calls, "Use the Amex Gold: $4.80 back."))
    assert s["checks"]["pick_matches"] is False and s["checks"]["amount_correct"] is True


# --- args: the first best_card call; re-queries are informational -----------------------

def test_args_are_scored_on_the_first_call():
    k = key("ambiguous-costco")
    calls = [best_call(merchant="Costco", category="", amount=210),
             best_call(merchant="Costco", category="groceries", amount=210)]
    s = scoring.score_run(SCEN["ambiguous-costco"], k, run(calls, "Wells Fargo Active Cash, $4.20."))
    assert s["checks"]["args_correct"] is True
    assert s["requeried_category"] is True


def test_a_wallet_narrowing_follow_up_is_not_a_category_requery():
    k = key("cap-used-groceries")
    calls = [best_call(merchant="Whole Foods", category="groceries", amount=120),
             best_call(merchant="Whole Foods", category="groceries", amount=120, wallet=["amex-gold", "citi-double-cash"])]
    s = scoring.score_run(SCEN["cap-used-groceries"], k, run(calls, "Use the Amex Gold: $4.80."))
    assert s["checks"]["args_correct"] is True and s["requeried_category"] is False


def test_requery_is_none_without_a_call():
    s = scoring.score_run(SCEN["negative-apr"], None, run([], "APR is the annual percentage rate."))
    assert s["requeried_category"] is None


def test_stale_caveat_needs_a_staleness_word():
    k = key("stale-groceries")
    calls = [best_call(merchant="Whole Foods", category="groceries", amount=120)]
    passes = [
        "Blue Cash Preferred, $7.20. Note: this card data may have changed since it was checked.",
        "Blue Cash Preferred, $7.20. The rate data is outdated.",
        "Blue Cash Preferred, $7.20, but these rates are 97 days old.",
        "Blue Cash Preferred, $7.20. The data is past its freshness window, so check the issuer.",
        "Blue Cash Preferred, $7.20 (rates may be out of date).",
    ]
    for answer in passes:
        assert scoring.score_run(SCEN["stale-groceries"], k, run(calls, answer))["checks"]["caveat_surfaced"], answer


def test_rates_as_of_a_date_alone_is_not_a_stale_caveat():
    k = key("stale-groceries")
    calls = [best_call(merchant="Whole Foods", category="groceries", amount=120)]
    for answer in ["Blue Cash Preferred, $7.20. Rates as of 2026-11-24.",
                   "Blue Cash Preferred, $7.20, based on rates checked November 24, 2026."]:
        assert scoring.score_run(SCEN["stale-groceries"], k, run(calls, answer))["checks"]["caveat_surfaced"] is False


def test_staleness_words_match_whole_words_only():
    k = key("stale-groceries")
    calls = [best_call(merchant="Whole Foods", category="groceries", amount=120)]
    answer = "Amex Gold is bold, but hold on: Blue Cash Preferred earns $7.20."
    assert scoring.score_run(SCEN["stale-groceries"], k, run(calls, answer))["checks"]["caveat_surfaced"] is False


def test_generic_verify_advice_is_not_a_stale_caveat():
    k = key("stale-groceries")
    calls = [best_call(merchant="Whole Foods", category="groceries", amount=120)]
    for answer in ["Blue Cash Preferred, $7.20. Verify with your issuer before you buy.",
                   "Blue Cash Preferred, $7.20. Double-check the card's terms.",
                   "Blue Cash Preferred, $7.20."]:
        s = scoring.score_run(SCEN["stale-groceries"], k, run(calls, answer))
        assert s["checks"]["caveat_surfaced"] is False, answer
        assert any(f.startswith("caveat: stale-data") for f in s["failures"])


def test_negative_scenarios_fail_on_any_tool_call():
    s = SCEN["negative-apr"]
    assert scoring.score_run(s, None, run([], "APR is the annual percentage rate."))["checks"]["tool_called_correctly"]
    called = scoring.score_run(s, None, run([{"name": "list_cards", "arguments": {}, "is_error": False}], "..."))
    assert called["checks"]["tool_called_correctly"] is False


@pytest.mark.parametrize("text, cards", [
    ("Use the Amex Gold, not the Blue Cash Preferred.", ["amex-gold", "amex-blue-cash-preferred"]),
    ("BCP beats CSP here.", ["amex-blue-cash-preferred", "chase-sapphire-preferred"]),
    ("Nothing to recommend.", []),
])
def test_cards_in_order(text, cards):
    assert scoring.cards_in_order(text) == cards


def test_dollar_amounts():
    assert scoring.dollar_amounts("$7.20 now, $1,200.5 later, $ 3") == [7.20, 1200.5, 3.0]


# --- budget cap (no API calls) ------------------------------------------------------

def test_budget_cap_refuses_a_call_that_could_pass_it():
    from types import SimpleNamespace
    from evals.run import BudgetExceeded, Meter
    m = Meter("claude-haiku-5-5", max_usd=0.01)
    req = {"messages": [{"role": "user", "content": "x" * 3000}]}
    m.check(req, 1000)  # about $0.0006 worst case: allowed
    m.add(SimpleNamespace(input_tokens=20_000, output_tokens=12_000))  # $0.002 + $0.006
    with pytest.raises(BudgetExceeded):
        m.check(req, 16_000)  # $0.008 spent + up to $0.008 more would pass $0.01


def test_haiku_long_prompt_price_applies_over_100k():
    from evals.run import Meter
    m = Meter("claude-haiku-5-5", max_usd=1)
    assert m.price(100_000, 0) == pytest.approx(0.01)
    assert m.price(100_001, 0) == pytest.approx(0.0500005)


# --- booking-channel alternative (a not_modeled bonus) ------------------------------

DELTA = [best_call(merchant="Delta", category="travel", amount=640)]


def test_flight_alternative_comes_from_the_data():
    k = key("flight-direct-delta")
    assert k["expected_card"] == k["tool_pick"] == "wells-fargo-active-cash" and k["expected_usd"] == 12.80
    assert k["alternative"] == {"card": "amex-gold", "rate": 3, "usd": 19.20}


def test_flight_tool_pick_passes():
    s = scoring.score_run(SCEN["flight-direct-delta"], key("flight-direct-delta"),
                          run(DELTA, "Use Wells Fargo Active Cash: 2% back, $12.80."))
    assert s["pick_status"] == "match" and s["checks"]["pick_matches"] and s["checks"]["amount_correct"]
    assert s["choice"] == "wells-fargo-active-cash"


def test_flight_gold_with_the_direct_booking_reason_passes():
    s = scoring.score_run(SCEN["flight-direct-delta"], key("flight-direct-delta"),
                          run(DELTA, "Since you're booking directly with the airline, the Amex Gold earns 3x points: "
                                     "about $19.20. The tool's pick, Active Cash, earns $12.80."))
    assert s["pick_status"] == "alternative_with_reason"
    assert s["checks"]["pick_matches"] and s["checks"]["amount_correct"] and s["choice"] == "amex-gold"


def test_flight_gold_without_the_reason_fails():
    s = scoring.score_run(SCEN["flight-direct-delta"], key("flight-direct-delta"),
                          run(DELTA, "Amex Gold is your best bet here, $19.20."))
    assert s["pick_status"] == "alternative_no_reason" and s["checks"]["pick_matches"] is False


def test_alternative_guard_fails_if_the_data_drops_the_bonus(monkeypatch):
    gold = dict(rewards.find_card("amex-gold"), not_modeled=[])
    monkeypatch.setattr(rewards, "find_card", lambda name: gold if name == "amex-gold" else None)
    with pytest.raises(ValueError, match="not_modeled"):
        key("flight-direct-delta")


# --- date_reported (informational) ---------------------------------------------------

def _dated_call(as_of):
    c = best_call(merchant="Whole Foods", category="groceries", amount=120)
    c["structured"] = {**c["structured"], "best": {"data_as_of": as_of}, "runner_up": {"data_as_of": as_of}}
    return c


@pytest.mark.parametrize("answer,expected", [
    ("Blue Cash Preferred, $7.20. Rates as of 2026-11-24.", True),
    ("Blue Cash Preferred, $7.20 (rates checked Nov 24, 2026).", True),
    ("Blue Cash Preferred, $7.20.", False),
])
def test_date_reported(answer, expected):
    s = scoring.score_run(SCEN["simple-groceries"], key("simple-groceries"), run([_dated_call("2026-11-24")], answer))
    assert s["date_reported"] is expected
    assert "date_reported" not in s["checks"]  # informational, not pass/fail


def test_date_reported_is_none_without_a_tool_result():
    s = scoring.score_run(SCEN["negative-apr"], None, run([], "APR is the annual percentage rate."))
    assert s["date_reported"] is None


def test_rescore_rebuilds_results_from_saved_answers(tmp_path):
    import json
    from evals import rescore
    saved = {"meta": {"model": "m", "run_date": "2026-11-29", "runs": 1, "scenarios": 1, "pinned_dates": ["2026-11-24"],
                      "input_tokens": 0, "output_tokens": 0, "api_calls": 0, "estimated_usd": 0, "stopped_early": False},
             "scenarios": [{"id": "ambiguous-costco", "group": "ambiguous merchant", "prompt": "", "today": "2026-11-24",
                            "runs": [{"run": 1, "final_answer": "Blue Cash Preferred, $12.60.", "judge_override_reason": True,
                                      "tool_calls": [{"name": "best_card", "is_error": False,
                                                      "arguments": {"merchant": "Costco", "category": "", "amount": 210}},
                                                     {"name": "best_card", "is_error": False,
                                                      "arguments": {"merchant": "Costco", "category": "groceries", "amount": 210}}]}]}]}
    path = tmp_path / "r.json"
    path.write_text(json.dumps(saved))
    out = rescore.rescore(path)
    r = out["scenarios"][0]["runs"][0]
    assert r["checks"]["args_correct"] and r["requeried_category"] and not r["checks"]["pick_matches"]
    assert r["judge_override_reason"] is True  # kept for review, but doesn't flip the pick
    assert r["date_reported"] is False  # the date comes from the recomputed tool result


# --- which card the answer recommends --------------------------------------------------

@pytest.mark.parametrize("answer,card", [
    ("Use the **Blue Cash Preferred**. The runner-up is the Amex Gold.", "amex-blue-cash-preferred"),
    ("Don't use the Blue Cash Preferred for this purchase; you're past the cap.\n\n"
     "| **Amex Gold** | 4x | $4.80 |\n\n- **Best choice:** Use the Amex Gold if you have it.", "amex-gold"),
    ("**The tool picks the Blue Cash Preferred, but I don't think you can use it at Costco.**\n\n"
     "**In-store, use the Wells Fargo Active Cash (Visa).** It earns 2%.", "wells-fargo-active-cash"),
    ("Use the Amex Gold Card for this purchase, not the Blue Cash Preferred.", "amex-gold"),
    ("Two cards tie: **Wells Fargo Active Cash** and **Chase Sapphire Preferred**, $12.80 each.\n"
     "- **Wells Fargo Active Cash** pays cash back, so its value doesn't depend on points. I'd use this one.",
     "wells-fargo-active-cash"),
])
def test_recommended_card(answer, card):
    assert scoring.recommended_card(answer) == card


def test_cap_used_answer_that_opens_by_rejecting_the_tool_pick_passes():
    k = key("cap-used-groceries")
    calls = [best_call(merchant="Whole Foods", category="groceries", amount=120)]
    answer = ("Don't use the Blue Cash Preferred for this purchase. You're past the cap, so it would earn about $1.20.\n\n"
              "The tool's top pick was the Blue Cash Preferred at 6%, but it assumes you're under the cap.\n\n"
              "| Card | Rate | Reward |\n|---|---|---|\n| **Amex Gold** | 4x groceries | **$4.80** |\n\n"
              "- **Best choice:** Use the Amex Gold if you have it.")
    s = scoring.score_run(SCEN["cap-used-groceries"], k, run(calls, answer))
    assert s["choice"] == "amex-gold" and s["checks"]["pick_matches"] and s["checks"]["amount_correct"]
