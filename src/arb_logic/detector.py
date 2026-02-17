"""Arbitrage opportunity detection logic."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from src.arb_logic.opportunity import (
    ArbType,
    ArbitrageOpportunity,
    LegSide,
    TradeLeg,
)
from src.config.constants import POLY_FEE_RATE
from src.data_fetch.cache import PriceCache
from src.data_fetch.market_matcher import MatchedPair
from src.utils.math_helpers import (
    calculate_cross_platform_edge,
    calculate_intra_market_profit,
    remove_vig,
)

if TYPE_CHECKING:
    from src.config.settings import Settings
    from src.data_fetch.odds_api import OddsEvent
    from src.data_fetch.polymarket_client import PolymarketMarket

logger = logging.getLogger(__name__)


class ArbDetector:
    """Detects arbitrage opportunities from matched market pairs."""

    def __init__(self, settings: Settings, cache: PriceCache) -> None:
        self._settings = settings
        self._cache = cache
        self._min_edge = settings.min_edge_threshold
        self._fee_rate = POLY_FEE_RATE

    def scan_matched_pairs(
        self, matched_pairs: list[MatchedPair]
    ) -> list[ArbitrageOpportunity]:
        """Scan all matched pairs for arbitrage opportunities."""
        opportunities: list[ArbitrageOpportunity] = []
        all_edges: list[tuple[str, float, float, str]] = []  # (market, yes_edge, no_edge, outcome)

        for pair in matched_pairs:
            cross_opp = self._detect_cross_platform(pair)
            # Track edges for diagnosis
            edges = self._get_pair_edges(pair)
            if edges:
                all_edges.append(edges)
            if cross_opp and cross_opp.is_profitable:
                opportunities.append(cross_opp)

            intra_opp = self._detect_intra_market(pair)
            if intra_opp and intra_opp.is_profitable:
                opportunities.append(intra_opp)

        opportunities.sort(key=lambda o: o.net_edge, reverse=True)
        
        # Log top edges for diagnosis
        if all_edges:
            all_edges.sort(key=lambda x: max(x[1], x[2]), reverse=True)
            top_count = min(5, len(all_edges))
            logger.info("Top %d edges (threshold=%.1f%%):", top_count, self._min_edge * 100)
            for i, (market, yes_edge, no_edge, outcome) in enumerate(all_edges[:top_count]):
                max_edge = max(yes_edge, no_edge)
                best_side = "YES" if yes_edge >= no_edge else "NO"
                logger.info(
                    "  %d. %s: %s edge=%.2f%% (yes=%.2f%%, no=%.2f%%) outcome=%s",
                    i + 1,
                    market[:60] + "..." if len(market) > 60 else market,
                    best_side,
                    max_edge * 100,
                    yes_edge * 100,
                    no_edge * 100,
                    outcome,
                )
        
        logger.info(
            "Detected %d profitable opportunities from %d matched pairs",
            len(opportunities),
            len(matched_pairs),
        )
        return opportunities

    def _get_pair_edges(
        self, pair: MatchedPair
    ) -> Optional[tuple[str, float, float, str]]:
        """Get edge values for a matched pair for diagnostic logging."""
        poly_market = pair.poly_market
        odds_event = pair.odds_event

        if len(poly_market.tokens) != 2:
            return None

        yes_token = None
        no_token = None
        for token in poly_market.tokens:
            if token.outcome.lower() == "yes":
                yes_token = token
            elif token.outcome.lower() == "no":
                no_token = token

        if not yes_token or not no_token:
            return None

        yes_ob = self._cache.get_order_book(yes_token.token_id)
        no_ob = self._cache.get_order_book(no_token.token_id)

        yes_ask = yes_ob.best_ask if yes_ob else yes_token.price
        no_ask = no_ob.best_ask if no_ob else no_token.price

        home_prob = odds_event.get_consensus_probs(odds_event.home_team)
        away_prob = odds_event.get_consensus_probs(odds_event.away_team)

        if home_prob is None or away_prob is None:
            return None

        vig_free_probs = remove_vig([home_prob, away_prob])
        home_true_prob = vig_free_probs[0]
        away_true_prob = vig_free_probs[1]

        odds_outcome = pair.odds_outcome.lower()

        if odds_event.home_team.lower() == odds_outcome:
            true_prob = home_true_prob
        else:
            true_prob = away_true_prob

        yes_edge = calculate_cross_platform_edge(
            poly_price=yes_ask,
            external_implied_prob=true_prob,
            fee_rate=self._fee_rate,
        )

        no_edge = calculate_cross_platform_edge(
            poly_price=no_ask,
            external_implied_prob=1.0 - true_prob,
            fee_rate=self._fee_rate,
        )

        return (poly_market.question, yes_edge, no_edge, odds_outcome)

    def _detect_cross_platform(
        self, pair: MatchedPair
    ) -> Optional[ArbitrageOpportunity]:
        """Detect cross-platform arbitrage (Polymarket vs sportsbooks)."""
        poly_market = pair.poly_market
        odds_event = pair.odds_event

        if len(poly_market.tokens) != 2:
            return None

        yes_token = None
        no_token = None
        for token in poly_market.tokens:
            if token.outcome.lower() == "yes":
                yes_token = token
            elif token.outcome.lower() == "no":
                no_token = token

        if not yes_token or not no_token:
            return None

        yes_ob = self._cache.get_order_book(yes_token.token_id)
        no_ob = self._cache.get_order_book(no_token.token_id)

        yes_ask = yes_ob.best_ask if yes_ob else yes_token.price
        no_ask = no_ob.best_ask if no_ob else no_token.price

        home_prob = odds_event.get_consensus_probs(odds_event.home_team)
        away_prob = odds_event.get_consensus_probs(odds_event.away_team)

        if home_prob is None or away_prob is None:
            return None

        vig_free_probs = remove_vig([home_prob, away_prob])
        home_true_prob = vig_free_probs[0]
        away_true_prob = vig_free_probs[1]

        odds_outcome = pair.odds_outcome.lower()

        if odds_event.home_team.lower() == odds_outcome:
            true_prob = home_true_prob
        else:
            true_prob = away_true_prob

        yes_edge = calculate_cross_platform_edge(
            poly_price=yes_ask,
            external_implied_prob=true_prob,
            fee_rate=self._fee_rate,
        )

        no_edge = calculate_cross_platform_edge(
            poly_price=no_ask,
            external_implied_prob=1.0 - true_prob,
            fee_rate=self._fee_rate,
        )

        if yes_edge >= no_edge and yes_edge >= self._min_edge:
            best_odds = odds_event.get_best_odds(odds_event.home_team)
            if odds_outcome != odds_event.home_team.lower():
                best_odds = odds_event.get_best_odds(odds_event.away_team)
            
            return self._create_cross_platform_opp(
                poly_market=poly_market,
                odds_event=odds_event,
                token=yes_token,
                price=yes_ask,
                true_prob=true_prob,
                edge=yes_edge,
                side=LegSide.BUY_YES,
                match_score=pair.match_score,
                best_odds=best_odds,
            )

        elif no_edge >= self._min_edge:
            best_odds = odds_event.get_best_odds(odds_event.away_team)
            if odds_outcome == odds_event.away_team.lower():
                best_odds = odds_event.get_best_odds(odds_event.home_team)
            
            return self._create_cross_platform_opp(
                poly_market=poly_market,
                odds_event=odds_event,
                token=no_token,
                price=no_ask,
                true_prob=1.0 - true_prob,
                edge=no_edge,
                side=LegSide.BUY_NO,
                match_score=pair.match_score,
                best_odds=best_odds,
            )

        return None

    def _create_cross_platform_opp(
        self,
        poly_market: "PolymarketMarket",
        odds_event: "OddsEvent",
        token,
        price: float,
        true_prob: float,
        edge: float,
        side: LegSide,
        match_score: float,
        best_odds,
    ) -> ArbitrageOpportunity:
        """Create a cross-platform arbitrage opportunity."""
        size = 100.0

        leg = TradeLeg(
            token_id=token.token_id,
            side=side,
            price=price,
            size=size,
            outcome=token.outcome,
            market_question=poly_market.question,
            bookmaker=best_odds.bookmaker if best_odds else "",
            external_odds=best_odds.price if best_odds else 0.0,
        )

        confidence = self._calculate_confidence(
            match_score=match_score,
            liquidity=poly_market.liquidity,
            num_bookmakers=len(set(o.bookmaker for o in odds_event.bookmaker_odds)),
        )

        return ArbitrageOpportunity(
            arb_type=ArbType.CROSS_PLATFORM,
            condition_id=poly_market.condition_id,
            event_title=poly_market.event_title or odds_event.sport_title,
            market_question=poly_market.question,
            gross_edge=edge + self._fee_rate * true_prob,
            net_edge=edge,
            implied_prob=true_prob,
            poly_price=price,
            legs=[leg],
            recommended_size_usd=size * price,
            expected_profit_usd=edge * size * price,
            match_score=match_score,
            liquidity_usd=poly_market.liquidity,
            bookmakers_used=[leg.bookmaker] if leg.bookmaker else [],
            detected_at=datetime.now(timezone.utc).isoformat(),
            confidence_score=confidence,
        )

    def _detect_intra_market(
        self, pair: MatchedPair
    ) -> Optional[ArbitrageOpportunity]:
        """Detect intra-market arbitrage (YES + NO < $1)."""
        poly_market = pair.poly_market

        if len(poly_market.tokens) != 2:
            return None

        yes_token = None
        no_token = None
        for token in poly_market.tokens:
            if token.outcome.lower() == "yes":
                yes_token = token
            elif token.outcome.lower() == "no":
                no_token = token

        if not yes_token or not no_token:
            return None

        yes_ob = self._cache.get_order_book(yes_token.token_id)
        no_ob = self._cache.get_order_book(no_token.token_id)

        yes_ask = yes_ob.best_ask if yes_ob else None
        no_ask = no_ob.best_ask if no_ob else None

        if yes_ask is None or no_ask is None:
            return None

        total_cost = yes_ask + no_ask
        profit = calculate_intra_market_profit(
            yes_ask=yes_ask,
            no_ask=no_ask,
            fee_rate=self._fee_rate,
        )

        if profit <= 0:
            return None

        edge = profit / total_cost
        if edge < self._min_edge:
            return None

        yes_depth = self._get_available_depth(yes_ob)
        no_depth = self._get_available_depth(no_ob)
        max_size = min(yes_depth, no_depth)

        yes_leg = TradeLeg(
            token_id=yes_token.token_id,
            side=LegSide.BUY_YES,
            price=yes_ask,
            size=max_size,
            outcome="Yes",
            market_question=poly_market.question,
        )
        no_leg = TradeLeg(
            token_id=no_token.token_id,
            side=LegSide.BUY_NO,
            price=no_ask,
            size=max_size,
            outcome="No",
            market_question=poly_market.question,
        )

        confidence = self._calculate_confidence(
            match_score=pair.match_score,
            liquidity=poly_market.liquidity,
            depth=min(yes_depth, no_depth),
        )

        return ArbitrageOpportunity(
            arb_type=ArbType.INTRA_MARKET,
            condition_id=poly_market.condition_id,
            event_title=poly_market.event_title,
            market_question=poly_market.question,
            gross_edge=1.0 - total_cost,
            net_edge=edge,
            implied_prob=0.5,
            poly_price=total_cost,
            legs=[yes_leg, no_leg],
            recommended_size_usd=max_size * total_cost,
            expected_profit_usd=profit * max_size,
            match_score=pair.match_score,
            liquidity_usd=poly_market.liquidity,
            detected_at=datetime.now(timezone.utc).isoformat(),
            confidence_score=confidence,
        )

    def _get_available_depth(self, order_book, max_price_slippage: float = 0.02) -> float:
        """Calculate available depth within slippage tolerance."""
        if not order_book or not order_book.asks:
            return 0.0

        best_ask = float(order_book.asks[0]["price"])
        max_price = best_ask * (1 + max_price_slippage)

        total_size = 0.0
        for level in order_book.asks:
            price = float(level["price"])
            if price <= max_price:
                total_size += float(level["size"])
            else:
                break

        return total_size

    def _calculate_confidence(
        self,
        match_score: float,
        liquidity: float,
        num_bookmakers: int = 1,
        depth: float = 0.0,
    ) -> float:
        """Calculate confidence score for an opportunity."""
        match_factor = match_score / 100.0
        liquidity_factor = min(liquidity / 5000.0, 1.0)
        bookmaker_factor = min(num_bookmakers / 5.0, 1.0)
        depth_factor = min(depth / 500.0, 1.0) if depth > 0 else 0.5

        confidence = (
            match_factor * 0.3 +
            liquidity_factor * 0.25 +
            bookmaker_factor * 0.25 +
            depth_factor * 0.2
        )

        return min(confidence, 1.0)