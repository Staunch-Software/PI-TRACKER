"""Live currency -> USD conversion for the Vendor Payment tab, cached for a day.

Source: open.er-api.com (free, no API key). `latest/USD` returns "1 USD = X <currency>", so an amount
in <currency> converts to USD as amount / X. On a fetch failure the last good rates are reused
(however old); with none cached at all, conversion returns None and callers flag the figure as partial
instead of silently dropping it.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from decimal import Decimal

import requests

logger = logging.getLogger(__name__)

_RATES_URL = "https://open.er-api.com/v6/latest/USD"
_CACHE_TTL_SECONDS = 24 * 60 * 60
_RETRY_AFTER_FAILURE_SECONDS = 15 * 60
_TIMEOUT_SECONDS = 8

_lock = threading.Lock()
_cache: dict | None = None  # {"rates": {CCY: Decimal per 1 USD}, "fetched_at": float, "as_of": str | None}
_next_retry_at: float = 0.0


@dataclass(slots=True)
class FxSnapshot:
    rates_per_usd: dict[str, Decimal]  # 1 USD = N <currency>
    as_of: str | None  # provider's "last update" date, e.g. "2026-12-11"

    def to_usd(self, amount: Decimal, currency: str) -> Decimal | None:
        code = (currency or "").strip().upper()
        if code == "USD":
            return amount
        rate = self.rates_per_usd.get(code)
        if not rate:
            return None
        return amount / rate


def _fetch() -> dict | None:
    try:
        resp = requests.get(_RATES_URL, timeout=_TIMEOUT_SECONDS)
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("result") != "success":
            raise ValueError(f"unexpected provider response: {payload.get('result')}")
        rates = {str(k).upper(): Decimal(str(v)) for k, v in payload["rates"].items() if v}
        raw_date = payload.get("time_last_update_utc") or ""
        # "Fri, 11 Dec 2026 00:02:31 +0000" -> "11 Dec 2026"
        as_of = " ".join(raw_date.split(" ")[1:4]) if raw_date else None
        return {"rates": rates, "fetched_at": time.time(), "as_of": as_of or None}
    except Exception as exc:  # noqa: BLE001 - network/JSON/shape errors all degrade the same way
        logger.warning("FX rate fetch failed: %s", exc)
        return None


def get_fx_snapshot() -> FxSnapshot | None:
    """Returns today's rates (cached 24h), the last good ones if a refresh fails, or None."""
    global _cache, _next_retry_at
    now = time.time()
    with _lock:
        fresh = _cache is not None and now - _cache["fetched_at"] < _CACHE_TTL_SECONDS
        if not fresh and now >= _next_retry_at:
            fetched = _fetch()
            if fetched:
                _cache = fetched
                _next_retry_at = 0.0
            else:
                _next_retry_at = now + _RETRY_AFTER_FAILURE_SECONDS
        if _cache is None:
            return None
        return FxSnapshot(rates_per_usd=_cache["rates"], as_of=_cache["as_of"])
