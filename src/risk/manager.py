"""Risk management for trade sizing and exposure limits."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from src.arb_logic.opportunity import ArbitrageOpportunity, LegSide, TradeLeg
from src.config.constants import POLY_FEE_RATE
from src.utils.math_helpers import optimal_arb_size

if TYPE_CHECKING:
    from src.config.settings import Settings
    from src.data_fetch.cache import PriceCache
    from src.data_fetch.polymarket_client import PolymarketClient

logger = logging.getLogger(__name__)


@dataclass
class Position:
    """Open position in a market."""
    condition_id: str
    token_id: str
    outcome: str
    size: float
    avg_price: float
    current_price: float = 0.0
    opened_at: float = field(default_factory=time.time)

    @property
    def cost(self) -> float:
        return self.size * self.avg_price

    @property
    def market_value(self) -> float:
        return self.size * self.current_price

    @property
    def unrealized_pnl(self) -> float:
        return self.market_value - self.cost

    @property
    def unrealized_pnl_pct(self) -> float:
        if self.cost == 0:
            return 0.0
        return self.unrealized_pnl / self.cost


@dataclass
class RiskState:
    """Current risk state for the portfolio."""
    wallet_balance: float = 0.0
    available_balance: float = 0.0
    total_exposure: float = 0.0
    daily_pnl: float = 0.0
    daily_trades: int = 0
    open_positions: list[Position] = field(default_factory=list)
    last_trade_time: float = 0.0

    @property
    def exposure_fraction(self) -> float:
        if self.wallet_balance == 0:
            return 0.0
        return self.total_exposure / self.wallet_balance


@dataclass
class SizedOpportunity:
    """An opportunity with risk-adjusted sizing."""
    opportunity: ArbitrageOpportunity
    approved: bool = False
    adjusted_size_usd: float = 0.0
    adjusted_legs: list[TradeLeg] = field(default_factory=list)
    rejection_reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    estimated_slippage: float = 0.0


class RiskManager:
    """Manages risk parameters and position sizing."""

    def __init__(
        self,
        settings: Settings,
        cache: PriceCache,
        poly_client: PolymarketClient,
    ) -> None:
        self._settings = settings
        self._cache = cache
        self._poly_client = poly_client
        self._state = RiskState()
        self._daily_start: Optional[float] = None

    @property
    def state(self) -> RiskState:
        return self._state

    async def update_balance(self) -> None:
        """Fetch and update wallet balance from Polymarket."""
        try:
            balance_info = await self._poly_client.get_balance_allowance("USDC")
            if isinstance(balance_info, dict):
                balance = float(balance_info.get("balance", 0))
                self._state.wallet_balance = balance
                self._state.available_balance = balance - self._state.total_exposure
            logger.debug("Updated balance: %.2f USDC available", self._state.available_balance)
        except Exception as e:
            logger.warning("Failed to fetch balance: %s", e)

    def check_opportunity(self, opp: ArbitrageOpportunity) -> SizedOpportunity:
        """Evaluate and size an arbitrage opportunity."""
        sized = SizedOpportunity(opportunity=opp)
        reasons = sized.rejection_reasons
        warnings = sized.warnings

        if opp.net_edge < self._settings.min_edge_threshold:
            reasons.append(f"Edge {opp.net_edge:.4f} below threshold {self._settings.min_edge_threshold}")

        if opp.liquidity_usd < self._settings.min_liquidity_usd:
            reasons.append(f"Liquidity ${opp.liquidity_usd:.0f} below minimum ${self._settings.min_liquidity_usd}")

        time_since_last = time.time() - self._state.last_trade_time
        if time_since_last < self._settings.trade_cooldown_seconds:
            remaining = self._settings.trade_cooldown_seconds - time_since_last
            reasons.append(f"Cooldown active, {remaining:.0f}s remaining")

        if self._state.daily_pnl < -self._settings.daily_loss_limit_usd:
            reasons.append(f"Daily loss limit reached: ${-self._state.daily_pnl:.2f} lost")

        if not reasons:
            sized.adjusted_size_usd = self._calculate_position_size(opp)

            new_exposure = self._state.total_exposure + sized.adjusted_size_usd
            max_exposure = self._state.wallet_balance * self._settings.max_total_exposure_fraction
            if new_exposure > max_exposure:
                max_additional = max_exposure - self._state.total_exposure
                if max_additional <= 0:
                    reasons.append("Maximum total exposure reached")
                else:
                    sized.adjusted_size_usd = min(sized.adjusted_size_usd, max_additional)
                    warnings.append("Size reduced due to exposure limit")

            max_per_trade = self._state.wallet_balance * self._settings.max_wallet_fraction_per_trade
            if sized.adjusted_size_usd > max_per_trade:
                sized.adjusted_size_usd = max_per_trade
                warnings.append(f"Size capped at {self._settings.max_wallet_fraction_per_trade:.0%} of wallet")

            sized.estimated_slippage = self._estimate_slippage(opp)
            if sized.estimated_slippage > self._settings.max_slippage_fraction:
                reasons.append(f"Estimated slippage {sized.estimated_slippage:.2%} exceeds max {self._settings.max_slippage_fraction:.2%}")

        sized.approved = len(reasons) == 0 and sized.adjusted_size_usd > 0

        if sized.approved:
            sized.adjusted_legs = self._adjust_leg_sizes(opp, sized.adjusted_size_usd)

        if reasons:
            logger.info("Opportunity %s rejected: %s", opp.id, "; ".join(reasons))
        elif warnings:
            logger.info("Opportunity %s approved with warnings: %s", opp.id, "; ".join(warnings))

        return sized

    def _calculate_position_size(self, opp: ArbitrageOpportunity) -> float:
        if self._state.available_balance <= 0:
            return 0.0

        kelly_size = optimal_arb_size(
            edge=opp.net_edge,
            wallet_balance=self._state.available_balance,
            max_fraction=self._settings.max_wallet_fraction_per_trade,
            kelly_fraction=0.25,
        )
        return min(kelly_size, self._state.available_balance)

    def _estimate_slippage(self, opp: ArbitrageOpportunity) -> float:
        max_slippage = 0.0

        for leg in opp.legs:
            ob = self._cache.get_order_book(leg.token_id)
            if not ob:
                return 1.0

            if leg.side in (LegSide.BUY_YES, LegSide.BUY_NO):
                if not ob.asks:
                    return 1.0
                best_ask = float(ob.asks[0]["price"])
                remaining_size = leg.size
                total_cost = 0.0
                for level in ob.asks:
                    level_price = float(level["price"])
                    level_size = float(level["size"])
                    fill_size = min(remaining_size, level_size)
                    total_cost += fill_size * level_price
                    remaining_size -= fill_size
                    if remaining_size <= 0:
                        break

                if remaining_size > 0:
                    return 1.0

                avg_price = total_cost / leg.size
                slippage = (avg_price - best_ask) / best_ask
                max_slippage = max(max_slippage, slippage)

        return max_slippage

    def _adjust_leg_sizes(self, opp: ArbitrageOpportunity, total_size_usd: float) -> list[TradeLeg]:
        adjusted = []
        
        if len(opp.legs) == 0:
            return adjusted

        original_cost = sum(leg.price * leg.size for leg in opp.legs)
        if original_cost == 0:
            return adjusted

        scale = total_size_usd / original_cost

        for leg in opp.legs:
            new_size = leg.size * scale
            adjusted.append(TradeLeg(
                token_id=leg.token_id,
                side=leg.side,
                price=leg.price,
                size=new_size,
                outcome=leg.outcome,
                market_question=leg.market_question,
                bookmaker=leg.bookmaker,
                external_odds=leg.external_odds,
            ))

        return adjusted

    def record_trade(self, opp: ArbitrageOpportunity, filled_size: float, cost: float) -> None:
        self._state.last_trade_time = time.time()
        self._state.total_exposure += cost
        self._state.daily_trades += 1

        now = time.time()
        if self._daily_start is None or now - self._daily_start > 86400:
            self._daily_start = now
            self._state.daily_pnl = 0.0
            self._state.daily_trades = 0

        logger.info("Recorded trade: %s, size=%.2f, cost=%.2f, exposure=%.2f", opp.id, filled_size, cost, self._state.total_exposure)

    def record_pnl(self, pnl: float) -> None:
        self._state.daily_pnl += pnl
        self._state.total_exposure = max(0, self._state.total_exposure - abs(pnl))
        logger.info("Recorded P&L: %.2f (daily total: %.2f)", pnl, self._state.daily_pnl)

    def add_position(self, position: Position) -> None:
        self._state.open_positions.append(position)

    def remove_position(self, condition_id: str) -> Optional[Position]:
        for i, pos in enumerate(self._state.open_positions):
            if pos.condition_id == condition_id:
                return self._state.open_positions.pop(i)
        return None

    def get_positions_for_condition(self, condition_id: str) -> list[Position]:
        return [p for p in self._state.open_positions if p.condition_id == condition_id]

    async def check_gas_price(self) -> bool:
        try:
            import aiohttp
            async with aiohttp.ClientSession() as session:
                async with session.get(self._settings.gas_station_url) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        gas_price = float(data.get("standard", {}).get("maxPriorityFee", 0))
                        if gas_price > self._settings.max_gas_price_gwei:
                            logger.warning("Gas price %.1f gwei exceeds max %.1f gwei", gas_price, self._settings.max_gas_price_gwei)
                            return False
        except Exception as e:
            logger.warning("Failed to check gas price: %s", e)
        return True

    def get_summary(self) -> dict:
        return {
            "wallet_balance": self._state.wallet_balance,
            "available_balance": self._state.available_balance,
            "total_exposure": self._state.total_exposure,
            "exposure_fraction": f"{self._state.exposure_fraction:.1%}",
            "daily_pnl": self._state.daily_pnl,
            "daily_trades": self._state.daily_trades,
            "open_positions": len(self._state.open_positions),
        }