"""Help for calling models through OpenRouter with your team's own key.

Use it in system/predict.py, e.g. with the openai package:

    import os
    from openai import OpenAI
    from p3 import openrouter

    client = OpenAI(base_url=openrouter.BASE_URL, api_key=os.environ["OPENROUTER_API_KEY"])
    SLUG = "qwen/qwen3.6-35b-a3b"

    def predict(case):
        response = client.chat.completions.create(model=SLUG, messages=[...],
                                                  extra_body=openrouter.provider_settings(SLUG))
        openrouter.record(SLUG, response)
        ...

provider_settings(slug) returns OpenRouter's provider settings for the company and the precision in the slug's
[[models]] section of p3.toml, with no fallback to another company. record(slug, response) saves the company that
answered, and p3 run writes it in runs/<run>/predictions.jsonl and in the providers column of log.csv.

Call record() in the thread where p3 calls predict. If predict starts threads of its own, call openrouter.wrap()
inside predict on each function you run in them, e.g. threading.Thread(target=openrouter.wrap(ask)) or
pool.submit(openrouter.wrap(ask), question). Then we save each call with the case that made it. We don't save a call
from a thread that predict started without a wrap() inside predict, or a call that comes after its case has
finished. If you use wrap() outside predict, e.g. as a decorator, calls in predict's own thread are saved as usual,
but calls in threads that predict starts are not.
"""
import contextlib
import functools
import threading
from contextvars import ContextVar

from .common import P3Error, load_config, name_problem, redact, require_root, warn

BASE_URL = "https://openrouter.ai/api/v1"


class _Case:
    """The OpenRouter calls of one case. `open` is false once p3 has finished the case."""

    def __init__(self):
        self.calls, self.open = [], True


_current = ContextVar("p3_openrouter_case", default=None)   # the case that this thread works for
_lock = threading.Lock()
_open_cases = 0
_warn_lock = threading.Lock()
_warned = set()


def _model(slug, root=None):
    problem = name_problem(slug)
    if problem:
        raise P3Error(f"the slug you passed to openrouter.provider_settings() {problem}")
    cfg = load_config(root or require_root())
    for m in cfg["models"]:
        if m.get("slug") == slug:
            return m
    raise P3Error(f'{slug} isn\'t in p3.toml. Add a [[models]] section for it with via = "openrouter", provider '
                  f'and quantization.')


def provider_settings(slug, root=None):
    """OpenRouter's provider settings for `slug`, from its [[models]] section in p3.toml: only the one company and
    the one precision you listed, with no fallback to another company. Pass them as extra_body with the openai
    package, or add them to the JSON body of your request."""
    m = _model(slug, root)
    if m.get("via") != "openrouter":
        raise P3Error(f'p3.toml lists {slug} with via = "{m.get("via")}". For a model through OpenRouter, set '
                      f'via = "openrouter" and add provider and quantization.')
    return {"provider": {"only": [m["provider"]], "allow_fallbacks": False,
                         "quantizations": [m["quantization"]], "require_parameters": True}}


def response_provider(response):
    """The provider field of an OpenRouter response: a dict, or an object from the openai package."""
    if isinstance(response, dict):
        value = response.get("provider")
    else:
        value = getattr(response, "provider", None)
        if value is None:
            extra = getattr(response, "model_extra", None)
            if isinstance(extra, dict):
                value = extra.get("provider")
    return value if isinstance(value, str) and value else None


def record(slug, response):
    """Save that `slug` was called and which company answered, from the provider field of OpenRouter's `response`.
    Returns the company's name as we saved it. Outside p3 run, e.g. when you try predict by hand, it saves nothing."""
    problem = name_problem(slug)
    if problem:
        raise P3Error(f"the slug you passed to openrouter.record() {problem}")
    provider = response_provider(response)
    if provider is None:
        _warn_once("an OpenRouter response had no provider field, so we saved the company as \"unknown\"")
        provider = "unknown"
    elif name_problem(provider.strip()):
        _warn_once("an OpenRouter response had a provider value that we can't save (it looks like a key, or it "
                   "isn't a plain name), so we saved the company as \"invalid\"")
        provider = "invalid"
    _add(_current.get(), {"slug": slug, "provider": provider.strip()})
    return provider.strip()


def _add(case, call):
    with _lock:
        if case is not None and case.open:
            case.calls.append(call)
            return
        running = _open_cases > 0
    if case is not None:
        _warn_once("openrouter.record() ran after its case had finished, so we didn't save the call. Wait for the "
                   "threads that predict starts before predict returns.")
    elif running:
        _warn_once("openrouter.record() ran in a thread that we couldn't match to a case, so we didn't save the call. "
                   "If predict starts threads, call openrouter.wrap() inside predict on the function for each "
                   "thread, e.g. threading.Thread(target=openrouter.wrap(ask)). If you call wrap() outside "
                   "predict, e.g. as a decorator, we have no case to pass on.")


def wrap(fn):
    """`fn` for use in a thread that predict starts. When the thread calls it, record() saves its calls with the case
    that called wrap(). Call wrap() inside predict, e.g. pool.submit(openrouter.wrap(ask), question). Outside a case,
    e.g. as a decorator at the top of your file, wrap() returns a function that works like `fn`, so its calls are
    saved only in predict's own thread."""
    case = _current.get()

    @functools.wraps(fn)
    def run(*args, **kwargs):
        if case is None:  # wrapped outside a case: leave the thread's own case as it is
            return fn(*args, **kwargs)
        token = _current.set(case)
        try:
            return fn(*args, **kwargs)
        finally:
            _current.reset(token)
    return run


def _warn_once(msg):
    with _warn_lock:
        if msg in _warned:
            return
        _warned.add(msg)
    warn(redact(msg))


@contextlib.contextmanager
def collect():
    """For p3 run: collect the calls that record() saves while one case runs. Yields the list of calls; once the
    block ends, the case is finished and later calls aren't added, so read the list after the block."""
    global _open_cases
    case = _Case()
    token = _current.set(case)
    with _lock:
        _open_cases += 1
    try:
        yield case.calls
    finally:
        _current.reset(token)
        with _lock:
            case.open = False
            _open_cases -= 1
