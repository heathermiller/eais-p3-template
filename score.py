"""Your scorer. p3 calls score(case, output) once for each case, with the whole case, including "expected".

Return {"score": a number from 0 to 1, "correct": True or False}. Mark an almost right output as not correct.
Put a right output and an almost right output for one dev case in scorer_examples.jsonl. p3 run scores them first,
and warns you when score() gives a different score from the one you wrote there.
"""


def score(case, output):
    raise NotImplementedError("write your scorer in score.py")
