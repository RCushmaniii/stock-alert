"""
Unit tests for the stock monitor.

Tests the StockMonitor class.
"""

from __future__ import annotations

import time
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from stockalert.core.alert_state import NEW_YORK
from stockalert.core.monitor import StockMonitor, TickerState, MonitorStats


class TestTickerState:
    """Tests for TickerState dataclass."""

    def test_ticker_state_defaults(self) -> None:
        """Should have sensible defaults."""
        state = TickerState(
            symbol="AAPL",
            name="Apple Inc.",
            high_threshold=200.0,
            low_threshold=150.0,
        )

        assert state.enabled is True
        assert state.last_price is None
        assert state.last_alert_time is None
        assert state.consecutive_failures == 0


class TestMonitorStats:
    """Tests for MonitorStats dataclass."""

    def test_stats_defaults(self) -> None:
        """Should have zero defaults."""
        stats = MonitorStats()

        assert stats.checks_performed == 0
        assert stats.alerts_sent == 0
        assert stats.api_errors == 0

    def test_uptime_calculation(self) -> None:
        """Should calculate uptime correctly."""
        stats = MonitorStats()
        time.sleep(0.1)

        assert stats.uptime_seconds >= 0.1


class TestStockMonitor:
    """Tests for StockMonitor class."""

    @pytest.fixture
    def mock_config(self) -> MagicMock:
        """Provide a mocked ConfigManager."""
        config = MagicMock()
        config.get_enabled_tickers.return_value = [
            {
                "symbol": "AAPL",
                "name": "Apple Inc.",
                "high_threshold": 200.0,
                "low_threshold": 150.0,
                "enabled": True,
            },
            {
                "symbol": "MSFT",
                "name": "Microsoft Corp.",
                "high_threshold": 450.0,
                "low_threshold": 350.0,
                "enabled": True,
            },
        ]
        config.get.side_effect = lambda key, default=None: {
            "settings.check_interval": 60,
            "settings.cooldown": 300,
        }.get(key, default)
        return config

    @pytest.fixture
    def mock_provider(self) -> MagicMock:
        """Provide a mocked API provider."""
        provider = MagicMock()
        provider.get_price.return_value = 175.0
        return provider

    @pytest.fixture
    def mock_alert_manager(self) -> MagicMock:
        """Provide a mocked AlertManager."""
        return MagicMock()

    @pytest.fixture
    def mock_market_hours(self) -> MagicMock:
        """Provide a mocked MarketHours."""
        market = MagicMock()
        market.is_market_open.return_value = True
        return market

    @pytest.fixture
    def monitor(
        self,
        mock_config: MagicMock,
        mock_provider: MagicMock,
        mock_alert_manager: MagicMock,
        mock_market_hours: MagicMock,
    ) -> StockMonitor:
        """Provide a StockMonitor with mocked dependencies."""
        return StockMonitor(
            config_manager=mock_config,
            provider=mock_provider,
            alert_manager=mock_alert_manager,
            market_hours=mock_market_hours,
            debug=True,  # Skip market hours checks
        )

    def test_monitor_initialization(self, monitor: StockMonitor) -> None:
        """Should initialize with tickers from config."""
        assert monitor.ticker_count == 2
        assert "AAPL" in monitor._tickers
        assert "MSFT" in monitor._tickers

    def test_start_stop(self, monitor: StockMonitor) -> None:
        """Should start and stop monitoring."""
        monitor.start()
        assert monitor.is_running

        monitor.stop()
        assert not monitor.is_running

    def test_reload_tickers(
        self, monitor: StockMonitor, mock_config: MagicMock
    ) -> None:
        """Should reload tickers from config."""
        # Change config to return different tickers
        mock_config.get_enabled_tickers.return_value = [
            {
                "symbol": "GOOGL",
                "name": "Alphabet Inc.",
                "high_threshold": 180.0,
                "low_threshold": 140.0,
                "enabled": True,
            }
        ]

        monitor.reload_tickers()

        assert monitor.ticker_count == 1
        assert "GOOGL" in monitor._tickers
        assert "AAPL" not in monitor._tickers

    def test_get_ticker_state(self, monitor: StockMonitor) -> None:
        """Should return state for specific ticker."""
        state = monitor.get_ticker_state("AAPL")

        assert state is not None
        assert state.symbol == "AAPL"
        assert state.high_threshold == 200.0

    def test_get_ticker_state_not_found(self, monitor: StockMonitor) -> None:
        """Should return None for unknown ticker."""
        state = monitor.get_ticker_state("UNKNOWN")
        assert state is None

    def test_check_ticker_updates_price(
        self,
        monitor: StockMonitor,
        mock_provider: MagicMock,
    ) -> None:
        """Should update last_price after check."""
        state = monitor._tickers["AAPL"]
        assert state.last_price is None

        monitor._check_ticker(state)

        assert state.last_price == 175.0
        mock_provider.get_price.assert_called_with("AAPL")

    @staticmethod
    def _prime(monitor: StockMonitor, mock_provider: MagicMock, symbol: str = "AAPL") -> None:
        """Baseline a ticker inside its band, the way an earlier sweep would."""
        mock_provider.get_price.return_value = 175.0  # Between 150 and 200
        assert monitor._check_ticker(monitor._tickers[symbol]) is None

    def test_check_ticker_high_alert(
        self,
        monitor: StockMonitor,
        mock_provider: MagicMock,
    ) -> None:
        """Should return a high PendingAlert when price crosses above the threshold.

        _check_ticker RETURNS a PendingAlert; it does not notify. _check_all_tickers
        collects them and _send_consolidated_alerts does the sending, so several
        tickers crossing in one sweep become one notification instead of five.
        """
        self._prime(monitor, mock_provider)
        state = monitor._tickers["AAPL"]
        mock_provider.get_price.return_value = 250.0  # Above 200 threshold

        alert = monitor._check_ticker(state)

        assert alert is not None
        assert alert.alert_type == "high"
        assert alert.symbol == "AAPL"
        assert alert.price == 250.0
        assert alert.reminder is False

    def test_check_ticker_low_alert(
        self,
        monitor: StockMonitor,
        mock_provider: MagicMock,
    ) -> None:
        """Should return a low PendingAlert when price crosses below the threshold."""
        self._prime(monitor, mock_provider)
        state = monitor._tickers["AAPL"]
        mock_provider.get_price.return_value = 100.0  # Below 150 threshold

        alert = monitor._check_ticker(state)

        assert alert is not None
        assert alert.alert_type == "low"
        assert alert.symbol == "AAPL"
        assert alert.price == 100.0

    def test_baseline_never_alerts(
        self,
        monitor: StockMonitor,
        mock_provider: MagicMock,
    ) -> None:
        """A stock already past its line when first seen is not a crossing.

        It stays silent until it actually crosses, or until the weekly
        reminder.
        """
        state = monitor._tickers["AAPL"]
        mock_provider.get_price.return_value = 250.0  # Already above

        assert monitor._check_ticker(state) is None
        assert monitor._check_ticker(state) is None

        # Back inside the band past the buffer, then a real crossing alerts.
        mock_provider.get_price.return_value = 175.0
        assert monitor._check_ticker(state) is None
        mock_provider.get_price.return_value = 250.0
        assert monitor._check_ticker(state) is not None

    def test_check_ticker_no_alert_in_range(
        self,
        monitor: StockMonitor,
        mock_provider: MagicMock,
    ) -> None:
        """Should not alert when price stays in range."""
        self._prime(monitor, mock_provider)
        assert monitor._check_ticker(monitor._tickers["AAPL"]) is None

    def test_parked_price_stays_silent(
        self,
        monitor: StockMonitor,
        mock_provider: MagicMock,
    ) -> None:
        """A price parked past its line alerts once, not on every check.

        The old build re-sent ALB and RTPPF on every 2-hour check (8 WhatsApp
        messages a day on 2026-12-01 and 2026-12-02). After the crossing alert,
        later checks at the same level are silent.
        """
        self._prime(monitor, mock_provider)
        state = monitor._tickers["AAPL"]
        mock_provider.get_price.return_value = 100.0

        alert = monitor._check_ticker(state)
        assert alert is not None
        monitor._send_consolidated_alerts([alert])

        cooldown = monitor.config_manager.get("settings.cooldown", 300)
        state.last_alert_time = time.time() - (cooldown + 1)
        for _ in range(4):
            assert monitor._check_ticker(state) is None

        # The other ticker is unaffected
        self._prime(monitor, mock_provider, "MSFT")
        mock_provider.get_price.return_value = 500.0
        assert monitor._check_ticker(monitor._tickers["MSFT"]) is not None

    def test_hovering_on_the_line_does_not_refire(
        self,
        monitor: StockMonitor,
        mock_provider: MagicMock,
    ) -> None:
        """Ticking back and forth across the line alerts once.

        The cloud monitor's log shows ALB alerting 4 times on 2026-09-15 at
        $112.87-$113.00 against a $113.00 line. The 2% re-arm buffer stops that.
        """
        self._prime(monitor, mock_provider)
        state = monitor._tickers["AAPL"]

        mock_provider.get_price.return_value = 200.5
        assert monitor._check_ticker(state) is not None
        for price in (199.2, 200.1, 198.0, 200.3):  # all inside the $196 buffer
            mock_provider.get_price.return_value = price
            assert monitor._check_ticker(state) is None

        # A real move back (below $196) re-arms; the next crossing alerts.
        mock_provider.get_price.return_value = 190.0
        assert monitor._check_ticker(state) is None
        mock_provider.get_price.return_value = 201.0
        assert monitor._check_ticker(state) is not None

    def test_cooldown_delays_but_does_not_drop_a_crossing(
        self,
        monitor: StockMonitor,
        mock_provider: MagicMock,
    ) -> None:
        """A crossing inside the cooldown window alerts once the window passes.

        last_alert_time is stamped by _send_consolidated_alerts, not by
        _check_ticker, so this sets it the way the real dispatch path would.
        """
        self._prime(monitor, mock_provider)
        state = monitor._tickers["AAPL"]

        mock_provider.get_price.return_value = 250.0
        assert monitor._check_ticker(state) is not None
        state.last_alert_time = time.time()

        # Re-arm, then cross again inside the window: held back.
        mock_provider.get_price.return_value = 175.0
        assert monitor._check_ticker(state) is None
        mock_provider.get_price.return_value = 250.0
        assert monitor._check_ticker(state) is None

        # Window passed and still past the line: the held crossing fires.
        cooldown = monitor.config_manager.get("settings.cooldown", 300)
        state.last_alert_time = time.time() - (cooldown + 1)
        assert monitor._check_ticker(state) is not None

    def test_threshold_edit_rebaselines(
        self,
        monitor: StockMonitor,
        mock_provider: MagicMock,
    ) -> None:
        """Editing a threshold that the price is already past does not alert."""
        self._prime(monitor, mock_provider)
        state = monitor._tickers["AAPL"]
        state.low_threshold = 180.0  # Price 175 is now already below the line

        mock_provider.get_price.return_value = 175.0
        assert monitor._check_ticker(state) is None


    def test_consecutive_failures_tracking(
        self,
        monitor: StockMonitor,
        mock_provider: MagicMock,
    ) -> None:
        """Should track consecutive API failures."""
        mock_provider.get_price.return_value = None  # Simulated failure

        state = monitor._tickers["AAPL"]

        for _ in range(3):
            monitor._check_ticker(state)

        assert state.consecutive_failures == 3

    def test_success_resets_failures(
        self,
        monitor: StockMonitor,
        mock_provider: MagicMock,
    ) -> None:
        """Should reset failure count on success."""
        state = monitor._tickers["AAPL"]
        state.consecutive_failures = 5

        mock_provider.get_price.return_value = 175.0
        monitor._check_ticker(state)

        assert state.consecutive_failures == 0

    def test_stats_tracking(
        self,
        monitor: StockMonitor,
        mock_provider: MagicMock,
    ) -> None:
        """Should track monitoring statistics."""
        state = monitor._tickers["AAPL"]
        monitor._check_ticker(state)

        assert monitor.stats.checks_performed == 1


