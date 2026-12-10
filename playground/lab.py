"""Shared setup for playground experiments: `from lab import *`.

Loads ../.env, defines the two LLMs we use, and `live()` — the guarded context for real runs
(budget + iteration cap + optional Langfuse tracing).
"""

from __future__ import annotations

import os
from contextlib import ExitStack, contextmanager
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

import jaz  # noqa: E402
from jaz import ConfigOverride, invoke, scope  # noqa: E402,F401
from jaz.hooks import BudgetPool, IterationLimit, LangfuseTracing, ReturnType  # noqa: E402,F401
from jaz.llm import LiteLLM, MockLLM  # noqa: E402,F401

# Strong model (Anthropic direct). Litellm knows its price → dollar budgets work.
SONNET = "anthropic/claude-sonnet-5-5"
# Cheap/fast model (OpenRouter). Not in litellm's price map → use calls_budget, not cost_budget.
QWEN = "openrouter/qwen/qwen3.8-flash"
# Alternative analyst model (OpenRouter, reasoning; not in litellm price map -> calls_budget only).
DEEPSEEK = "openrouter/deepseek/deepseek-v4.1-flash-1017"
# Frontier model for meta-agents (writes prompts and skills for QWEN). Priced in litellm.
OPUS = "anthropic/claude-opus-5-5"


def llm(model: str = QWEN, **params) -> LiteLLM:
    # Per-request timeout: an OpenRouter stream once stalled for 7 h on an open socket (no default
    # timeout); a timeout is an APITimeoutError, which JAZ's retry policy retries.
    params.setdefault("timeout", 180)
    return LiteLLM(model=model, **params)


@contextmanager
def live(
    model: str = QWEN,
    *,
    max_cost: float = 0.50,
    max_calls: int = 30,
    max_iterations: int = 15,
    trace: bool = True,
):
    """Run real LLM calls safely: model + budget + iteration cap + Langfuse (if keys set)."""
    m = llm(model)
    budget = (
        BudgetPool(cost_budget=max_cost, calls_budget=max_calls)
        if m.model_info.can_report_cost
        else BudgetPool(calls_budget=max_calls)
    )
    with ExitStack() as stack:
        stack.enter_context(ConfigOverride(llm=m))
        stack.enter_context(budget)
        stack.enter_context(IterationLimit(max_iterations=max_iterations))
        if trace and os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"):
            stack.enter_context(LangfuseTracing(service_name="jaz-playground"))
        yield m
