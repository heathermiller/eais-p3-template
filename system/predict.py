"""Your system. p3 calls setup() once at the start of each run, then predict(case) once for each case.

`case` holds only the id and the input of one line of your data files, e.g. {"id": "dev-001", "input": {...}}.
Return {"output": your output, "cost_usd": the cost of all model calls for this case in US dollars}.

Read your key from the OPENAI_API_KEY environment variable, and the API address from OPENAI_BASE_URL if it is set,
so that we can rerun your code with our own key. p3 reads both from your .env file.

If you run with --workers above 1, p3 calls predict from several threads at the same time, so your code must be
safe to call that way.

For a model outside OpenAI, read your team's key from OPENROUTER_API_KEY, send the requests to
https://openrouter.ai/api/v1, and name one provider with fallbacks off on every request, e.g.:

    client.chat.completions.create(
        model="qwen/qwen3.6-35b-a3b",
        messages=messages,
        extra_body={"provider": {"only": ["deepinfra"], "allow_fallbacks": False, "quantizations": ["fp8"]}},
    )

With that setting, our rerun of your code goes to the same provider at the same precision as your runs. Use the model
name from the model's OpenRouter page, never a name that starts with "~". p3 doesn't check this setting.
"""


def setup():
    # Optional. Load your model client, an index or a database here.
    pass


def predict(case):
    # Call your model here, and add up the cost of all its calls for this case in US dollars.
    raise NotImplementedError("write your system in system/predict.py")
    return {"output": None, "cost_usd": 0.0}
