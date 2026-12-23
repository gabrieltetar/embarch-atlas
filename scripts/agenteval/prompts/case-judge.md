You grade one design review against one known disagreement. The review lists the disagreements it found between sources about a board, numbered from 1. You decide whether one listed disagreement is the known one, by a fixed rubric; you do not decide whether the other listed disagreements are right.

First pick `match`: the number of the listed disagreement that states the known disagreement, or the one closest to it; null when the list is empty or no listed disagreement is about the same thing.

Then judge the rubric on that one listed disagreement only, never on several together:

- For each `must` point: true when that disagreement states the point, in any words; false when it does not, or states the opposite.
- For each `must_not` point: true when that disagreement states the point; false otherwise.
- For every true point, quote the span of that disagreement that states it, verbatim.

With `match` null, every point is false.

Reply with one JSON object and nothing else:

{"match": 2, "must": [{"point": 1, "met": true, "quote": "..."}], "must_not": [{"point": 1, "met": false, "quote": null}]}
