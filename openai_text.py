"""Structured text calls shared by transcript generation and blind evaluation."""
import os
import threading
from functools import lru_cache

LUNA = "gpt-6-luna"
SOL = "gpt-6.2-sol"
ASTRA = "gpt-6.3-astra"
MODEL = os.getenv("OPENAI_TRANSCRIPT_MODEL") or LUNA
# USD per million standard text tokens (input, cached input, output incl. reasoning).
PRICES = {LUNA: (0.10, 0.01, 0.50), SOL: (2, 0.10, 10), ASTRA: (8, 0.40, 40)}
_lock = threading.Lock()


@lru_cache
def client():
    from openai import OpenAI
    return OpenAI(max_retries=3, timeout=600)


def cost(model, tin, tout, cached=0):
    pin, pcache, pout = PRICES[model]
    return ((tin - cached) * pin + cached * pcache + tout * pout) / 1e6


def structured(model, system, user, schema, effort, limit, totals, hook=None):
    if model not in PRICES:
        raise ValueError(f"Unpriced model: {model}")
    response = client().responses.create(
        model=model, instructions=system, input=user, store=False,
        reasoning={"effort": effort}, max_output_tokens=limit,
        text={"format": {"type": "json_schema", "name": "result",
                         "strict": True, "schema": schema}})
    u = response.usage
    cached = getattr(u.input_tokens_details, "cached_tokens", 0) or 0
    with _lock:
        for key, value in dict(calls=1, input_tokens=u.input_tokens, cached_tokens=cached,
                               output_tokens=u.output_tokens,
                               thinking_tokens=u.output_tokens_details.reasoning_tokens or 0).items():
            totals[key] = totals.get(key, 0) + value
        totals["usd"] = round(cost(model, totals["input_tokens"], totals["output_tokens"],
                                   totals["cached_tokens"]), 8)
        totals["resolved_model"] = response.model
    if hook:
        hook(response)
    if response.status == "incomplete" and response.incomplete_details.reason == "max_output_tokens":
        return None
    if response.status != "completed" or not response.output_text:
        raise RuntimeError(f"{model}: no structured answer ({response.status}, {response.id})")
    import json
    return json.loads(response.output_text)
