"""Your scorer. p3 calls score(case, output) once for each case, with the whole case, including "expected".

Return {"score": a number from 0 to 1, "correct": True or False}. Mark an almost right output as not correct.
Put a right output and an almost right output for one dev case in scorer_examples.jsonl. p3 run scores them first,
and warns you when score() gives a different score from the one you wrote there.
"""


def score(case, output):
    # If score calls a model, e.g. a judge, add p3.cost_usd(response) after each call and return the total as
    # cost_usd. p3 adds it to the cost of the case.
    raise NotImplementedError("write your scorer in score.py")


# Optional. To use extra_metrics, remove the # at the start of each line below. See README.md for an example.
#
# def extra_metrics(results):
#     """Optional. Write this function when you want a metric for the whole run that you can't
#     get by averaging the per-case score, e.g. micro-F1.
#
#     The argument results is a list with one dictionary per case in the run. Each dictionary
#     has the same fields as that case's line in predictions.jsonl, including any other fields
#     that your score function returned, e.g. tp, fp and fn. For example:
#         [{"id": "dev-001", ..., "score": 0.67, "tp": 2, "fp": 1, "fn": 1},
#          {"id": "dev-002", ...}]
#
#     Return a dictionary with one entry per metric. The key is the name you choose for the
#     metric, and the value is its number, e.g. {"micro_f1": 0.68}. p3 prints each entry under
#     the mean score, e.g. "Extra metrics: micro_f1 0.68", and saves the dictionary in
#     runs/<run id>/extra_metrics.json."""
#     return {}
