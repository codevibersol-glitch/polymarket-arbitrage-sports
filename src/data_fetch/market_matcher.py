"""Fuzzy matching between Polymarket events and Odds API events."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional

from thefuzz import fuzz

from src.config.constants import SPORT_KEY_MAP
from src.data_fetch.odds_api import OddsEvent
from src.data_fetch.polymarket_client import PolymarketEvent, PolymarketMarket

logger = logging.getLogger(__name__)

MATCH_THRESHOLD = 70  # Minimum fuzzy match score (0-100)


@dataclass
class MatchedPair:
    """A matched pair of Polymarket market and Odds API event."""

    poly_market: PolymarketMarket
    odds_event: OddsEvent
    match_score: float
    poly_outcome: str  # Which Polymarket outcome maps to which team
    odds_outcome: str  # Corresponding Odds API outcome name


def normalize_team_name(name: str) -> str:
    """Normalize team names for comparison.

    Removes common prefixes/suffixes, lowercases, strips whitespace.
    """
    name = name.lower().strip()
    # Remove common location prefixes for matching
    # e.g., "Los Angeles Lakers" -> "lakers"
    # But keep full name for initial match attempt
    name = re.sub(r"[^a-z0-9\s]", "", name)
    return name.strip()


def extract_teams_from_question(question: str) -> list[str]:
    """Extract team names from a Polymarket question.

    Handles patterns like:
    - "Will the Lakers win against the Celtics?"
    - "Lakers vs Celtics"
    - "Who will win: Lakers or Celtics?"
    - "Will the Los Angeles Lakers win the NBA Championship?"
    """
    question = question.lower()

    # Pattern: "X vs Y" or "X vs. Y"
    vs_match = re.search(r"(.+?)\s+vs\.?\s+(.+?)(?:\?|$|\s+(?:on|in|at))", question)
    if vs_match:
        return [vs_match.group(1).strip(), vs_match.group(2).strip()]

    # Pattern: "Will X win" or "Will X beat Y"
    win_match = re.search(r"will (?:the )?(.+?) (?:win|beat|defeat)", question)
    if win_match:
        teams = [win_match.group(1).strip()]
        beat_match = re.search(r"(?:beat|defeat) (?:the )?(.+?)(?:\?|$)", question)
        if beat_match:
            teams.append(beat_match.group(1).strip())
        return teams

    return []


def match_team_names(poly_text: str, odds_home: str, odds_away: str) -> tuple[Optional[str], float]:
    """Match Polymarket text against Odds API team names.

    Returns (matched_team, score) where matched_team is 'home' or 'away'.
    """
    poly_norm = normalize_team_name(poly_text)
    home_norm = normalize_team_name(odds_home)
    away_norm = normalize_team_name(odds_away)

    # Try direct token_sort_ratio (handles word order differences)
    home_score = fuzz.token_sort_ratio(poly_norm, home_norm)
    away_score = fuzz.token_sort_ratio(poly_norm, away_norm)

    # Also try partial ratio (handles "Lakers" matching "Los Angeles Lakers")
    home_partial = fuzz.partial_ratio(poly_norm, home_norm)
    away_partial = fuzz.partial_ratio(poly_norm, away_norm)

    home_best = max(home_score, home_partial)
    away_best = max(away_score, away_partial)

    if home_best > away_best and home_best >= MATCH_THRESHOLD:
        return "home", home_best
    elif away_best >= MATCH_THRESHOLD:
        return "away", away_best
    return None, 0


class MarketMatcher:
    """Matches Polymarket sports markets to Odds API events."""

    def __init__(self) -> None:
        self._match_cache: dict[str, Optional[MatchedPair]] = {}

    def clear_cache(self) -> None:
        self._match_cache.clear()

    def match_events(
        self,
        poly_events: list[PolymarketEvent],
        odds_events: dict[str, list[OddsEvent]],
    ) -> list[MatchedPair]:
        """Match Polymarket events against Odds API events.

        Args:
            poly_events: List of Polymarket events (sports tagged).
            odds_events: Dict of sport_key -> list of OddsEvent.

        Returns:
            List of matched pairs with confidence scores.
        """
        matches: list[MatchedPair] = []

        for poly_event in poly_events:
            for poly_market in poly_event.markets:
                if not poly_market.active or poly_market.closed:
                    continue
                if len(poly_market.tokens) != 2:
                    continue  # Only binary markets

                cache_key = poly_market.condition_id
                if cache_key in self._match_cache:
                    cached = self._match_cache[cache_key]
                    if cached is not None:
                        matches.append(cached)
                    continue

                match = self._find_best_match(poly_market, odds_events)
                self._match_cache[cache_key] = match
                if match is not None:
                    matches.append(match)

        logger.info("Matched %d Polymarket markets to Odds API events", len(matches))
        return matches

    def _find_best_match(
        self,
        poly_market: PolymarketMarket,
        odds_events: dict[str, list[OddsEvent]],
    ) -> Optional[MatchedPair]:
        """Find the best matching Odds API event for a Polymarket market."""
        question = poly_market.question
        teams = extract_teams_from_question(question)

        best_match: Optional[MatchedPair] = None
        best_score = 0

        for sport_key, events in odds_events.items():
            # Check if the Polymarket event category aligns with this sport
            sport_terms = SPORT_KEY_MAP.get(sport_key, [])
            category_match = any(
                term.lower() in poly_market.event_title.lower()
                or term.lower() in poly_market.category.lower()
                for term in sport_terms
            )
            if not category_match and sport_terms:
                # Also check the question text
                category_match = any(
                    term.lower() in question.lower() for term in sport_terms
                )

            for odds_event in events:
                # Try matching by team names
                score = self._score_match(
                    poly_market, odds_event, teams
                )
                if score > best_score and score >= MATCH_THRESHOLD:
                    best_score = score
                    # Determine outcome mapping
                    yes_token = next(
                        (t for t in poly_market.tokens if t.outcome.lower() == "yes"),
                        poly_market.tokens[0],
                    )
                    # Figure out which team the YES outcome refers to
                    team_side, _ = match_team_names(
                        question, odds_event.home_team, odds_event.away_team
                    )
                    odds_outcome = (
                        odds_event.home_team
                        if team_side == "home"
                        else odds_event.away_team
                    )

                    best_match = MatchedPair(
                        poly_market=poly_market,
                        odds_event=odds_event,
                        match_score=best_score,
                        poly_outcome=yes_token.outcome,
                        odds_outcome=odds_outcome,
                    )

        return best_match

    def _score_match(
        self,
        poly_market: PolymarketMarket,
        odds_event: OddsEvent,
        extracted_teams: list[str],
    ) -> float:
        """Score how well a Polymarket market matches an Odds API event."""
        scores: list[float] = []

        # Match event title against team names
        title = f"{poly_market.event_title} {poly_market.question}"
        title_norm = normalize_team_name(title)
        odds_text = f"{odds_event.home_team} {odds_event.away_team}"
        odds_norm = normalize_team_name(odds_text)

        scores.append(fuzz.token_sort_ratio(title_norm, odds_norm))

        # Match extracted team names
        for team in extracted_teams:
            _, team_score = match_team_names(
                team, odds_event.home_team, odds_event.away_team
            )
            if team_score > 0:
                scores.append(team_score)

        return max(scores) if scores else 0
