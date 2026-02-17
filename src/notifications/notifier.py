"""Notification handlers for Telegram and email."""

from __future__ import annotations

import logging
import smtplib
from dataclasses import dataclass
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import TYPE_CHECKING, Optional

from src.config.settings import Settings

if TYPE_CHECKING:
    from src.arb_logic.opportunity import ArbitrageOpportunity
    from src.execution.executor import ExecutionResult

logger = logging.getLogger(__name__)


@dataclass
class NotificationMessage:
    """A notification message."""
    title: str
    body: str
    level: str = "info"  # info, warning, error, success


class TelegramNotifier:
    """Sends notifications via Telegram bot."""

    def __init__(self, settings: Settings) -> None:
        self._token = settings.telegram_bot_token
        self._chat_id = settings.telegram_chat_id
        self._enabled = bool(self._token and self._chat_id)

        if self._enabled:
            try:
                from telegram import Bot
                self._bot = Bot(token=self._token)
            except ImportError:
                logger.warning("python-telegram-bot not installed, Telegram disabled")
                self._enabled = False
        else:
            self._bot = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def send(self, message: NotificationMessage) -> bool:
        """Send a notification via Telegram."""
        if not self._enabled:
            return False

        try:
            # Format message with emoji based on level
            emoji = {
                "info": "ℹ️",
                "warning": "⚠️",
                "error": "❌",
                "success": "✅",
            }.get(message.level, "")

            text = f"{emoji} *{message.title}*\n\n{message.body}"

            await self._bot.send_message(
                chat_id=self._chat_id,
                text=text,
                parse_mode="Markdown",
            )
            logger.debug("Sent Telegram notification: %s", message.title)
            return True

        except Exception as e:
            logger.error("Failed to send Telegram notification: %s", e)
            return False

    async def send_opportunity(self, opp: "ArbitrageOpportunity") -> bool:
        """Send notification about a detected opportunity."""
        if not self._enabled:
            return False

        body = (
            f"Type: {opp.arb_type.value}\n"
            f"Edge: {opp.net_edge:.2%}\n"
            f"Expected Profit: ${opp.expected_profit_usd:.2f}\n"
            f"Size: ${opp.recommended_size_usd:.2f}\n"
            f"Market: {opp.market_question[:50]}...\n"
            f"Confidence: {opp.confidence_score:.0%}"
        )

        return await self.send(NotificationMessage(
            title=f"Arbitrage Opportunity {opp.id}",
            body=body,
            level="info",
        ))

    async def send_execution(self, result: "ExecutionResult") -> bool:
        """Send notification about an execution result."""
        if not self._enabled:
            return False

        level = "success" if result.success else "error"
        status_emoji = "✅" if result.success else "❌"

        body = (
            f"Status: {result.status.value}\n"
            f"Cost: ${result.total_cost:.2f}\n"
            f"Filled: {result.total_filled:.2f} shares\n"
            f"Legs: {len(result.legs_executed)}\n"
            f"Time: {result.execution_time_ms:.0f}ms"
        )

        if result.error_message:
            body += f"\nError: {result.error_message}"

        return await self.send(NotificationMessage(
            title=f"{status_emoji} Execution {result.opportunity_id}",
            body=body,
            level=level,
        ))


class EmailNotifier:
    """Sends notifications via email (SMTP)."""

    def __init__(self, settings: Settings) -> None:
        self._host = settings.smtp_host
        self._port = settings.smtp_port
        self._user = settings.smtp_user
        self._password = settings.smtp_password
        self._to_email = settings.notification_email
        self._enabled = bool(
            self._host and self._user and self._password and self._to_email
        )

    @property
    def enabled(self) -> bool:
        return self._enabled

    def send(self, message: NotificationMessage) -> bool:
        """Send a notification via email."""
        if not self._enabled:
            return False

        try:
            msg = MIMEMultipart()
            msg["From"] = self._user
            msg["To"] = self._to_email
            msg["Subject"] = f"[PolyArb] {message.title}"

            body = f"{message.title}\n{'=' * 40}\n\n{message.body}"
            msg.attach(MIMEText(body, "plain"))

            with smtplib.SMTP(self._host, self._port) as server:
                server.starttls()
                server.login(self._user, self._password)
                server.send_message(msg)

            logger.debug("Sent email notification: %s", message.title)
            return True

        except Exception as e:
            logger.error("Failed to send email notification: %s", e)
            return False


class Notifier:
    """Unified notification handler."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._telegram = TelegramNotifier(settings)
        self._email = EmailNotifier(settings)

    @property
    def telegram_enabled(self) -> bool:
        return self._telegram.enabled

    @property
    def email_enabled(self) -> bool:
        return self._email.enabled

    async def notify(self, message: NotificationMessage) -> None:
        """Send notification through all configured channels."""
        # Telegram (async)
        if self._telegram.enabled:
            await self._telegram.send(message)

        # Email (sync)
        if self._email.enabled:
            self._email.send(message)

    async def notify_opportunity(self, opp: "ArbitrageOpportunity") -> None:
        """Notify about a detected opportunity."""
        if self._telegram.enabled:
            await self._telegram.send_opportunity(opp)

    async def notify_execution(self, result: "ExecutionResult") -> None:
        """Notify about an execution result."""
        if self._telegram.enabled:
            await self._telegram.send_execution(result)

    async def notify_error(self, title: str, error: str) -> None:
        """Notify about an error."""
        await self.notify(NotificationMessage(
            title=title,
            body=error,
            level="error",
        ))

    async def notify_warning(self, title: str, message: str) -> None:
        """Send a warning notification."""
        await self.notify(NotificationMessage(
            title=title,
            body=message,
            level="warning",
        ))