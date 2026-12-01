"""p3: the Project 3 tool for Engineering AI Systems (USI, Fall 2026).

Run it from the top folder of your project with `python -m p3 run` or `python -m p3 pack`.
In your code, add `cost += p3.cost_usd(response)` after each model call. See "Cost" in README.md.
"""

from .common import cost_usd  # noqa: F401

__version__ = "0.2.0"
