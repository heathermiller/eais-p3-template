"""Your scorer. p3 calls score(case, output) once per case, with the whole case, including "expected".

Return {"score": a number from 0 to 1, "correct": True or False}. Mark an almost right output as not correct.
Try your scorer on right and almost right outputs in scorer_examples.jsonl with `python -m p3 scorer-check`.
"""


def score(case, output):
    raise NotImplementedError("write your scorer in score.py")
