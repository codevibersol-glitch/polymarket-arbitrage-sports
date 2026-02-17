"""WebSocket manager for real-time Polymarket price feeds."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Callable, Optional

import websockets
from websockets.exceptions import ConnectionClosed

from src.config.settings import Settings
from src.data_fetch.cache import OrderBookSnapshot, PriceCache

logger = logging.getLogger(__name__)

MAX_ASSETS_PER_CONNECTION = 500


@dataclass
class MarketUpdate:
    """Parsed market channel event."""

    asset_id: str
    event_type: str  # "book", "price_change", "last_trade_price", "tick_size_change"
    timestamp: str
    price: Optional[float] = None
    changes: Optional[list] = None


class PolymarketWSManager:
    """Manages WebSocket connections for real-time market data.

    Features:
    - Auto-reconnect with exponential backoff
    - Chunks subscriptions into groups of 500 (Polymarket limit)
    - Updates PriceCache on price changes
    - Callback-based for external listeners
    """

    def __init__(self, settings: Settings, cache: PriceCache) -> None:
        self._settings = settings
        self._cache = cache
        self._connections: list[websockets.WebSocketClientProtocol] = []
        self._callbacks: list[Callable[[MarketUpdate], None]] = []
        self._running = False
        self._reconnect_delay = 1.0
        self._max_reconnect_delay = 60.0
        self._subscribed_assets: set[str] = set()
        self._tasks: list[asyncio.Task] = []

    def on_update(self, callback: Callable[[MarketUpdate], None]) -> None:
        """Register a callback for market updates."""
        self._callbacks.append(callback)

    async def start(self, asset_ids: list[str]) -> None:
        """Start WebSocket connections and subscribe to assets."""
        self._running = True
        self._subscribed_assets = set(asset_ids)

        # Chunk into groups of 500
        chunks = [
            asset_ids[i : i + MAX_ASSETS_PER_CONNECTION]
            for i in range(0, len(asset_ids), MAX_ASSETS_PER_CONNECTION)
        ]

        for chunk in chunks:
            task = asyncio.create_task(self._run_connection(chunk))
            self._tasks.append(task)

        logger.info(
            "Started %d WebSocket connections for %d assets",
            len(chunks),
            len(asset_ids),
        )

    async def stop(self) -> None:
        """Close all WebSocket connections."""
        self._running = False
        for task in self._tasks:
            task.cancel()
        for conn in self._connections:
            try:
                await conn.close()
            except Exception:
                pass
        self._connections.clear()
        self._tasks.clear()
        logger.info("WebSocket connections closed")

    async def _run_connection(self, asset_ids: list[str]) -> None:
        """Run a single WebSocket connection with auto-reconnect."""
        delay = self._reconnect_delay

        while self._running:
            try:
                async with websockets.connect(
                    self._settings.poly_ws_url,
                    ping_interval=30,
                    ping_timeout=10,
                ) as ws:
                    self._connections.append(ws)
                    delay = self._reconnect_delay  # Reset on success

                    # Subscribe
                    subscribe_msg = json.dumps({
                        "assets_ids": asset_ids,
                        "type": "market",
                    })
                    await ws.send(subscribe_msg)
                    logger.debug("Subscribed to %d assets", len(asset_ids))

                    # Listen for messages
                    async for raw_msg in ws:
                        try:
                            self._process_message(raw_msg)
                        except Exception as e:
                            logger.warning("Error processing WS message: %s", e)

            except ConnectionClosed as e:
                logger.warning("WebSocket connection closed: %s", e)
            except Exception as e:
                logger.error("WebSocket error: %s", e)

            if not self._running:
                break

            logger.info("Reconnecting WebSocket in %.1fs", delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, self._max_reconnect_delay)

    def _process_message(self, raw_msg: str) -> None:
        """Parse and dispatch a WebSocket message."""
        data = json.loads(raw_msg)

        # Polymarket WS sends arrays of events
        events = data if isinstance(data, list) else [data]

        for event in events:
            asset_id = event.get("asset_id", "")
            event_type = event.get("event_type", "")

            if not asset_id:
                continue

            update = MarketUpdate(
                asset_id=asset_id,
                event_type=event_type,
                timestamp=event.get("timestamp", ""),
            )

            # Update cache based on event type
            if event_type == "price_change":
                price_data = event.get("price")
                if price_data is not None:
                    update.price = float(price_data)
                    self._cache.set_price(asset_id, update.price)

            elif event_type == "book":
                # Full order book update
                bids = event.get("bids", [])
                asks = event.get("asks", [])
                if bids or asks:
                    snapshot = OrderBookSnapshot(
                        token_id=asset_id,
                        bids=bids,
                        asks=asks,
                        timestamp=time.time(),
                    )
                    self._cache.set_order_book(asset_id, snapshot)
                    update.changes = event.get("changes")

            # Dispatch to callbacks
            for callback in self._callbacks:
                try:
                    callback(update)
                except Exception as e:
                    logger.error("Callback error: %s", e)
