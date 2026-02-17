"""Trade execution engine for Polymarket orders."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from enum import Enum
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from src.arb_logic.opportunity import ArbitrageOpportunity, LegSide, TradeLeg
from src.config.settings import ExecutionMode

if TYPE_CHECKING:
    from src.config.settings import Settings
    from src.data_fetch.cache import PriceCache
    from src.data_fetch.polymarket_client import PolymarketClient
    from src.risk.manager import RiskManager, SizedOpportunity

logger = logging.getLogger(__name__)


class ExecutionStatus(str, Enum):
    """Status of an execution attempt."""
    PENDING = "pending"
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class LegExecution:
    """Result of executing a single leg."""
    token_id: str
    side: LegSide
    requested_size: float
    filled_size: float = 0.0
    avg_price: float = 0.0
    total_cost: float = 0.0
    order_id: str = ""
    error: str = ""
    timestamp: str = ""

    @property
    def success(self) -> bool:
        return self.filled_size > 0 and not self.error


@dataclass
class ExecutionResult:
    """Result of executing an arbitrage opportunity."""
    opportunity_id: str
    status: ExecutionStatus = ExecutionStatus.PENDING
    total_cost: float = 0.0
    total_filled: float = 0.0
    legs_executed: list[LegExecution] = field(default_factory=list)
    error_message: str = ""
    gas_used: Optional[float] = None
    execution_time_ms: float = 0.0
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def success(self) -> bool:
        return self.status == ExecutionStatus.SUCCESS

    @property
    def total_value(self) -> float:
        return sum(leg.filled_size * leg.avg_price for leg in self.legs_executed)


class Executor:
    """Executes arbitrage trades on Polymarket."""

    def __init__(
        self,
        settings: Settings,
        cache: PriceCache,
        poly_client: PolymarketClient,
        risk_manager: RiskManager,
    ) -> None:
        self._settings = settings
        self._cache = cache
        self._poly_client = poly_client
        self._risk_manager = risk_manager
        self._order_count = 0
        self._last_order_time = 0.0

    async def execute(self, sized: "SizedOpportunity") -> ExecutionResult:
        """Execute a sized arbitrage opportunity."""
        opp = sized.opportunity
        result = ExecutionResult(opportunity_id=opp.id)
        start_time = asyncio.get_event_loop().time()

        if self._settings.execution_mode == ExecutionMode.DRY_RUN:
            return await self._dry_run_execute(sized, result)

        try:
            await self._rate_limit()

            for leg in sized.adjusted_legs:
                leg_result = await self._execute_leg(leg, opp)
                result.legs_executed.append(leg_result)

                if leg_result.success:
                    result.total_cost += leg_result.total_cost
                    result.total_filled += leg_result.filled_size
                else:
                    logger.error("Leg execution failed for %s: %s", leg.token_id[:12], leg_result.error)
                    await self._reverse_partial(result)
                    result.status = ExecutionStatus.FAILED
                    result.error_message = leg_result.error
                    break

            if result.status == ExecutionStatus.PENDING:
                if result.total_filled > 0:
                    expected_size = sum(leg.size for leg in sized.adjusted_legs)
                    if result.total_filled >= expected_size * 0.99:
                        result.status = ExecutionStatus.SUCCESS
                    else:
                        result.status = ExecutionStatus.PARTIAL

            if result.status in (ExecutionStatus.SUCCESS, ExecutionStatus.PARTIAL):
                self._risk_manager.record_trade(opp, result.total_filled, result.total_cost)

        except Exception as e:
            logger.exception("Execution failed for %s", opp.id)
            result.status = ExecutionStatus.FAILED
            result.error_message = str(e)

        result.execution_time_ms = (asyncio.get_event_loop().time() - start_time) * 1000
        return result

    async def _execute_leg(self, leg: TradeLeg, opp: ArbitrageOpportunity) -> LegExecution:
        result = LegExecution(
            token_id=leg.token_id,
            side=leg.side,
            requested_size=leg.size,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

        try:
            ob = self._cache.get_order_book(leg.token_id)
            if not ob:
                ob = await self._poly_client.get_order_book(leg.token_id)

            if leg.side in (LegSide.BUY_YES, LegSide.BUY_NO):
                worst_price = leg.price * (1 + self._settings.max_slippage_fraction)
                neg_risk = getattr(opp, "neg_risk", False)

                order_result = await self._poly_client.create_and_post_market_order(
                    token_id=leg.token_id,
                    amount=leg.size,
                    side="BUY",
                    worst_price=worst_price,
                    neg_risk=neg_risk,
                )

                if order_result:
                    result.order_id = order_result.get("orderID", "")
                    result.filled_size = float(order_result.get("amount", leg.size))
                    result.avg_price = float(order_result.get("price", leg.price))
                    result.total_cost = result.filled_size * result.avg_price
                else:
                    result.error = "No order result returned"

            else:
                result.error = "Selling not yet supported"

        except Exception as e:
            result.error = str(e)
            logger.error("Leg execution error: %s", e)

        self._order_count += 1
        self._last_order_time = asyncio.get_event_loop().time()
        return result

    async def _rate_limit(self) -> None:
        min_interval = 60.0 / self._settings.max_orders_per_minute
        time_since_last = asyncio.get_event_loop().time() - self._last_order_time

        if time_since_last < min_interval:
            await asyncio.sleep(min_interval - time_since_last)

    async def _reverse_partial(self, result: ExecutionResult) -> None:
        for leg in result.legs_executed:
            if leg.success and leg.filled_size > 0:
                try:
                    if leg.order_id:
                        await self._poly_client.cancel_order(leg.order_id)
                    logger.warning("Partial fill of %.2f on %s needs manual reversal", leg.filled_size, leg.token_id[:12])
                except Exception as e:
                    logger.error("Failed to reverse leg: %s", e)

    async def _dry_run_execute(self, sized: "SizedOpportunity", result: ExecutionResult) -> ExecutionResult:
        logger.info("[DRY RUN] Would execute %s: %d legs, size $%.2f", sized.opportunity.id, len(sized.adjusted_legs), sized.adjusted_size_usd)

        for leg in sized.adjusted_legs:
            result.legs_executed.append(LegExecution(
                token_id=leg.token_id,
                side=leg.side,
                requested_size=leg.size,
                filled_size=leg.size,
                avg_price=leg.price,
                total_cost=leg.size * leg.price,
                order_id=f"dry_run_{leg.token_id[:8]}",
                timestamp=datetime.now(timezone.utc).isoformat(),
            ))

        result.total_cost = sum(leg.total_cost for leg in result.legs_executed)
        result.total_filled = sum(leg.filled_size for leg in result.legs_executed)
        result.status = ExecutionStatus.SUCCESS
        result.execution_time_ms = 0.0

        self._risk_manager.record_trade(sized.opportunity, result.total_filled, result.total_cost)
        return result

    async def cancel_all_orders(self) -> int:
        try:
            result = await self._poly_client.cancel_all_orders()
            count = len(result.get("cancelled", []))
            logger.info("Cancelled %d open orders", count)
            return count
        except Exception as e:
            logger.error("Failed to cancel orders: %s", e)
            return 0

    async def get_open_orders(self) -> list[dict]:
        try:
            return await self._poly_client.get_open_orders()
        except Exception as e:
            logger.error("Failed to get open orders: %s", e)
            return []