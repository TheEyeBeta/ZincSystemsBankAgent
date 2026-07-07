"""
LLM-powered semantic description matching for L3.

Used as a fallback when thefuzz string matching fails to meet the similarity
threshold. Only invoked for fuzzy-match candidates where the amount and date
match but the description similarity is below the configured threshold.

Per the architecture doc (Section 6.1): The AI model is only invoked for
fuzzy description matching. It is not used for routine exact matching, which
is handled entirely by deterministic code. This minimises API spend.

Cache design
------------
Description-pair results are cached to avoid duplicate API calls for the
same pair within a reconciliation run.  The cache is an LRU-ordered dict
capped at ``_CACHE_MAX_SIZE`` entries so it can never grow without bound in
long-lived server processes.  The least-recently-used entry is evicted when
the cap is reached.  ``clear_cache()`` is called at the start of every
reconciliation run (see ``ReconciliationEngine.run_reconciliation``) to
prevent stale pairs from one run influencing the next.
"""

from __future__ import annotations

import json
import logging
from collections import OrderedDict
from typing import Optional

from app.config import settings

logger = logging.getLogger(__name__)

# Hard upper bound on the number of (description_pair → score) entries kept in
# memory.  At the 256-entry limit the least-recently-used pair is evicted
# before a new entry is stored, keeping the memory footprint constant
# regardless of server uptime.
_CACHE_MAX_SIZE: int = 256

# LRU-ordered mapping: the most-recently-used entry is always at the right
# (last) position; the least-recently-used entry is at the left (first).
_match_cache: OrderedDict[tuple[str, str], float] = OrderedDict()


# ---------------------------------------------------------------------------
# Internal LRU helpers — not part of the public API
# ---------------------------------------------------------------------------

def _cache_get(key: tuple[str, str]) -> Optional[float]:
    """Return the cached score and mark the entry as most-recently used.

    Returns None on a cache miss.  A stored score of 0.0 (not-a-match) is
    returned correctly because the miss sentinel is None, not falsy zero.
    """
    if key not in _match_cache:
        return None
    _match_cache.move_to_end(key)
    return _match_cache[key]


def _cache_put(key: tuple[str, str], value: float) -> None:
    """Store a score.  If the cache is at capacity, evict the LRU entry first."""
    if key in _match_cache:
        _match_cache.move_to_end(key)
    else:
        if len(_match_cache) >= _CACHE_MAX_SIZE:
            _match_cache.popitem(last=False)  # remove least-recently-used
    _match_cache[key] = value


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def semantic_similarity(desc1: str, desc2: str) -> Optional[float]:
    """Use OpenAI GPT to determine if two transaction descriptions refer to
    the same real-world transaction.

    Returns:
        A similarity score between 0.0 and 1.0, or None if the LLM is
        unavailable or the call fails.
    """
    if not settings.openai_api_key:
        return None

    # Normalise for cache lookup
    key = (desc1.strip().lower(), desc2.strip().lower())
    reverse_key = (key[1], key[0])

    cached = _cache_get(key)
    if cached is not None:
        return cached
    cached = _cache_get(reverse_key)
    if cached is not None:
        return cached

    try:
        import openai
        client = openai.OpenAI(api_key=settings.openai_api_key)

        response = client.chat.completions.create(
            model="gpt-4o-mini",
            temperature=0,
            max_tokens=50,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a bank reconciliation assistant. Given two transaction "
                        "descriptions — one from a bank statement and one from an internal "
                        "ledger — determine if they refer to the same real-world transaction. "
                        "Consider that the bank and ledger may use different naming conventions "
                        "(e.g., 'Revenue VAT payment' = 'Revenue Commissioners', "
                        "'AIB account fee' = 'Bank charges'). "
                        "Respond with ONLY a JSON object: {\"match\": true/false, \"confidence\": 0.0-1.0}"
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Bank description: \"{desc1}\"\n"
                        f"Ledger description: \"{desc2}\"\n"
                        "Are these the same transaction?"
                    ),
                },
            ],
        )

        content = response.choices[0].message.content.strip()
        result = json.loads(content)
        confidence = float(result.get("confidence", 0.0))
        is_match = result.get("match", False)

        score = confidence if is_match else 0.0
        _cache_put(key, score)

        logger.info(
            "LLM match: '%s' vs '%s' -> match=%s, confidence=%.2f",
            desc1, desc2, is_match, confidence,
        )
        return score

    except ImportError:
        logger.warning("openai package not installed. LLM matching disabled.")
        return None
    except Exception:
        logger.warning("LLM matching failed for '%s' vs '%s'.", desc1, desc2, exc_info=True)
        return None


def clear_cache() -> None:
    """Clear the LLM match cache.

    Called at the start of every reconciliation run by ReconciliationEngine
    so that description pairs from one run do not persist into the next.
    Also useful in test teardown.
    """
    _match_cache.clear()


def cache_info() -> dict[str, int]:
    """Return current cache statistics for monitoring and tests.

    Returns a dict with:
        ``size``    — number of entries currently held
        ``maxsize`` — the configured upper bound
    """
    return {"size": len(_match_cache), "maxsize": _CACHE_MAX_SIZE}
