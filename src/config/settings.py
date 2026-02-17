"""Application settings loaded from environment variables and .env file."""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings


class ExecutionMode(str, Enum):
    LIVE = "live"
    DRY_RUN = "dry_run"
    BACKTEST = "backtest"


class Settings(BaseSettings):
    """All bot configuration. Values loaded from .env or environment variables."""

    # -- Wallet --
    private_key: str = Field(..., alias="PRIVATE_KEY")
    wallet_address: str = Field(..., alias="WALLET_ADDRESS")

    # -- Polymarket --
    poly_clob_host: str = "https://clob.polymarket.com"
    poly_gamma_host: str = "https://gamma-api.polymarket.com"
    poly_ws_url: str = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
    poly_chain_id: int = 137
    poly_signature_type: int = 0  # 0 = EOA

    # -- The Odds API --
    odds_api_key: str = Field(..., alias="ODDS_API_KEY")
    odds_api_base: str = "https://api.the-odds-api.com/v4"
    odds_api_regions: str = "us"
    odds_api_markets: str = "h2h,spreads,totals"

    # -- Scan --
    scan_interval_seconds: int = 60
    scan_sports: list[str] = [
        "basketball_nba",
        "americanfootball_nfl",
        "baseball_mlb",
        "icehockey_nhl",
        "soccer_epl",
    ]

    # -- Risk --
    min_edge_threshold: float = 0.01  # 1% minimum edge for arbitrage
    max_wallet_fraction_per_trade: float = 0.10
    max_total_exposure_fraction: float = 0.50
    max_slippage_fraction: float = 0.01
    stop_loss_fraction: float = 0.05
    min_liquidity_usd: float = 500.0
    daily_loss_limit_usd: float = 500.0
    trade_cooldown_seconds: float = 30.0

    # -- Execution --
    execution_mode: ExecutionMode = ExecutionMode.DRY_RUN
    polymarket_fee_bps: int = 200  # 2%
    max_orders_per_minute: int = 55
    order_timeout_seconds: int = 30

    # -- Gas --
    gas_station_url: str = "https://gasstation.polygon.technology/v2"
    max_gas_price_gwei: float = 100.0
    gas_priority_fee_gwei: float = 30.0

    # -- Notifications --
    telegram_bot_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    smtp_host: Optional[str] = None
    smtp_port: int = 587
    smtp_user: Optional[str] = None
    smtp_password: Optional[str] = None
    notification_email: Optional[str] = None

    # -- Logging --
    log_dir: str = "data/logs"
    log_level: str = "INFO"

    # -- Backtesting --
    recording_dir: str = "data/recordings"

    @field_validator("scan_sports", mode="before")
    @classmethod
    def parse_sports_list(cls, v: str | list[str]) -> list[str]:
        if isinstance(v, str):
            return [s.strip() for s in v.split(",") if s.strip()]
        if isinstance(v, list):
            return v
        return []

    @field_validator("wallet_address")
    @classmethod
    def validate_address(cls, v: str) -> str:
        if not v.startswith("0x") or len(v) != 42:
            raise ValueError("wallet_address must be a 42-char hex address starting with 0x")
        return v

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "populate_by_name": True,
    }