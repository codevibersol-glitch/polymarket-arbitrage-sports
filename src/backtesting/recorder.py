"""Record market data for backtesting."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from src.config.settings import Settings
from src.data_fetch.cache import OrderBookSnapshot

if TYPE_CHECKING:
    from src.data_fetch.odds_api import OddsEvent
    from src.data_fetch.polymarket_client import PolymarketEvent

logger = logging.getLogger(__name__)


class MarketRecorder:
    """Records market snapshots for backtesting."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._recording_dir = Path(settings.recording_dir)
        self._recording_dir.mkdir(parents=True, exist_ok=True)
        self._current_session: Optional[str] = None
        self._records: list[dict] = []

    def start_session(self, name: Optional[str] = None) -> str:
        """Start a new recording session."""
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        self._current_session = name or f"session_{timestamp}"
        self._records = []
        logger.info("Started recording session: %s", self._current_session)
        return self._current_session

    def record_snapshot(
        self,
        poly_events: list["PolymarketEvent"],
        odds_events: dict[str, list["OddsEvent"]],
        order_books: dict[str, OrderBookSnapshot],
    ) -> None:
        """Record a market snapshot."""
        if not self._current_session:
            self.start_session()

        snapshot = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "poly_events": [self._serialize_poly_event(e) for e in poly_events],
            "odds_events": {
                k: [self._serialize_odds_event(e) for e in v]
                for k, v in odds_events.items()
            },
            "order_books": {
                k: self._serialize_order_book(v)
                for k, v in order_books.items()
            },
        }
        self._records.append(snapshot)

    def _serialize_poly_event(self, event: "PolymarketEvent") -> dict:
        """Serialize a Polymarket event."""
        return {
            "event_id": event.event_id,
            "title": event.title,
            "slug": event.slug,
            "active": event.active,
            "category": event.category,
            "markets": [
                {
                    "condition_id": m.condition_id,
                    "question": m.question,
                    "slug": m.slug,
                    "active": m.active,
                    "closed": m.closed,
                    "liquidity": m.liquidity,
                    "volume": m.volume,
                    "neg_risk": m.neg_risk,
                    "tokens": [
                        {
                            "token_id": t.token_id,
                            "outcome": t.outcome,
                            "price": t.price,
                        }
                        for t in m.tokens
                    ],
                }
                for m in event.markets
            ],
        }

    def _serialize_odds_event(self, event: "OddsEvent") -> dict:
        """Serialize an Odds API event."""
        return {
            "event_id": event.event_id,
            "sport_key": event.sport_key,
            "sport_title": event.sport_title,
            "commence_time": event.commence_time,
            "home_team": event.home_team,
            "away_team": event.away_team,
            "bookmaker_odds": [
                {
                    "bookmaker": o.bookmaker,
                    "market_type": o.market_type,
                    "outcome_name": o.outcome_name,
                    "price": o.price,
                    "point": o.point,
                    "implied_prob": o.implied_prob,
                }
                for o in event.bookmaker_odds
            ],
        }

    def _serialize_order_book(self, ob: OrderBookSnapshot) -> dict:
        """Serialize an order book."""
        return {
            "token_id": ob.token_id,
            "bids": ob.bids,
            "asks": ob.asks,
            "timestamp": ob.timestamp,
        }

    def save_session(self) -> Optional[Path]:
        """Save the current session to a file."""
        if not self._current_session or not self._records:
            return None

        filename = f"{self._current_session}.jsonl"
        filepath = self._recording_dir / filename

        with open(filepath, "w", encoding="utf-8") as f:
            for record in self._records:
                f.write(json.dumps(record) + "\n")

        logger.info(
            "Saved %d snapshots to %s",
            len(self._records),
            filepath,
        )

        self._current_session = None
        self._records = []
        return filepath


class BacktestEngine:
    """Replay recorded data for backtesting."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._recording_dir = Path(settings.recording_dir)

    def list_recordings(self) -> list[Path]:
        """List available recording files."""
        return list(self._recording_dir.glob("*.jsonl"))

    def load_recording(self, filepath: Path) -> list[dict]:
        """Load a recording file."""
        records = []
        with open(filepath, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    records.append(json.loads(line))
        return records

    async def replay(
        self,
        filepath: Path,
        on_snapshot: callable,
        speed: float = 1.0,
    ) -> None:
        """Replay a recording at given speed.

        Args:
            filepath: Path to recording file.
            on_snapshot: Async callback for each snapshot.
            speed: Playback speed (1.0 = real-time, 10.0 = 10x faster).
        """
        records = self.load_recording(filepath)
        logger.info("Replaying %d snapshots from %s", len(records), filepath)

        prev_timestamp = None
        for record in records:
            # Parse timestamp
            current_time = datetime.fromisoformat(record["timestamp"])

            # Calculate delay
            if prev_timestamp and speed > 0:
                real_delay = (current_time - prev_timestamp).total_seconds()
                replay_delay = real_delay / speed
                if replay_delay > 0:
                    await asyncio.sleep(replay_delay)

            prev_timestamp = current_time

            # Call the callback
            await on_snapshot(record)

        logger.info("Replay complete")