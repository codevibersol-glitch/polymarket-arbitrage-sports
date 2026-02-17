"""The Odds API client for fetching real-time sports odds."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

import aiohttp

from src.config.settings import Settings
from src.utils.math_helpers import american_to_implied_prob, decimal_to_implied_prob
from src.utils.retry import async_retry

logger = logging.getLogger(__name__)


@dataclass
class BookmakerOdds:
    """Odds from a single bookmaker for one outcome."""

    bookmaker: str
    market_type: str  # h2h, spreads, totals
    outcome_name: str
    price: float  # decimal odds
    point: Optional[float] = None  # spread/total line
    implied_prob: float = 0.0


@dataclass
class OddsEvent:
    """An event from The Odds API with odds from multiple bookmakers."""

    event_id: str
    sport_key: str
    sport_title: str
    commence_time: str
    home_team: str
    away_team: str
    bookmaker_odds: list[BookmakerOdds] = field(default_factory=list)

    @property
    def teams_key(self) -> str:
        """Normalized key for matching: sorted team names."""
        return " vs ".join(sorted([self.home_team.lower(), self.away_team.lower()]))

    def get_consensus_probs(self, outcome_name: str) -> Optional[float]:
        """Get average implied probability across all bookmakers for an outcome."""
        probs = [
            o.implied_prob
            for o in self.bookmaker_odds
            if o.outcome_name.lower() == outcome_name.lower()
            and o.market_type == "h2h"
            and o.implied_prob > 0
        ]
        if not probs:
            return None
        return sum(probs) / len(probs)

    def get_best_odds(self, outcome_name: str) -> Optional[BookmakerOdds]:
        """Get the best (highest) odds for an outcome across bookmakers."""
        matching = [
            o
            for o in self.bookmaker_odds
            if o.outcome_name.lower() == outcome_name.lower()
            and o.market_type == "h2h"
        ]
        if not matching:
            return None
        return max(matching, key=lambda x: x.price)


class OddsAPIClient:
    """Async client for The Odds API."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._session: Optional[aiohttp.ClientSession] = None
        self._remaining_credits: Optional[int] = None
        self._used_credits: Optional[int] = None

    async def initialize(self) -> None:
        self._session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=30)
        )

    @property
    def remaining_credits(self) -> Optional[int]:
        return self._remaining_credits

    def _update_usage(self, headers: dict) -> None:
        """Track API credit usage from response headers."""
        remaining = headers.get("x-requests-remaining")
        used = headers.get("x-requests-used")
        if remaining is not None:
            self._remaining_credits = int(remaining)
        if used is not None:
            self._used_credits = int(used)

    @async_retry(max_retries=2, exceptions=(aiohttp.ClientError,))
    async def fetch_sports(self) -> list[dict]:
        """GET /v4/sports - List available sports."""
        url = f"{self._settings.odds_api_base}/sports"
        params = {"apiKey": self._settings.odds_api_key}

        async with self._session.get(url, params=params) as resp:
            self._update_usage(resp.headers)
            resp.raise_for_status()
            return await resp.json()

    @async_retry(max_retries=2, exceptions=(aiohttp.ClientError,))
    async def fetch_odds(
        self,
        sport_key: str,
        regions: Optional[str] = None,
        markets: Optional[str] = None,
        odds_format: str = "decimal",
    ) -> list[OddsEvent]:
        """Fetch odds for a sport from multiple bookmakers.

        Args:
            sport_key: Odds API sport key (e.g., 'basketball_nba').
            regions: Comma-separated regions (default from settings).
            markets: Comma-separated market types (default from settings).
            odds_format: 'decimal' or 'american'.

        Returns:
            List of OddsEvent with bookmaker odds and implied probabilities.
        """
        url = f"{self._settings.odds_api_base}/sports/{sport_key}/odds"
        params = {
            "apiKey": self._settings.odds_api_key,
            "regions": regions or self._settings.odds_api_regions,
            "markets": markets or self._settings.odds_api_markets,
            "oddsFormat": odds_format,
        }

        async with self._session.get(url, params=params) as resp:
            self._update_usage(resp.headers)
            resp.raise_for_status()
            data = await resp.json()

        events = []
        for ev in data:
            odds_event = OddsEvent(
                event_id=ev.get("id", ""),
                sport_key=ev.get("sport_key", sport_key),
                sport_title=ev.get("sport_title", ""),
                commence_time=ev.get("commence_time", ""),
                home_team=ev.get("home_team", ""),
                away_team=ev.get("away_team", ""),
            )

            for bm in ev.get("bookmakers", []):
                bookmaker_name = bm.get("title", bm.get("key", ""))
                for mkt in bm.get("markets", []):
                    market_type = mkt.get("key", "")
                    for outcome in mkt.get("outcomes", []):
                        price = float(outcome.get("price", 0))
                        point = outcome.get("point")

                        if odds_format == "decimal":
                            implied = decimal_to_implied_prob(price)
                        else:
                            implied = american_to_implied_prob(int(price))

                        odds_event.bookmaker_odds.append(
                            BookmakerOdds(
                                bookmaker=bookmaker_name,
                                market_type=market_type,
                                outcome_name=outcome.get("name", ""),
                                price=price,
                                point=float(point) if point is not None else None,
                                implied_prob=implied,
                            )
                        )

            events.append(odds_event)

        logger.info(
            "Fetched %d events for %s (credits remaining: %s)",
            len(events),
            sport_key,
            self._remaining_credits,
        )
        return events

    async def fetch_all_sports_odds(
        self, sport_keys: list[str]
    ) -> dict[str, list[OddsEvent]]:
        """Fetch odds for multiple sports concurrently."""
        tasks = {key: self.fetch_odds(key) for key in sport_keys}
        results: dict[str, list[OddsEvent]] = {}

        for key, coro in tasks.items():
            try:
                results[key] = await coro
            except Exception as e:
                logger.error("Failed to fetch odds for %s: %s", key, e)
                results[key] = []

        return results

    async def close(self) -> None:
        if self._session:
            await self._session.close()
            self._session = None
