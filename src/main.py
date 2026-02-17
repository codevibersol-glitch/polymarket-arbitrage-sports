"""Main entry point for the Polymarket sports arbitrage bot."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from datetime import datetime, timezone
from typing import Optional

from rich.console import Console
from rich.table import Table
from rich.live import Live
from rich.panel import Panel

from src.arb_logic.detector import ArbDetector
from src.arb_logic.opportunity import ArbitrageOpportunity
from src.backtesting.recorder import BacktestEngine, MarketRecorder
from src.config.settings import ExecutionMode, Settings
from src.data_fetch.cache import PriceCache
from src.data_fetch.market_matcher import MarketMatcher
from src.data_fetch.odds_api import OddsAPIClient
from src.data_fetch.polymarket_client import PolymarketClient
from src.data_fetch.polymarket_ws import PolymarketWSManager
from src.execution.executor import Executor
from src.logging_.app_logger import setup_logging
from src.logging_.csv_logger import CSVLogger
from src.notifications.notifier import Notifier
from src.risk.manager import RiskManager

logger = logging.getLogger(__name__)
console = Console()


class ArbitrageBot:
    """Main bot orchestrator."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._cache = PriceCache()
        self._csv_logger = CSVLogger(settings.log_dir)
        self._notifier = Notifier(settings)

        # Initialize components
        self._odds_client = OddsAPIClient(settings)
        self._poly_client = PolymarketClient(settings, self._cache)
        self._ws_manager: Optional[PolymarketWSManager] = None
        self._matcher = MarketMatcher()
        self._detector = ArbDetector(settings, self._cache)
        self._risk_manager = RiskManager(settings, self._cache, self._poly_client)
        self._executor = Executor(settings, self._cache, self._poly_client, self._risk_manager)
        self._recorder = MarketRecorder(settings)

        # State
        self._running = False
        self._scan_count = 0
        self._opportunities_found = 0
        self._trades_executed = 0

    async def start(self) -> None:
        """Initialize and start the bot."""
        console.print(Panel.fit(
            "[bold green]Polymarket Sports Arbitrage Bot[/bold green]\n"
            f"Mode: {self._settings.execution_mode.value}",
            title="Starting",
        ))

        # Initialize clients
        await self._odds_client.initialize()
        await self._poly_client.initialize()

        # Update balance
        await self._risk_manager.update_balance()

        # Setup signal handlers
        self._setup_signals()

        self._running = True

        # Start WebSocket for real-time updates
        await self._start_websocket()

        # Main loop
        await self._main_loop()

    async def _start_websocket(self) -> None:
        """Start WebSocket connection for real-time price updates."""
        # Fetch initial events to get token IDs
        try:
            events = await self._poly_client.fetch_sports_events(limit=50)
            token_ids = []
            for event in events:
                for market in event.markets:
                    for token in market.tokens:
                        if token.token_id:
                            token_ids.append(token.token_id)

            if token_ids:
                self._ws_manager = PolymarketWSManager(self._settings, self._cache)
                await self._ws_manager.start(token_ids[:500])  # Limit to first 500
                logger.info("Started WebSocket for %d tokens", min(len(token_ids), 500))
        except Exception as e:
            logger.warning("Failed to start WebSocket: %s", e)

    def _setup_signals(self) -> None:
        """Setup signal handlers for graceful shutdown."""
        def handler(signum, frame):
            logger.info("Received signal %s, shutting down...", signum)
            self._running = False

        signal.signal(signal.SIGINT, handler)
        signal.signal(signal.SIGTERM, handler)

    async def _main_loop(self) -> None:
        """Main scanning loop."""
        console.print(f"[dim]Starting scan loop (interval: {self._settings.scan_interval_seconds}s)[/dim]")

        while self._running:
            try:
                self._scan_count += 1
                scan_start = datetime.now(timezone.utc)

                # Display scan status
                console.print(f"\n[cyan]Scan #{self._scan_count}[/cyan] at {scan_start.strftime('%H:%M:%S')}")

                # Fetch data
                odds_events = await self._odds_client.fetch_all_sports_odds(
                    self._settings.scan_sports
                )
                poly_events = await self._poly_client.fetch_all_sports_events()

                # Match markets
                matched_pairs = self._matcher.match_events(poly_events, odds_events)

                # Detect opportunities
                opportunities = self._detector.scan_matched_pairs(matched_pairs)

                # Process opportunities
                await self._process_opportunities(opportunities)

                # Display summary
                self._display_summary()

                # Wait for next scan
                await asyncio.sleep(self._settings.scan_interval_seconds)

            except Exception as e:
                logger.exception("Error in scan loop: %s", e)
                await self._notifier.notify_error("Scan Loop Error", str(e))
                await asyncio.sleep(10)  # Brief pause before retry

    async def _process_opportunities(
        self, opportunities: list[ArbitrageOpportunity]
    ) -> None:
        """Process detected opportunities."""
        if not opportunities:
            console.print("[dim]No profitable opportunities found[/dim]")
            return

        self._opportunities_found += len(opportunities)

        # Display opportunities table
        table = Table(title=f"Found {len(opportunities)} Opportunities")
        table.add_column("ID", style="cyan", width=8)
        table.add_column("Type", width=12)
        table.add_column("Edge", justify="right", width=8)
        table.add_column("Profit", justify="right", width=10)
        table.add_column("Market", width=40)

        for opp in opportunities[:10]:  # Show top 10
            table.add_row(
                opp.id,
                opp.arb_type.value,
                f"{opp.net_edge:.2%}",
                f"${opp.expected_profit_usd:.2f}",
                opp.market_question[:40] + "..." if len(opp.market_question) > 40 else opp.market_question,
            )

        console.print(table)

        # Log opportunities
        for opp in opportunities:
            self._csv_logger.log_opportunity(opp)

        # Process each opportunity through risk and execution
        for opp in opportunities:
            # Check with risk manager
            sized = self._risk_manager.check_opportunity(opp)

            if not sized.approved:
                console.print(f"[yellow]Opportunity {opp.id} rejected by risk manager[/yellow]")
                continue

            # Execute
            console.print(f"[green]Executing opportunity {opp.id}...[/green]")
            result = await self._executor.execute(sized)

            # Log execution
            self._csv_logger.log_execution(result)

            # Notify
            await self._notifier.notify_execution(result)

            if result.success:
                self._trades_executed += 1
                console.print(f"[bold green]✓ Trade executed: ${result.total_cost:.2f}[/bold green]")
            else:
                console.print(f"[red]✗ Trade failed: {result.error_message}[/red]")

    def _display_summary(self) -> None:
        """Display bot status summary."""
        risk_summary = self._risk_manager.get_summary()

        summary_table = Table(show_header=False, box=None)
        summary_table.add_column("Key", style="dim")
        summary_table.add_column("Value")

        summary_table.add_row("Scans", str(self._scan_count))
        summary_table.add_row("Opportunities", str(self._opportunities_found))
        summary_table.add_row("Trades", str(self._trades_executed))
        summary_table.add_row("Balance", f"${risk_summary['wallet_balance']:.2f}")
        summary_table.add_row("Exposure", f"${risk_summary['total_exposure']:.2f} ({risk_summary['exposure_fraction']})")
        summary_table.add_row("Daily P&L", f"${risk_summary['daily_pnl']:.2f}")

        console.print(Panel(summary_table, title="Bot Status", border_style="dim"))

    async def stop(self) -> None:
        """Stop the bot gracefully."""
        console.print("[yellow]Stopping bot...[/yellow]")
        self._running = False

        # Stop WebSocket
        if self._ws_manager:
            await self._ws_manager.stop()

        # Close clients
        await self._odds_client.close()
        await self._poly_client.close()

        # Cancel any open orders
        await self._executor.cancel_all_orders()

        console.print("[green]Bot stopped[/green]")


