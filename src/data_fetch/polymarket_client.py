"""Polymarket REST client wrapping py-clob-client SDK and Gamma API."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

import aiohttp
from web3 import Web3

from src.config.settings import Settings
from src.config.constants import USDC_E, POLYGON_CHAIN_ID
from src.data_fetch.cache import OrderBookSnapshot, PriceCache
from src.utils.retry import async_retry

logger = logging.getLogger(__name__)

# Optional import - py-clob-client requires Python >=3.9.10
try:
    from py_clob_client.client import ClobClient
    from py_clob_client.clob_types import ApiCreds, OrderArgs, MarketOrderArgs
    from py_clob_client.constants import POLYGON
    from py_clob_client.order_builder.constants import BUY, SELL
    HAS_CLOB_CLIENT = True
except ImportError:
    ClobClient = None
    ApiCreds = None
    OrderArgs = None
    MarketOrderArgs = None
    POLYGON = 137
    BUY = "BUY"
    SELL = "SELL"
    HAS_CLOB_CLIENT = False


@dataclass
class PolymarketToken:
    """One side (YES or NO) of a binary market."""
    token_id: str
    outcome: str
    price: float
    winner: Optional[bool] = None


@dataclass
class PolymarketMarket:
    """A binary market from Polymarket."""
    condition_id: str
    question: str
    slug: str
    tokens: list[PolymarketToken]
    end_date: str
    active: bool
    closed: bool
    liquidity: float
    volume: float
    neg_risk: bool
    event_slug: str = ""
    event_title: str = ""
    category: str = ""


@dataclass
class PolymarketEvent:
    """A multi-market event (e.g., 'NBA Champion 2025')."""
    event_id: str
    title: str
    slug: str
    markets: list[PolymarketMarket] = field(default_factory=list)
    active: bool = True
    category: str = ""
    neg_risk: bool = False


# ERC20 ABI for balanceOf
ERC20_ABI = [
    {
        "constant": True,
        "inputs": [{"name": "_owner", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"name": "balance", "type": "uint256"}],
        "type": "function",
    },
    {
        "constant": True,
        "inputs": [],
        "name": "decimals",
        "outputs": [{"name": "", "type": "uint8"}],
        "type": "function",
    },
]


class PolymarketClient:
    """Unified async interface for Polymarket CLOB + Gamma APIs."""

    def __init__(self, settings: Settings, cache: PriceCache) -> None:
        self._settings = settings
        self._cache = cache
        self._clob = None
        self._session: Optional[aiohttp.ClientSession] = None
        self._api_creds = None
        self._w3: Optional[Web3] = None

    async def initialize(self) -> None:
        """Set up CLOB client with API credentials and HTTP session."""
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))

        # Initialize Web3 for balance queries (fallback when py-clob-client unavailable)
        try:
            self._w3 = Web3(Web3.HTTPProvider("https://polygon-rpc.com"))
            if self._w3.is_connected():
                logger.info("Web3 connected to Polygon for balance queries")
            else:
                logger.warning("Web3 failed to connect to Polygon")
                self._w3 = None
        except Exception as e:
            logger.warning("Failed to initialize Web3: %s", e)
            self._w3 = None

        if HAS_CLOB_CLIENT and ClobClient is not None:
            loop = asyncio.get_event_loop()
            try:
                self._clob = ClobClient(
                    host=self._settings.poly_clob_host,
                    key=self._settings.private_key,
                    chain_id=POLYGON,
                    signature_type=self._settings.poly_signature_type,
                )
                self._api_creds = await loop.run_in_executor(
                    None, self._clob.create_or_derive_api_creds
                )
                self._clob.set_api_creds(self._api_creds)
                logger.info("Polymarket CLOB client initialized for %s", self._settings.wallet_address)
            except Exception as e:
                logger.warning("Failed to initialize CLOB client: %s. Order placement disabled.", e)
                self._clob = None
        else:
            logger.warning("py-clob-client not installed. Order placement disabled.")

        logger.info("Polymarket client initialized (Gamma API only mode)")

    @property
    def api_creds(self):
        return self._api_creds

    @property
    def clob(self):
        if self._clob is None:
            raise RuntimeError("CLOB client not available. Install py-clob-client with Python >=3.9.10")
        return self._clob

    @async_retry(max_retries=3, exceptions=(aiohttp.ClientError, asyncio.TimeoutError))
    async def fetch_sports_events(
        self, active: bool = True, limit: int = 100, offset: int = 0
    ) -> list[PolymarketEvent]:
        """Fetch sports events from Gamma API."""
        cached = self._cache.get_events(f"sports_events:{offset}")
        if cached is not None:
            return cached

        url = f"{self._settings.poly_gamma_host}/events"
        params = {
            "tag": "sports",
            "active": str(active).lower(),
            "limit": limit,
            "offset": offset,
            "order": "liquidity",
            "ascending": "false",
        }

        async with self._session.get(url, params=params) as resp:
            resp.raise_for_status()
            data = await resp.json()

        events = []
        for ev in data:
            markets = []
            for mkt in ev.get("markets", []):
                tokens = []
                for tok in mkt.get("clobTokenIds", "").split(","):
                    tok = tok.strip()
                    if tok:
                        tokens.append(PolymarketToken(token_id=tok, outcome="", price=0.0))

                outcome_prices = mkt.get("outcomePrices", "")
                if outcome_prices and tokens:
                    try:
                        prices = [float(p) for p in outcome_prices.strip("[]").split(",")]
                        outcomes = mkt.get("outcomes", "")
                        if isinstance(outcomes, str):
                            outcomes = [o.strip().strip('"') for o in outcomes.strip("[]").split(",")]
                        for i, tok in enumerate(tokens):
                            if i < len(prices):
                                tok.price = prices[i]
                            if i < len(outcomes):
                                tok.outcome = outcomes[i]
                    except (ValueError, IndexError):
                        pass

                market = PolymarketMarket(
                    condition_id=mkt.get("conditionId", ""),
                    question=mkt.get("question", ""),
                    slug=mkt.get("slug", ""),
                    tokens=tokens,
                    end_date=mkt.get("endDate", ""),
                    active=mkt.get("active", False),
                    closed=mkt.get("closed", False),
                    liquidity=float(mkt.get("liquidity", 0)),
                    volume=float(mkt.get("volume", 0)),
                    neg_risk=ev.get("negRisk", False),
                    event_slug=ev.get("slug", ""),
                    event_title=ev.get("title", ""),
                    category=ev.get("category", ""),
                )
                markets.append(market)

            event = PolymarketEvent(
                event_id=str(ev.get("id", "")),
                title=ev.get("title", ""),
                slug=ev.get("slug", ""),
                markets=markets,
                active=ev.get("active", False),
                category=ev.get("category", ""),
                neg_risk=ev.get("negRisk", False),
            )
            events.append(event)

        self._cache.set_events(f"sports_events:{offset}", events, ttl=300)
        logger.info("Fetched %d sports events from Gamma API", len(events))
        return events

    async def fetch_all_sports_events(self) -> list[PolymarketEvent]:
        """Fetch all sports events with pagination."""
        all_events: list[PolymarketEvent] = []
        offset = 0
        limit = 100
        while True:
            batch = await self.fetch_sports_events(limit=limit, offset=offset)
            if not batch:
                break
            all_events.extend(batch)
            if len(batch) < limit:
                break
            offset += limit
        return all_events

    @async_retry(max_retries=2, exceptions=(Exception,))
    async def get_order_book(self, token_id: str) -> OrderBookSnapshot:
        """Fetch order book for a token, with caching."""
        cached = self._cache.get_order_book(token_id)
        if cached is not None:
            return cached

        if self._clob is None:
            # Return empty order book if CLOB not available
            return OrderBookSnapshot(token_id=token_id, bids=[], asks=[])

        loop = asyncio.get_event_loop()
        ob = await loop.run_in_executor(None, self._clob.get_order_book, token_id)

        snapshot = OrderBookSnapshot(
            token_id=token_id,
            bids=[{"price": str(b.price), "size": str(b.size)} for b in ob.bids],
            asks=[{"price": str(a.price), "size": str(a.size)} for a in ob.asks],
        )
        self._cache.set_order_book(token_id, snapshot)
        return snapshot

    async def get_order_books_batch(self, token_ids: list[str]) -> dict[str, OrderBookSnapshot]:
        """Fetch order books for multiple tokens concurrently."""
        tasks = [self.get_order_book(tid) for tid in token_ids]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        books: dict[str, OrderBookSnapshot] = {}
        for tid, result in zip(token_ids, results):
            if isinstance(result, OrderBookSnapshot):
                books[tid] = result
            else:
                logger.warning("Failed to fetch order book for %s: %s", tid, result)
        return books

    async def create_and_post_limit_order(
        self, token_id: str, price: float, size: float, side: str,
        tick_size: str = "0.01", neg_risk: bool = False
    ) -> dict:
        """Create and post a GTC limit order."""
        if self._clob is None or OrderArgs is None:
            raise RuntimeError("CLOB client not available for order placement")

        loop = asyncio.get_event_loop()
        order_args = OrderArgs(
            token_id=token_id, price=price, size=size,
            side=BUY if side.upper() == "BUY" else SELL,
        )
        signed = await loop.run_in_executor(None, lambda: self._clob.create_order(order_args))
        resp = await loop.run_in_executor(None, lambda: self._clob.post_order(signed, "GTC"))
        logger.info("Posted limit order: %s %s @ %.4f x %.2f", side, token_id[:12], price, size)
        return resp

    async def create_and_post_market_order(
        self, token_id: str, amount: float, side: str,
        worst_price: Optional[float] = None, tick_size: str = "0.01", neg_risk: bool = False
    ) -> dict:
        """Create and post a FOK market order."""
        if self._clob is None or MarketOrderArgs is None:
            raise RuntimeError("CLOB client not available for order placement")

        loop = asyncio.get_event_loop()
        order_args = MarketOrderArgs(
            token_id=token_id, amount=amount,
            side=BUY if side.upper() == "BUY" else SELL,
        )
        if worst_price is not None:
            order_args.worst_price = worst_price

        signed = await loop.run_in_executor(None, lambda: self._clob.create_market_order(order_args))
        resp = await loop.run_in_executor(None, lambda: self._clob.post_order(signed, "FOK"))
        logger.info("Posted market order: %s %s amount=%.2f", side, token_id[:12], amount)
        return resp

    async def cancel_order(self, order_id: str) -> dict:
        if self._clob is None:
            raise RuntimeError("CLOB client not available")
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: self._clob.cancel(order_id))

    async def cancel_all_orders(self) -> dict:
        if self._clob is None:
            return {"cancelled": []}
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._clob.cancel_all)

    async def get_open_orders(self) -> list[dict]:
        if self._clob is None:
            return []
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._clob.get_orders)

    async def get_balance_allowance(self, asset_type: str = "USDC") -> dict:
        """Fetch USDC.e balance from Polygon via Web3 (fallback when py-clob-client unavailable)."""
        # Try py-clob-client first
        if self._clob is not None:
            loop = asyncio.get_event_loop()
            try:
                return await loop.run_in_executor(
                    None, lambda: self._clob.get_balance_allowance(params={"asset_type": asset_type})
                )
            except Exception as e:
                logger.warning("CLOB balance query failed: %s, falling back to Web3", e)

        # Web3 fallback for USDC.e balance
        if self._w3 is None:
            logger.warning("Web3 not available for balance query")
            return {"balance": 0}

        try:
            usdc_contract = self._w3.eth.contract(
                address=Web3.to_checksum_address(USDC_E),
                abi=ERC20_ABI,
            )
            balance_raw = usdc_contract.functions.balanceOf(
                Web3.to_checksum_address(self._settings.wallet_address)
            ).call()
            decimals = usdc_contract.functions.decimals().call()
            balance = balance_raw / (10 ** decimals)
            logger.info("Web3 balance query: %.2f USDC.e", balance)
            return {"balance": balance}
        except Exception as e:
            logger.warning("Web3 balance query failed: %s", e)
            return {"balance": 0}

    async def close(self) -> None:
        if self._session:
            await self._session.close()
            self._session = None
        logger.info("Polymarket client closed")