"""Your system. p3 calls setup() once at the start of each run, then predict(case) once per case.

`case` holds only the id and the input of one line of your data files, e.g. {"id": "dev-001", "input": {...}}.

Read your key from the OPENAI_API_KEY environment variable, and the API address from OPENAI_BASE_URL if it is set,
so that we can rerun your code with our own key. If you set workers above 1 in p3.toml, p3 calls predict from several
threads at the same time, so your code must be safe to run that way.
"""


def setup():
    # Optional. Load your model client, an index or a database here.
    pass


def predict(case):
    # Call your model here, and add up the cost of all its calls for this case in US dollars.
    raise NotImplementedError("write your system in system/predict.py")
    return {"output": None, "cost_usd": 0.0}
