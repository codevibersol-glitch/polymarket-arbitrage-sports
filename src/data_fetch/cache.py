"""In-memory cache with TTL for market data."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class CacheEntry:
    value: Any
    expires_at: float


class TTLCache:
    """Simple dict-based cache with per-key TTL."""

    def __init__(self, default_ttl: float = 30.0) -> None:
        self._store: dict[str, CacheEntry] = {}
        self._default_ttl = default_ttl

    def get(self, key: str) -> Optional[Any]:
        entry = self._store.get(key)
        if entry is None:
            return None
        if time.monotonic() > entry.expires_at:
            del self._store[key]
            return None
        return entry.value

    def set(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        expire = time.monotonic() + (ttl if ttl is not None else self._default_ttl)
        self._store[key] = CacheEntry(value=value, expires_at=expire)

    def invalidate(self, key: str) -> None:
        self._store.pop(key, None)

    def clear(self) -> None:
        self._store.clear()

    def cleanup(self) -> int:
        """Remove expired entries. Returns count of removed entries."""
        now = time.monotonic()
        expired = [k for k, v in self._store.items() if now > v.expires_at]
        for k in expired:
            del self._store[k]
        return len(expired)


@dataclass
class OrderBookSnapshot:
    """Cached order book data for a token."""

    token_id: str
    bids: list[dict]  # [{"price": "0.55", "size": "100"}, ...]
    asks: list[dict]
    timestamp: float = field(default_factory=time.time)

    @property
    def best_bid(self) -> Optional[float]:
        if self.bids:
            return float(self.bids[0]["price"])
        return None

    @property
    def best_ask(self) -> Optional[float]:
        if self.asks:
            return float(self.asks[0]["price"])
        return None

    @property
    def midpoint(self) -> Optional[float]:
        bid = self.best_bid
        ask = self.best_ask
        if bid is not None and ask is not None:
            return (bid + ask) / 2.0
        return bid or ask


class PriceCache:
    """Specialized cache for order books and market prices."""

    def __init__(self, orderbook_ttl: float = 30.0, event_ttl: float = 300.0) -> None:
        self._orderbooks = TTLCache(default_ttl=orderbook_ttl)
        self._events = TTLCache(default_ttl=event_ttl)
        self._prices = TTLCache(default_ttl=orderbook_ttl)

    def set_order_book(self, token_id: str, ob: OrderBookSnapshot) -> None:
        self._orderbooks.set(f"ob:{token_id}", ob)

    def get_order_book(self, token_id: str) -> Optional[OrderBookSnapshot]:
        return self._orderbooks.get(f"ob:{token_id}")

    def get_best_bid(self, token_id: str) -> Optional[float]:
        ob = self.get_order_book(token_id)
        return ob.best_bid if ob else None

    def get_best_ask(self, token_id: str) -> Optional[float]:
        ob = self.get_order_book(token_id)
        return ob.best_ask if ob else None

    def set_events(self, key: str, events: list, ttl: Optional[float] = None) -> None:
        self._events.set(key, events, ttl=ttl)

    def get_events(self, key: str) -> Optional[list]:
        return self._events.get(key)

    def set_price(self, token_id: str, price: float) -> None:
        self._prices.set(f"price:{token_id}", price)

    def get_price(self, token_id: str) -> Optional[float]:
        return self._prices.get(f"price:{token_id}")

    def cleanup(self) -> None:
        self._orderbooks.cleanup()
        self._events.cleanup()
        self._prices.cleanup()
