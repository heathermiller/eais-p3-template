"""Your system. p3 calls setup() once at the start of each run, then predict(case) once for each case.

`case` holds only the id and the input of one line of your data files, e.g. {"id": "dev-001", "input": {...}}.
Return {"output": your output, "cost_usd": the cost of all model calls for this case in US dollars}.
You can also return other fields, e.g. the number of tokens, and p3 saves them on the case's line of
predictions.jsonl. p3 measures how long predict runs on each case and saves it there as predict_seconds.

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

# Example: one plain request through the course app. To use it, remove the # at the start of each line here and
# in predict() below, and delete the raise line in predict(). Add the cost line after every model call you make.
#
# from openai import OpenAI
# import p3
# client = OpenAI()   # reads OPENAI_API_KEY and OPENAI_BASE_URL from your .env


def setup():
    # Optional. Load your model client, an index or a database here.
    pass


def predict(case):
    # Call your model here, and add up the cost of all its calls for this case in US dollars.
    #
    # response = client.chat.completions.create(
    #     model="gpt-6-luna",
    #     messages=[{"role": "user", "content": case["input"]}],
    # )
    # cost = p3.cost_usd(response)
    # return {"output": response.choices[0].message.content, "cost_usd": cost}
    raise NotImplementedError("write your system in system/predict.py")
    return {"output": None, "cost_usd": 0.0}