async def run_backtest(settings: Settings, recording_path: str, speed: float = 10.0) -> None:
    """Run backtesting mode."""
    console.print(Panel.fit(
        "[bold blue]Backtesting Mode[/bold blue]\n"
        f"Recording: {recording_path}",
    ))

    engine = BacktestEngine(settings)
    detector = ArbDetector(settings, PriceCache())

    total_opps = 0
    total_profit = 0.0

    async def process_snapshot(snapshot: dict) -> None:
        nonlocal total_opps, total_profit
        # Reconstruct data structures from snapshot
        # For now, just count opportunities
        console.print(f"[dim]Processing snapshot at {snapshot['timestamp']}[/dim]")

    await engine.replay(recording_path, process_snapshot, speed=speed)

    console.print(f"\n[bold]Backtest Complete[/bold]")
    console.print(f"Total opportunities: {total_opps}")
    console.print(f"Total simulated profit: ${total_profit:.2f}")


def main() -> None:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Polymarket Sports Arbitrage Bot"
    )
    parser.add_argument(
        "--mode",
        choices=["dry_run", "live", "backtest"],
        default="dry_run",
        help="Execution mode (default: dry_run)",
    )
    parser.add_argument(
        "--sports",
        type=str,
        default=None,
        help="Comma-separated list of sports to scan",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=None,
        help="Scan interval in seconds",
    )
    parser.add_argument(
        "--backtest",
        type=str,
        default=None,
        help="Path to recording file for backtesting",
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=10.0,
        help="Backtest playback speed (default: 10x)",
    )

    args = parser.parse_args()

    # Load settings
    try:
        settings = Settings()
    except Exception as e:
        console.print(f"[red]Failed to load settings: {e}[/red]")
        console.print("[yellow]Make sure .env file exists with required variables[/yellow]")
        sys.exit(1)

    # Override settings from CLI args
    if args.mode:
        settings.execution_mode = ExecutionMode(args.mode)
    if args.sports:
        settings.scan_sports = [s.strip() for s in args.sports.split(",")]
    if args.interval:
        settings.scan_interval_seconds = args.interval

    # Setup logging
    setup_logging(settings.log_dir, settings.log_level)

    # Run
    if args.backtest or settings.execution_mode == ExecutionMode.BACKTEST:
        if not args.backtest:
            console.print("[red]--backtest path required for backtest mode[/red]")
            sys.exit(1)
        asyncio.run(run_backtest(settings, args.backtest, args.speed))
    else:
        bot = ArbitrageBot(settings)
        try:
            asyncio.run(bot.start())
        except KeyboardInterrupt:
            console.print("\n[yellow]Interrupted[/yellow]")


if __name__ == "__main__":
    main()