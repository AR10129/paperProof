"""Exponential backoff with full jitter (AWS architecture blog variant)."""

from __future__ import annotations

import random

BASE_S = 5.0
CAP_S = 600.0


def delay_seconds(
    attempt: int, *, base: float = BASE_S, cap: float = CAP_S, rng: random.Random | None = None
) -> float:
    """Delay before retry number `attempt` (1-based): uniform in [0, min(cap, base * 2**(attempt-1))]."""
    if attempt < 1:
        raise ValueError("attempt is 1-based")
    upper = min(cap, base * 2 ** min(attempt - 1, 30))
    return (rng or random).uniform(0, upper)
