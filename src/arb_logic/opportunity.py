"""Data structures for arbitrage opportunities."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class ArbType(str, Enum):
    """Types of arbitrage opportunities."""
    CROSS_PLATFORM = "cross_platform"
    INTRA_MARKET = "intra_market"
    NEG_RISK = "neg_risk"


class LegSide(str, Enum):
    """Side of a trade leg."""
    BUY_YES = "buy_yes"
    BUY_NO = "buy_no"
    SELL_YES = "sell_yes"
    SELL_NO = "sell_no"


@dataclass
class TradeLeg:
    """A single leg of an arbitrage trade."""
    token_id: str
    side: LegSide
    price: float
    size: float
    outcome: str
    market_question: str = ""
    bookmaker: str = ""
    external_odds: float = 0.0

    @property
    def cost(self) -> float:
        """USD cost of this leg."""
        if self.side in (LegSide.BUY_YES, LegSide.BUY_NO):
            return self.price * self.size
        else:
            return -self.price * self.size


@dataclass
class ArbitrageOpportunity:
    """A detected arbitrage opportunity with all legs."""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    arb_type: ArbType = ArbType.CROSS_PLATFORM
    condition_id: str = ""
    event_title: str = ""
    market_question: str = ""
    
    gross_edge: float = 0.0
    net_edge: float = 0.0
    implied_prob: float = 0.0
    poly_price: float = 0.0
    
    legs: list[TradeLeg] = field(default_factory=list)
    recommended_size_usd: float = 0.0
    expected_profit_usd: float = 0.0
    
    match_score: float = 0.0
    liquidity_usd: float = 0.0
    bookmakers_used: list[str] = field(default_factory=list)
    detected_at: str = ""
    
    max_slippage: float = 0.0
    confidence_score: float = 0.0
    
    @property
    def total_cost(self) -> float:
        """Total USD cost of all legs."""
        return sum(leg.cost for leg in self.legs)
    
    @property
    def is_profitable(self) -> bool:
        """Check if opportunity has positive expected value."""
        return self.net_edge > 0 and self.expected_profit_usd > 0

    def to_dict(self) -> dict:
        """Serialize to dictionary for logging/JSON."""
        return {
            "id": self.id,
            "arb_type": self.arb_type.value,
            "condition_id": self.condition_id,
            "event_title": self.event_title,
            "market_question": self.market_question,
            "gross_edge": self.gross_edge,
            "net_edge": self.net_edge,
            "implied_prob": self.implied_prob,
            "poly_price": self.poly_price,
            "recommended_size_usd": self.recommended_size_usd,
            "expected_profit_usd": self.expected_profit_usd,
            "num_legs": len(self.legs),
            "liquidity_usd": self.liquidity_usd,
            "confidence_score": self.confidence_score,
        }