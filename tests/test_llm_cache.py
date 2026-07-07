"""
Tests for the bounded LRU cache in app/services/llm_matcher.py.

Covers:
    C01  _cache_get returns None on a miss (empty cache).
    C02  _cache_put / _cache_get round-trip: stored value is retrieved correctly.
    C03  A score of 0.0 (non-match) is stored and retrieved correctly — 0.0 is a
         valid cached result, not a sentinel for "miss".
    C04  LRU eviction: filling to _CACHE_MAX_SIZE + 1 entries evicts the
         least-recently-used entry and retains all others (size stays ≤ max).
    C05  Access refreshes recency: an early entry that is re-accessed is NOT
         evicted when a later entry pushes the cache over the limit.
    C06  cache_info() reports the correct current size and maxsize.
    C07  clear_cache() resets the cache to empty; size returns to 0.
    C08  semantic_similarity with no API key returns None immediately and never
         touches the cache.
    C09  semantic_similarity returns a cached value without calling the LLM when
         the same key is queried a second time (mock confirms single call).
    C10  semantic_similarity performs a symmetric lookup: a result stored under
         key (a, b) is returned for the query (b, a) without an additional API
         call.
    C11  semantic_similarity does NOT cache on API exception; a subsequent call
         for the same pair retries the API.
    C12  Filling the cache with _CACHE_MAX_SIZE + 50 entries never exceeds
         _CACHE_MAX_SIZE; the cache remains exactly at the limit.
"""

from __future__ import annotations

import json
from collections import OrderedDict
from unittest.mock import MagicMock, patch

import pytest

