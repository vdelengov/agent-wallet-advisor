# Eval comparison: claude-haiku-5-5 vs claude-sonnet-5-5

23 scenarios x 3 runs each, same scenarios and scoring.

## Pass rate per check

| | `claude-haiku-5-5` | `claude-sonnet-5-5` |
|---|---|---|
| `tool_called_correctly` | 69/69 (100%) | 69/69 (100%) |
| `args_correct` | 60/60 (100%) | 57/60 (95%) |
| `pick_matches` | 56/60 (93%) | 59/60 (98%) |
| `amount_correct` | 56/60 (93%) | 59/60 (98%) |
| `caveat_surfaced` | 6/6 (100%) | 6/6 (100%) |
| **All checks passed** | **65/69 (94%)** | **66/69 (96%)** |

Informational (not pass/fail), over runs with a `best_card` result:

| | `claude-haiku-5-5` | `claude-sonnet-5-5` |
|---|---|---|
| Answer gives the data date | 0/60 (0%) | 6/60 (10%) |
| Re-queried with a different category | 4/60 (7%) | 0/60 (0%) |

## Per scenario (runs where every applicable check passed)

| Scenario | Group | `claude-haiku-5-5` | `claude-sonnet-5-5` |
|---|---|---|---|
| `simple-groceries` | simple category | 3/3 | 3/3 |
| `simple-dining` | simple category | 3/3 | 3/3 |
| `simple-gas` | simple category | 3/3 | 3/3 |
| `simple-streaming` | simple category | 3/3 | 3/3 |
| `simple-travel` | simple category | 3/3 | 3/3 |
| `flight-direct-delta` | booking channel | 3/3 | 3/3 |
| `merchant-starbucks` | merchant only | 3/3 | 3/3 |
| `merchant-cvs` | merchant only | 3/3 | 3/3 |
| `merchant-uber` | merchant only | 3/3 | 3/3 |
| `merchant-ticketmaster` | merchant only | 3/3 | 3/3 |
| `wallet-two-cards-gas` | limited wallet | 3/3 | 3/3 |
| `wallet-two-cards-groceries` | limited wallet | 3/3 | 3/3 |
| `wallet-three-cards-dining` | limited wallet | 3/3 | 3/3 |
| `cap-used-groceries` | cap already used | 3/3 | 3/3 |
| `points-amex-2c` | user's point value | 3/3 | 3/3 |
| `points-chase-1.5c` | user's point value | 3/3 | 3/3 |
| `ambiguous-costco` | ambiguous merchant | 0/3 | 0/3 |
| `ambiguous-target` | ambiguous merchant | 2/3 | 3/3 |
| `negative-customer-service` | no tool expected | 3/3 | 3/3 |
| `negative-pay-in-full` | no tool expected | 3/3 | 3/3 |
| `negative-apr` | no tool expected | 3/3 | 3/3 |
| `stale-groceries` | stale data | 3/3 | 3/3 |
| `stale-dining` | stale data | 3/3 | 3/3 |

## Cost

| | `claude-haiku-5-5` | `claude-sonnet-5-5` |
|---|---|---|
| Tokens in / out | 319,790 / 33,314 | 307,481 / 31,914 |
| API calls | 140 | 131 |
| Estimated cost | $0.0486 | $0.9341 |
