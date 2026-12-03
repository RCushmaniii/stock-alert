"""
Stock price monitoring for StockAlert.

Handles the monitoring loop, threshold checking, and coordination
with the API provider and alert manager.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

from stockalert.core.alert_state import (
    AlertStateStore,
    SymbolState,
    classify_zone,
    new_york_now,
    reminder_due_at,
    trading_week_key,
)

if TYPE_CHECKING:
    from stockalert.api.base import BaseProvider
    from stockalert.core.alert_manager import AlertManager
    from stockalert.core.config import ConfigManager
    from stockalert.utils.market_hours import MarketHours

logger = logging.getLogger(__name__)


@dataclass
class TickerState:
    """State tracking for a monitored ticker."""

    symbol: str
    name: str
    high_threshold: float
    low_threshold: float
    enabled: bool = True
    last_price: float | None = None
    last_alert_time: float | None = None
    consecutive_failures: int = 0
    auto_disabled: bool = False  # True if disabled due to repeated failures


@dataclass
class PendingAlert:
    """A pending alert to be sent in consolidated notification."""

    symbol: str
    name: str
    price: float
    threshold: float
    alert_type: str  # "high" or "low"
    reminder: bool = False  # True for the weekly "still past your line" reminder


@dataclass
class MonitorStats:
    """Statistics for the monitoring session."""

    checks_performed: int = 0
    alerts_sent: int = 0
    api_errors: int = 0
    start_time: float = field(default_factory=time.time)

    @property
    def uptime_seconds(self) -> float:
        """Get monitoring uptime in seconds."""
        return time.time() - self.start_time


class StockMonitor:
    """Monitors stock prices and triggers alerts based on thresholds."""

    MAX_CONSECUTIVE_FAILURES = 5
    SLEEP_CHUNK_SECONDS = 60

    def __init__(
        self,
        config_manager: ConfigManager,
        provider: BaseProvider,
        alert_manager: AlertManager,
        market_hours: MarketHours,
        debug: bool = False,
        alert_state: AlertStateStore | None = None,
    ) -> None:
        """Initialize the stock monitor.

        Args:
            config_manager: Configuration manager instance
            provider: Stock data API provider
            alert_manager: Alert/notification manager
            market_hours: Market hours utility
            debug: If True, skip market hours checks
            alert_state: Crossing and weekly-reminder state. Defaults to an
                in-memory store; the service passes a persisted one.
        """
        self.config_manager = config_manager
        self.provider = provider
        self.alert_manager = alert_manager
        self.market_hours = market_hours
        self.debug = debug
        self.alert_state = alert_state or AlertStateStore()

        self._tickers: dict[str, TickerState] = {}
        self._running = False
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._stats = MonitorStats()

        self._load_tickers()

    def _load_tickers(self) -> None:
        """Load tickers from configuration."""
        self._tickers.clear()
        for ticker_config in self.config_manager.get_enabled_tickers():
            symbol = ticker_config["symbol"].upper()
            self._tickers[symbol] = TickerState(
                symbol=symbol,
                name=ticker_config.get("name", symbol),
                high_threshold=ticker_config["high_threshold"],
                low_threshold=ticker_config["low_threshold"],
                enabled=ticker_config.get("enabled", True),
            )
        logger.info(f"Loaded {len(self._tickers)} tickers for monitoring")

    def reload_tickers(self) -> None:
        """Reload tickers from configuration without stopping monitoring."""
        logger.info("Reloading tickers")
        old_tickers = set(self._tickers.keys())
        self._load_tickers()
        new_tickers = set(self._tickers.keys())

        added = new_tickers - old_tickers
        removed = old_tickers - new_tickers
        if added:
            logger.info(f"Added tickers: {added}")
        if removed:
            logger.info(f"Removed tickers: {removed}")

    def start(self) -> None:
        """Start the monitoring loop in a background thread."""
        if self._running:
            logger.warning("Monitor already running")
            return

        self._running = True
        self._stop_event.clear()
        self._stats = MonitorStats()

        self._thread = threading.Thread(target=self._monitoring_loop, daemon=True)
        self._thread.start()
        logger.info("Stock monitoring started")

    def stop(self) -> None:
        """Stop the monitoring loop."""
        if not self._running:
            return

        logger.info("Stopping stock monitoring")
        self._running = False
        self._stop_event.set()

        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)

    def _monitoring_loop(self) -> None:
        """Main monitoring loop - runs in background thread."""
        while self._running and not self._stop_event.is_set():
            try:
                # Check market hours unless in debug mode
                if not self.debug and not self.market_hours.is_market_open():
                    self._wait_for_market_open()
                    continue

                # Check all tickers
                self._check_all_tickers()

                # Sleep for check interval, waking early for the weekly reminder
                check_interval = self.config_manager.get("settings.check_interval", 60)
                self._interruptible_sleep(self._next_sleep_seconds(check_interval))

            except Exception as e:
                logger.exception(f"Error in monitoring loop: {e}")
                self._stats.api_errors += 1
                self._interruptible_sleep(60)

    def _next_sleep_seconds(
        self, check_interval: float, now: datetime | None = None
    ) -> float:
        """Seconds until the next check: the check interval, or less if the
        weekly reminder falls due before then.

        With a 2-hour interval the first check of the day lands at the open and
        the next one two hours later. Waking at the reminder time keeps the
        reminder at 09:35 New York instead of 11:30.
        """
        ny = new_york_now(now)
        due = reminder_due_at(ny)
        if due is not None and due > ny:
            # A few seconds past the due time so the check is safely after it.
            until_due = (due - ny).total_seconds() + 5
            if until_due < check_interval:
                return until_due
        return check_interval

    def _wait_for_market_open(self) -> None:
        """Wait until market opens."""
        seconds_until_open = self.market_hours.seconds_until_market_open()
        status = self.market_hours.get_market_status_message()
        logger.info(f"Market closed: {status}. Waiting {seconds_until_open // 3600}h")

        # Sleep in chunks to allow for clean shutdown
        self._interruptible_sleep(seconds_until_open)

    def _interruptible_sleep(self, seconds: float) -> None:
        """Sleep for specified duration, checking for stop events."""
        elapsed = 0.0
        while elapsed < seconds and self._running and not self._stop_event.is_set():
            chunk = min(self.SLEEP_CHUNK_SECONDS, seconds - elapsed)
            self._stop_event.wait(timeout=chunk)
            elapsed += chunk

    def _check_all_tickers(self) -> None:
        """Check prices for all enabled tickers and send consolidated alerts."""
        pending_alerts: list[PendingAlert] = []

        for symbol, state in self._tickers.items():
            if not self._running or self._stop_event.is_set():
                break

            if not state.enabled:
                continue

            alert = self._check_ticker(state)
            if alert:
                pending_alerts.append(alert)

        # Send consolidated notification if there are any alerts
        if pending_alerts:
            self._send_consolidated_alerts(pending_alerts)

    def _send_consolidated_alerts(self, alerts: list[PendingAlert]) -> None:
        """Send a single consolidated notification for all alerts.

        Args:
            alerts: List of pending alerts to consolidate
        """
        if not alerts:
            return

        # Update stats
        self._stats.alerts_sent += len(alerts)

        # Update last_alert_time for all alerted tickers
        current_time = time.time()
        for alert in alerts:
            if alert.symbol in self._tickers:
                self._tickers[alert.symbol].last_alert_time = current_time

        # Send consolidated alert
        self.alert_manager.send_consolidated_alert(alerts)

    def _check_ticker(self, state: TickerState) -> PendingAlert | None:
        """Check a single ticker's price against thresholds.

        Returns:
            PendingAlert if threshold crossed, None otherwise
        """
        # Skip if already auto-disabled
        if state.auto_disabled:
            return None

        try:
            price = self.provider.get_price(state.symbol)
            self._stats.checks_performed += 1

            if price is None:
                state.consecutive_failures += 1
                if state.consecutive_failures >= self.MAX_CONSECUTIVE_FAILURES:
                    # Auto-disable the ticker and notify user
                    self._auto_disable_ticker(state)
                return None

            # Reset failure counter on success
            state.consecutive_failures = 0
            state.last_price = price

            logger.debug(f"{state.symbol}: ${price:.2f}")

            # Check thresholds and return alert if crossed
            return self._check_thresholds(state, price)

        except Exception as e:
            logger.exception(f"Error checking {state.symbol}: {e}")
            self._stats.api_errors += 1
            return None

    def _auto_disable_ticker(self, state: TickerState) -> None:
        """Auto-disable a ticker after repeated failures.

        Args:
            state: The ticker state to disable
        """
        state.auto_disabled = True
        state.enabled = False
        state.consecutive_failures = 0

        logger.warning(
            f"[{state.symbol}] Auto-disabled after {self.MAX_CONSECUTIVE_FAILURES} "
            f"consecutive failures. Stock may be delisted or symbol invalid."
        )

        # Update config to persist the disabled state
        try:
            self.config_manager.update_ticker(state.symbol, enabled=False)
        except Exception as e:
            logger.error(f"Failed to persist disabled state for {state.symbol}: {e}")

        # Send notification to user about the auto-disable
        try:
            self.alert_manager.send_system_notification(
                title=f"Ticker Disabled: {state.symbol}",
                message=(
                    f"{state.symbol} ({state.name}) has been automatically disabled "
                    f"after {self.MAX_CONSECUTIVE_FAILURES} consecutive failures to "
                    f"fetch price data.\n\n"
                    f"This may indicate the stock is delisted, halted, or the "
                    f"symbol is invalid. You can re-enable it in Settings if the "
                    f"issue is resolved."
                ),
            )
        except Exception as e:
            logger.error(f"Failed to send auto-disable notification: {e}")

    def _check_thresholds(
        self, state: TickerState, price: float, now: datetime | None = None
    ) -> PendingAlert | None:
        """Decide whether this price produces a crossing alert or a weekly reminder.

        Rules (see ``alert_state``): alert once when the price crosses into a
        band; stay silent while it remains there; re-arm after it moves back
        across the line by the re-arm buffer; and send one reminder a week, at
        09:35 New York on the first trading day, for anything still past its
        line.

        Returns:
            PendingAlert to dispatch, or None.
        """
        symbol = state.symbol
        low, high = state.low_threshold, state.high_threshold
        ny = new_york_now(now)
        week = trading_week_key(ny.date())

        stored = self.alert_state.get(symbol, low, high)
        if stored is None:
            # First sight of this symbol, or its thresholds were edited. Record
            # where the price is without alerting - a stock already past its
            # line when it was added is not a crossing. Counting this week as
            # notified means the first reminder comes next week, not minutes
            # after the user set the line.
            zone = classify_zone(price, low, high, "none")
            self.alert_state.put(symbol, SymbolState(zone, low, high, week))
            if zone != "none":
                logger.info(
                    f"{symbol}: ${price:.2f} already past its {zone} line at baseline "
                    f"- no alert; the weekly reminder covers it"
                )
            return None

        zone = classify_zone(price, low, high, stored.zone)

        if zone != "none" and zone != stored.zone:
            # A crossing. Inside the cooldown, hold the transition uncommitted
            # so it alerts on the first check after the window instead of
            # being lost.
            cooldown = self.config_manager.get("settings.cooldown", 300)
            if (
                state.last_alert_time is not None
                and time.time() - state.last_alert_time < cooldown
            ):
                return None
            # A crossing alert is this week's notice; no reminder on top of it.
            self.alert_state.put(symbol, SymbolState(zone, low, high, week))
            return self._make_alert(state, price, zone, reminder=False)

        # Only remind while the price is actually past the line. Inside the
        # re-arm buffer the band is held, but "still above $200" at $199 would
        # be false.
        actually_past = price >= high if zone == "high" else price <= low
        if zone != "none" and actually_past and stored.reminder_week != week:
            due = reminder_due_at(ny)
            if due is not None and ny >= due:
                self.alert_state.put(symbol, SymbolState(zone, low, high, week))
                return self._make_alert(state, price, zone, reminder=True)

        self.alert_state.put(
            symbol, SymbolState(zone, low, high, stored.reminder_week)
        )
        return None

    def _make_alert(
        self, state: TickerState, price: float, zone: str, reminder: bool
    ) -> PendingAlert:
        """Build and log a PendingAlert for ``zone`` ("high" or "low")."""
        threshold = state.high_threshold if zone == "high" else state.low_threshold
        kind = "REMINDER" if reminder else "ALERT"
        op = ">=" if zone == "high" else "<="
        logger.info(
            f"{state.symbol} {zone.upper()} {kind}: ${price:.2f} {op} ${threshold:.2f}"
        )
        return PendingAlert(
            symbol=state.symbol,
            name=state.name,
            price=price,
            threshold=threshold,
            alert_type=zone,
            reminder=reminder,
        )

    @property
    def is_running(self) -> bool:
        """Check if monitoring is currently active."""
        return self._running

    @property
    def stats(self) -> MonitorStats:
        """Get monitoring statistics."""
        return self._stats

    @property
    def ticker_count(self) -> int:
        """Get number of monitored tickers."""
        return len(self._tickers)

    def get_ticker_state(self, symbol: str) -> TickerState | None:
        """Get state for a specific ticker."""
        return self._tickers.get(symbol.upper())

    def get_all_states(self) -> dict[str, TickerState]:
        """Get state for all tickers."""
        return self._tickers.copy()
