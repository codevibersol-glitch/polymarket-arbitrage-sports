"""Arbitrage detection and opportunity management."""

from src.arb_logic.detector import ArbDetector
from src.arb_logic.opportunity import (
    ArbType,
    ArbitrageOpportunity,
    LegSide,
    TradeLeg,
)

__all__ = [
    "ArbDetector",
    "ArbType",
    "ArbitrageOpportunity",
    "LegSide",
    "TradeLeg",
]