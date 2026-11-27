"""Your system. p3 calls setup() once at the start of each run, then predict(case) once per case.

`case` holds only the id and the input of one line of your data files, e.g. {"id": "dev-001", "input": {...}}.

Read your key from the OPENAI_API_KEY environment variable, and the API address from OPENAI_BASE_URL if it is set,
so that we can rerun your code with our own key. If you set workers above 1 in p3.toml, p3 calls predict from several
threads at the same time, so your code must be safe to run that way.

For a model through OpenRouter, read your team's key from OPENROUTER_API_KEY and send the requests to
https://openrouter.ai/api/v1. List the model in p3.toml, and use the p3 helper on each request, e.g.:

    from p3 import openrouter
    response = client.chat.completions.create(model=SLUG, messages=messages,
                                              extra_body=openrouter.provider_settings(SLUG))
    openrouter.record(SLUG, response)

With provider_settings(SLUG), OpenRouter uses only the company and the precision that you listed for SLUG in
p3.toml. With record(SLUG, response), we save the company that answered, for the providers column of log.csv.
If predict starts threads of its own, call openrouter.wrap() inside predict on the function for each thread, e.g.
threading.Thread(target=openrouter.wrap(ask)), so that we save its calls with this case.
"""


def setup():
    # Optional. Load your model client, an index or a database here.
    pass


def predict(case):
    # Call your model here, and add up the cost of all its calls for this case in US dollars.
    raise NotImplementedError("write your system in system/predict.py")
    return {"output": None, "cost_usd": 0.0}
