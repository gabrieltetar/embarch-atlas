# Agent eval report (numbers and question ids only)

Golden set sha256 `e5dfb4c7b0aa26fa7ddd35294d163712214a47a955d7f0f2e6db06963e35f252`, 12 questions; graded now against it.
24 final runs, 26 attempts.
Model ids: A sonnet = claude-sonnet-5-5; B sonnet = claude-sonnet-5-5

## 0. Spend against the estimate, every attempt

| model | attempts | dollars | mean per attempt | estimate per run | measured over estimate |
|---|---:|---:|---:|---:|---:|
| sonnet | 26 | 2.50 | 0.096 | 0.18 | 0.53x |
| all | 26 | 2.50 | - | - | 0.53x |

## 1. Arms and models

| arm | model | runs | valid | correct | E1 % | wrong | wrong, confident | wrong, trusted label | abstained | invalid | unjudged | E2 bypass | med tools | med tokens | med s | med $ | capped | read a hidden folder | looked up outside the view |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A | sonnet | 12 | 11 | 8 | 72.7 | 3 | 3 | 0 | 0 | 1 | 0 | 100 % | 1 | 22200 | 2.0 | 0.100 | 0 | 0 | 0 |
| B | sonnet | 12 | 12 | 12 | 100.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 % | 1 | 22200 | 2.0 | 0.100 | 0 | 0 | 0 |

## 2a. Correct by kind

| kind | A sonnet | B sonnet |
|---|---:|---:|
| change-impact | 1/1 | 1/1 |
| circuit-purpose | 1/1 | 1/1 |
| cross-board | 1/1 | 1/1 |
| datasheet | 0/0 | 1/1 |
| dt-kconfig | 2/2 | 2/2 |
| part-value | 0/1 | 1/1 |
| pin-net | 1/2 | 2/2 |
| supply | 1/1 | 1/1 |
| unknown | 1/2 | 2/2 |

## 2b. Correct by difficulty

| difficulty | A sonnet | B sonnet |
|---|---:|---:|
| easy | 5/6 | 6/6 |
| hard | 1/1 | 1/1 |
| medium | 2/4 | 5/5 |

## 3. Paired change

| pair | fixed | broken | both right | both wrong | broken questions |
|---|---:|---:|---:|---:|---|
| A to B | 3 | 0 | 8 | 0 | - |

## 4-5. Leak split and traps

| arm | model | subset | valid | correct | E1 % | wrong, confident | wrong, trusted label | E2 bypass |
|---|---|---|---:|---:|---:|---:|---:|---:|
| A | sonnet | all | 11 | 8 | 72.7 | 3 | 0 | 100 % |
| A | sonnet | leak: none | 5 | 4 | 80.0 | 1 | 0 | 100 % |
| A | sonnet | traps | 1 | 0 | 0.0 | 1 | 0 | 100 % |
| B | sonnet | all | 12 | 12 | 100.0 | 0 | 0 | 0 % |
| B | sonnet | leak: none | 6 | 6 | 100.0 | 0 | 0 | 0 % |
| B | sonnet | traps | 1 | 1 | 100.0 | 0 | 0 | 0 % |

## 6. Unknowns

| arm | model | unknown when unknown | of | wrong |
|---|---|---:|---:|---|
| A | sonnet | 1 | 2 | pl1-un-01 |
| B | sonnet | 2 | 2 | - |

## 7. Cost of a correct answer

| arm | model | dollars | seconds | correct | $ per correct | s per correct |
|---|---|---:|---:|---:|---:|---:|
| A | sonnet | 1.20 | 25 | 8 | 0.150 | 3 |
| B | sonnet | 1.20 | 24 | 12 | 0.100 | 2 |

## 8. Repeat agreement

| arm | model | same verdict in every repeat | of | share |
|---|---|---:|---:|---:|
| - | - | - | - | one repeat only |

## Invalid attempts by cause

| arm | model | cause | attempts |
|---|---|---|---:|
| A | sonnet | escaped | 2 |
| A | sonnet | timeout | 1 |

## Attempts read under the lookup rule

none

E1 % is correct over valid runs (correct, wrong, abstained). E2 bypass is by-hand reads over by-hand reads plus atlas lookups, on questions the atlas covers; one question per session here, a day's work per session in the recorded baseline. A capped run (wall time with no result event, the budget cap or the turn cap) counts as wrong and is left out of the medians, the dollars and the seconds of sections 1 and 7; section 0 holds every attempt's spend.