class TestWeeklyReminder:
    """The Monday 09:35 New York "still past your line" reminder."""

    @pytest.fixture
    def monitor(self) -> StockMonitor:
        config = MagicMock()
        config.get_enabled_tickers.return_value = [
            {"symbol": "ALB", "name": "Albemarle", "high_threshold": 255.0, "low_threshold": 113.0},
        ]
        config.get.side_effect = lambda key, default=None: {
            "settings.check_interval": 7200,
            "settings.cooldown": 300,
        }.get(key, default)
        return StockMonitor(
            config_manager=config,
            provider=MagicMock(),
            alert_manager=MagicMock(),
            market_hours=MagicMock(),
            debug=True,
        )

    @staticmethod
    def ny(month: int, day: int, hour: int, minute: int, year: int = 2026) -> datetime:
        return NEW_YORK.localize(datetime(year, month, day, hour, minute))

    def _crossed_last_week(self, monitor: StockMonitor) -> None:
        """ALB crossed below $113 on Thursday 2026-12-03."""
        state = monitor._tickers["ALB"]
        assert monitor._check_thresholds(state, 120.0, self.ny(12, 3, 9, 30)) is None
        alert = monitor._check_thresholds(state, 83.0, self.ny(12, 3, 11, 30))
        assert alert is not None and not alert.reminder

    def test_reminder_at_0935_on_monday(self, monitor: StockMonitor) -> None:
        self._crossed_last_week(monitor)
        state = monitor._tickers["ALB"]

        # Rest of last week: silent.
        assert monitor._check_thresholds(state, 82.0, self.ny(12, 4, 13, 30)) is None
        # Monday 09:30 at the open: not yet.
        assert monitor._check_thresholds(state, 81.0, self.ny(12, 7, 9, 30)) is None
        # Monday 09:35: one reminder with the current price.
        alert = monitor._check_thresholds(state, 81.5, self.ny(12, 7, 9, 35))
        assert alert is not None
        assert alert.reminder is True
        assert alert.alert_type == "low"
        assert alert.price == 81.5
        assert alert.threshold == 113.0
        # Only once that week.
        assert monitor._check_thresholds(state, 80.0, self.ny(12, 7, 11, 35)) is None
        assert monitor._check_thresholds(state, 80.0, self.ny(12, 9, 11, 35)) is None
        # And again the next Monday.
        assert monitor._check_thresholds(state, 79.0, self.ny(12, 14, 9, 35)).reminder

    def test_missed_monday_catches_up_later_that_week(self, monitor: StockMonitor) -> None:
        """PC asleep Monday morning: the reminder goes out at the next check that week."""
        self._crossed_last_week(monitor)
        alert = monitor._check_thresholds(monitor._tickers["ALB"], 80.0, self.ny(12, 8, 9, 30))
        assert alert is not None and alert.reminder

    def test_no_reminder_when_back_inside_the_band(self, monitor: StockMonitor) -> None:
        self._crossed_last_week(monitor)
        state = monitor._tickers["ALB"]
        assert monitor._check_thresholds(state, 120.0, self.ny(12, 7, 9, 35)) is None

    def test_no_false_still_below_inside_rearm_buffer(self, monitor: StockMonitor) -> None:
        """$113.50 is above a $113 line but inside the buffer: no "still below" message."""
        self._crossed_last_week(monitor)
        state = monitor._tickers["ALB"]
        assert monitor._check_thresholds(state, 113.5, self.ny(12, 7, 9, 35)) is None

    def test_crossing_this_week_replaces_the_reminder(self, monitor: StockMonitor) -> None:
        """A crossing on Tuesday is that week's notice; no "still below" on Wednesday."""
        state = monitor._tickers["ALB"]
        assert monitor._check_thresholds(state, 120.0, self.ny(12, 7, 9, 35)) is None
        assert monitor._check_thresholds(state, 100.0, self.ny(12, 8, 11, 30)) is not None
        assert monitor._check_thresholds(state, 99.0, self.ny(12, 9, 11, 30)) is None

    def test_monday_holiday_moves_reminder_to_tuesday(self, monitor: StockMonitor) -> None:
        """MLK Day 2027-01-18 is a market holiday; the reminder goes out Tuesday 09:35."""
        state = monitor._tickers["ALB"]
        assert monitor._check_thresholds(state, 120.0, self.ny(1, 13, 9, 30, 2027)) is None
        assert monitor._check_thresholds(state, 100.0, self.ny(1, 13, 11, 30, 2027)) is not None
        assert monitor._check_thresholds(state, 99.0, self.ny(1, 19, 9, 30, 2027)) is None
        alert = monitor._check_thresholds(state, 99.0, self.ny(1, 19, 9, 35, 2027))
        assert alert is not None and alert.reminder

    def test_loop_wakes_for_the_reminder(self, monitor: StockMonitor) -> None:
        """With a 2-hour interval, the check after the 09:30 open is at 09:35, not 11:30."""
        sleep = monitor._next_sleep_seconds(7200, self.ny(12, 7, 9, 30))
        assert 300 <= sleep <= 310
        # Any other time: the normal interval.
        assert monitor._next_sleep_seconds(7200, self.ny(12, 7, 11, 30)) == 7200
        assert monitor._next_sleep_seconds(7200, self.ny(12, 8, 9, 30)) == 7200
