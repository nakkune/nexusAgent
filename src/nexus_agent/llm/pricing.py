from __future__ import annotations

# 1M 토큰 기준 단가 (USD): (input_per_1m, output_per_1m)
MODEL_PRICING_USD_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-4.1": (2.0, 8.0),
    "gpt-4.1-mini": (0.4, 1.6),
    "gpt-4o": (2.5, 10.0),
    "gpt-4o-mini": (0.15, 0.6),
    "o3-mini": (1.1, 4.4),
    "claude-sonnet-4-20250514": (3.0, 15.0),
    "claude-3-7-sonnet-latest": (3.0, 15.0),
    "claude-3-5-haiku-latest": (0.8, 4.0),
    "gemini-2.5-pro": (1.25, 10.0),
    "gemini-2.5-flash": (0.15, 0.6),
}


def estimate_cost_usd(
    model_name: str,
    prompt_tokens: int,
    completion_tokens: int,
    is_local: bool = False,
) -> float:
    if is_local:
        return 0.0
    normalized = model_name.lower()
    rates = MODEL_PRICING_USD_PER_1M.get(normalized)
    if rates is None:
        for prefix, price in MODEL_PRICING_USD_PER_1M.items():
            if normalized.startswith(prefix):
                rates = price
                break
    if rates is None:
        return 0.0
    in_rate, out_rate = rates
    cost = (prompt_tokens / 1_000_000) * in_rate + (completion_tokens / 1_000_000) * out_rate
    return round(cost, 6)
