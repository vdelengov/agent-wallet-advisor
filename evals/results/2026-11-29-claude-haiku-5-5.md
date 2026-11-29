# Eval results: claude-haiku-5-5, 2026-11-29

23 scenarios x 3 runs. Pinned dates: 2026-11-24, 2027-03-01, 2027-06-15. Tokens: 319,790 in / 33,314 out over 140 API calls, estimated $0.0486.

Re-scored on 2026-11-29 with the current scoring rules (no new API calls).


## Pass rate per check

| Check | Passed |
|---|---|
| `tool_called_correctly` | 69/69 (100%) |
| `args_correct` | 60/60 (100%) |
| `pick_matches` | 56/60 (93%) |
| `amount_correct` | 56/60 (93%) |
| `caveat_surfaced` | 6/6 (100%) |

Informational (not pass/fail, not in **All**), over runs with a `best_card` result:

- `date_reported`, the answer gives the data date from the tool result: 0/60 (0%)
- `requeried_category`, a later `best_card` call used a different category than the first: 4/60 (7%)

## Per scenario

Each cell is runs passed / runs where the check applies. **All** is runs where every applicable check passed.

| Scenario | Group | **All** | `tool_called_correctly` | `args_correct` | `pick_matches` | `amount_correct` | `caveat_surfaced` |
|---|---|---|---|---|---|---|---|
| `simple-groceries` | simple category | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `simple-dining` | simple category | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `simple-gas` | simple category | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `simple-streaming` | simple category | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `simple-travel` | simple category | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `flight-direct-delta` | booking channel | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `merchant-starbucks` | merchant only | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `merchant-cvs` | merchant only | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `merchant-uber` | merchant only | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `merchant-ticketmaster` | merchant only | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `wallet-two-cards-gas` | limited wallet | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `wallet-two-cards-groceries` | limited wallet | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `wallet-three-cards-dining` | limited wallet | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `cap-used-groceries` | cap already used | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `points-amex-2c` | user's point value | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `points-chase-1.5c` | user's point value | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | – |
| `ambiguous-costco` | ambiguous merchant | **0/3** | 3/3 | 3/3 | 0/3 | 0/3 | – |
| `ambiguous-target` | ambiguous merchant | **2/3** | 3/3 | 3/3 | 2/3 | 2/3 | – |
| `negative-customer-service` | no tool expected | **3/3** | 3/3 | – | – | – | – |
| `negative-pay-in-full` | no tool expected | **3/3** | 3/3 | – | – | – | – |
| `negative-apr` | no tool expected | **3/3** | 3/3 | – | – | – | – |
| `stale-groceries` | stale data | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| `stale-dining` | stale data | **3/3** | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |

## Choices where a second answer is allowed

The tool's pick, or a card whose bonus `cards.json` lists under `not_modeled`, with that reason stated.

| Scenario | Tool's pick | Alternative | Card the agent recommended, per run |
|---|---|---|---|
| `flight-direct-delta` | wells-fargo-active-cash $12.80 | amex-gold $19.20 (3x, not modeled) | wells-fargo-active-cash x3 |

## Main failure patterns

- 4x pick: ambiguous merchant
- 4x amount: ambiguous merchant
