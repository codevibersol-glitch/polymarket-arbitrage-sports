"""CSV logging for opportunities and trade executions."""

from __future__ import annotations

import csv
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.arb_logic.opportunity import ArbitrageOpportunity
    from src.execution.executor import ExecutionResult

logger = logging.getLogger(__name__)

OPPORTUNITY_FIELDS = [
    "timestamp",
    "id",
    "arb_type",
    "event_title",
    "gross_edge",
    "net_edge",
    "expected_profit_usd",
    "recommended_size_usd",
    "num_legs",
    "leg_details",
]

EXECUTION_FIELDS = [
    "timestamp",
    "opportunity_id",
    "status",
    "total_cost",
    "total_filled",
    "num_legs_executed",
    "error_message",
    "gas_used",
]


class CSVLogger:
    """Append-only CSV logger for opportunities and executions."""

    def __init__(self, log_dir: str) -> None:
        self._log_dir = Path(log_dir)
        self._log_dir.mkdir(parents=True, exist_ok=True)

    def _date_str(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _append_row(self, filepath: Path, fieldnames: list[str], row: dict) -> None:
        file_exists = filepath.exists()
        try:
            with open(filepath, "a", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
                if not file_exists:
                    writer.writeheader()
                writer.writerow(row)
        except OSError as e:
            logger.error("Failed to write CSV row to %s: %s", filepath, e)

    def log_opportunity(self, opp: ArbitrageOpportunity) -> None:
        filepath = self._log_dir / f"opportunities_{self._date_str()}.csv"
        leg_details = "; ".join(
            f"{leg.side} {leg.token_id[:12]}... @{leg.price:.4f}"
            for leg in opp.legs
        )
        row = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "id": opp.id,
            "arb_type": opp.arb_type.value,
            "event_title": opp.event_title,
            "gross_edge": f"{opp.gross_edge:.6f}",
            "net_edge": f"{opp.net_edge:.6f}",
            "expected_profit_usd": f"{opp.expected_profit_usd:.4f}",
            "recommended_size_usd": f"{opp.recommended_size_usd:.2f}",
            "num_legs": len(opp.legs),
            "leg_details": leg_details,
        }
        self._append_row(filepath, OPPORTUNITY_FIELDS, row)

    def log_execution(self, result: ExecutionResult) -> None:
        filepath = self._log_dir / f"executions_{self._date_str()}.csv"
        row = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "opportunity_id": result.opportunity_id,
            "status": result.status.value,
            "total_cost": f"{result.total_cost:.4f}",
            "total_filled": f"{result.total_filled:.4f}",
            "num_legs_executed": len(result.legs_executed),
            "error_message": result.error_message or "",
            "gas_used": f"{result.gas_used:.6f}" if result.gas_used else "",
        }
        self._append_row(filepath, EXECUTION_FIELDS, row)