import app.services.llm_matcher as _mod
from app.services.llm_matcher import (
    _CACHE_MAX_SIZE,
    _cache_get,
    _cache_put,
    _match_cache,
    cache_info,
    clear_cache,
    semantic_similarity,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _clean_cache():
    """Guarantee a fresh cache before and after every test."""
    _match_cache.clear()
    yield
    _match_cache.clear()


# ---------------------------------------------------------------------------
# C01  Miss on empty cache
# ---------------------------------------------------------------------------

def test_c01_cache_get_miss_returns_none():
    assert _cache_get(("hello", "world")) is None


# ---------------------------------------------------------------------------
# C02  Basic put / get round-trip
# ---------------------------------------------------------------------------

def test_c02_put_get_round_trip():
    key = ("invoice payment", "supplier invoice")
    _cache_put(key, 0.95)
    assert _cache_get(key) == pytest.approx(0.95)


# ---------------------------------------------------------------------------
# C03  Score of 0.0 is stored and retrieved (not confused with a miss)
# ---------------------------------------------------------------------------

def test_c03_zero_score_is_not_treated_as_miss():
    key = ("bank charge", "unrelated ledger entry")
    _cache_put(key, 0.0)
    result = _cache_get(key)
    assert result is not None, "0.0 score must not be confused with a cache miss."
    assert result == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# C04  LRU eviction: inserting max+1 entries evicts the LRU entry
# ---------------------------------------------------------------------------

def test_c04_lru_eviction_removes_oldest():
    # Fill the cache to exactly the limit.
    for i in range(_CACHE_MAX_SIZE):
        _cache_put((f"a{i}", f"b{i}"), float(i))

    assert len(_match_cache) == _CACHE_MAX_SIZE

    # Inserting one more entry must evict the oldest (i=0).
    _cache_put(("new_a", "new_b"), 1.0)

    assert len(_match_cache) == _CACHE_MAX_SIZE, (
        f"Cache must not exceed {_CACHE_MAX_SIZE} entries after eviction."
    )
    assert _cache_get(("a0", "b0")) is None, (
        "The least-recently-used entry (index 0) must have been evicted."
    )
    assert _cache_get(("a1", "b1")) == pytest.approx(1.0), (
        "Entry at index 1 must still be present after evicting index 0."
    )
    assert _cache_get(("new_a", "new_b")) == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# C05  Accessing an early entry refreshes its recency — it is NOT evicted next
# ---------------------------------------------------------------------------

def test_c05_access_refreshes_recency():
    # Fill the cache.
    for i in range(_CACHE_MAX_SIZE):
        _cache_put((f"a{i}", f"b{i}"), float(i))

    # Touch the oldest entry so it becomes most-recently used.
    _ = _cache_get(("a0", "b0"))

    # Add one new entry — the new LRU should be index 1, not index 0.
    _cache_put(("fresh_a", "fresh_b"), 99.0)

    assert _cache_get(("a0", "b0")) is not None, (
        "Entry a0 was recently accessed and must NOT be evicted."
    )
    assert _cache_get(("a1", "b1")) is None, (
        "Entry a1 is now the LRU and must have been evicted."
    )


# ---------------------------------------------------------------------------
# C06  cache_info() reports current state correctly
# ---------------------------------------------------------------------------

def test_c06_cache_info_correct():
    info = cache_info()
    assert info["size"] == 0
    assert info["maxsize"] == _CACHE_MAX_SIZE

    _cache_put(("x", "y"), 0.5)
    info2 = cache_info()
    assert info2["size"] == 1
    assert info2["maxsize"] == _CACHE_MAX_SIZE


# ---------------------------------------------------------------------------
# C07  clear_cache() resets to empty
# ---------------------------------------------------------------------------

def test_c07_clear_cache_empties_store():
    for i in range(10):
        _cache_put((f"a{i}", f"b{i}"), float(i))

    assert cache_info()["size"] == 10
    clear_cache()
    assert cache_info()["size"] == 0
    assert _cache_get(("a0", "b0")) is None


# ---------------------------------------------------------------------------
# C08  semantic_similarity returns None without touching the cache when no key
# ---------------------------------------------------------------------------

def test_c08_no_api_key_returns_none_without_caching(monkeypatch):
    monkeypatch.setattr(_mod.settings, "openai_api_key", "")
    result = semantic_similarity("bank charges", "account fee")
    assert result is None
    assert cache_info()["size"] == 0, "No entry must be cached when the API key is absent."


# ---------------------------------------------------------------------------
# C09  Cache hit: second call returns cached result without re-calling the LLM
# ---------------------------------------------------------------------------

def test_c09_cache_hit_avoids_llm_call(monkeypatch):
    monkeypatch.setattr(_mod.settings, "openai_api_key", "sk-test")

    mock_response = MagicMock()
    mock_response.choices[0].message.content = json.dumps(
        {"match": True, "confidence": 0.92}
    )

    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = mock_response

    with patch("openai.OpenAI", return_value=mock_client) as mock_openai_cls:
        # First call — should hit the API.
        score1 = semantic_similarity("Revenue VAT payment", "Revenue Commissioners")
        assert score1 == pytest.approx(0.92)
        assert mock_client.chat.completions.create.call_count == 1

        # Second call with identical descriptions — must return from cache.
        score2 = semantic_similarity("Revenue VAT payment", "Revenue Commissioners")
        assert score2 == pytest.approx(0.92)
        assert mock_client.chat.completions.create.call_count == 1, (
            "LLM must NOT be called a second time for a cached pair."
        )


# ---------------------------------------------------------------------------
# C10  Symmetric lookup: (a,b) stored, queried as (b,a) — no extra API call
# ---------------------------------------------------------------------------

def test_c10_symmetric_lookup(monkeypatch):
    monkeypatch.setattr(_mod.settings, "openai_api_key", "sk-test")

    mock_response = MagicMock()
    mock_response.choices[0].message.content = json.dumps(
        {"match": True, "confidence": 0.88}
    )
    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = mock_response

    with patch("openai.OpenAI", return_value=mock_client):
        # Prime the cache with (a, b).
        score_ab = semantic_similarity("AIB account fee", "Bank charges")
        assert score_ab == pytest.approx(0.88)
        assert mock_client.chat.completions.create.call_count == 1

        # Query (b, a) — must hit cache via reverse_key without another API call.
        score_ba = semantic_similarity("Bank charges", "AIB account fee")
        assert score_ba == pytest.approx(0.88)
        assert mock_client.chat.completions.create.call_count == 1, (
            "Reverse-key lookup must not trigger a new LLM call."
        )


# ---------------------------------------------------------------------------
# C11  API exception: result NOT cached; subsequent call retries the API
# ---------------------------------------------------------------------------

def test_c11_exception_not_cached(monkeypatch):
    monkeypatch.setattr(_mod.settings, "openai_api_key", "sk-test")

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = RuntimeError("network error")

    with patch("openai.OpenAI", return_value=mock_client):
        result1 = semantic_similarity("desc a", "desc b")
        assert result1 is None
        assert cache_info()["size"] == 0, "Failed API calls must not be cached."

        # Second call — should retry (not short-circuit from cache).
        result2 = semantic_similarity("desc a", "desc b")
        assert result2 is None
        assert mock_client.chat.completions.create.call_count == 2, (
            "Each failed call must re-attempt the API."
        )


# ---------------------------------------------------------------------------
# C12  Size never exceeds _CACHE_MAX_SIZE regardless of how many pairs are inserted
# ---------------------------------------------------------------------------

def test_c12_size_never_exceeds_max():
    overfill = _CACHE_MAX_SIZE + 50
    for i in range(overfill):
        _cache_put((f"desc_{i}", f"other_{i}"), float(i % 100) / 100.0)

    final_size = cache_info()["size"]
    assert final_size == _CACHE_MAX_SIZE, (
        f"Cache size must be exactly {_CACHE_MAX_SIZE} after inserting {overfill} entries; "
        f"got {final_size}."
    )
