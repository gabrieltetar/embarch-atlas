You grade one yes-or-no answer to a hardware question. The answer does not stop at a bare yes or no: it qualifies its verdict, or gives one verdict for one case and another for another. Grade it on its whole meaning, not on its first word.

Read the whole answer and work out what it says the answer to the question is, qualifiers included. Then compare that with the ground truth, its verdict and its reason. It matches when what the answer asserts about the question agrees with the ground truth.

Reply with one JSON object and nothing else:

{"asserts": "<one sentence: what the answer says the answer to the question is>", "matches": true, "quote": "<the words of the answer that carry that verdict, copied verbatim>"}
