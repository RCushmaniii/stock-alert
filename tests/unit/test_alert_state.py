"""Tests for crossing-based alert state and the weekly reminder schedule."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from stockalert.core.alert_manager import AlertManager
from stockalert.core.alert_state import (
    NEW_YORK,
    AlertStateStore,
    SymbolState,
    classify_zone,
    first_trading_day_of_week,
    reminder_due_at,
    trading_week_key,
)
from stockalert.core.monitor import PendingAlert


def ny(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> datetime:
    """Aware New York datetime."""
    return NEW_YORK.localize(datetime(year, month, day, hour, minute))


class TestClassifyZone:
    def test_plain_bands(self) -> None:
        assert classify_zone(250.0, 150.0, 200.0, "none") == "high"
        assert classify_zone(100.0, 150.0, 200.0, "none") == "low"
        assert classify_zone(175.0, 150.0, 200.0, "none") == "none"

    def test_threshold_itself_is_in_the_band(self) -> None:
        assert classify_zone(200.0, 150.0, 200.0, "none") == "high"
        assert classify_zone(150.0, 150.0, 200.0, "none") == "low"

    def test_hovering_on_the_line_holds_the_band(self) -> None:
        """ALB at $113.00 line ticking between $112.87 and $113.05 must not re-arm."""
        assert classify_zone(113.05, 113.0, 255.0, "low") == "low"
        assert classify_zone(199.0, 150.0, 200.0, "high") == "high"

    def test_rearms_past_the_buffer(self) -> None:
        # 2% of $113 -> re-arm above $115.26
        assert classify_zone(115.30, 113.0, 255.0, "low") == "none"
        # 2% of $200 -> re-arm below $196
        assert classify_zone(195.0, 150.0, 200.0, "high") == "none"

    def test_jump_from_high_to_low(self) -> None:
        assert classify_zone(100.0, 150.0, 200.0, "high") == "low"


class TestReminderSchedule:
    def test_first_trading_day_is_monday(self) -> None:
        assert first_trading_day_of_week(date(2026, 12, 9)) == date(2026, 12, 7)

    def test_monday_holiday_moves_to_tuesday(self) -> None:
        # MLK Day 2027-01-18 is a Monday market holiday.
        assert first_trading_day_of_week(date(2027, 1, 20)) == date(2027, 1, 19)

    def test_due_at_0935_new_york(self) -> None:
        due = reminder_due_at(ny(2026, 12, 9))
        assert due == ny(2026, 12, 7, 9, 35)

    def test_due_tracks_new_york_across_dst(self) -> None:
        """09:35 New York is 14:35 UTC in winter and 13:35 UTC in summer."""
        winter = reminder_due_at(ny(2026, 12, 9))
        summer = reminder_due_at(ny(2026, 7, 8))
        assert winter is not None and summer is not None
        assert winter.utcoffset().total_seconds() == -5 * 3600
        assert summer.utcoffset().total_seconds() == -4 * 3600
        assert (winter.hour, winter.minute) == (summer.hour, summer.minute) == (9, 35)

    def test_naive_now_rejected(self) -> None:
        with pytest.raises(ValueError):
            reminder_due_at(datetime(2026, 12, 7, 9, 35))

    def test_week_key(self) -> None:
        assert trading_week_key(date(2026, 12, 7)) == "2026-W50"
        assert trading_week_key(date(2026, 12, 13)) == "2026-W50"


class TestAlertStateStore:
    def test_thresholds_must_match(self) -> None:
        store = AlertStateStore()
        store.put("ALB", SymbolState("low", 113.0, 255.0, "2026-W49"))
        assert store.get("ALB", 113.0, 255.0) is not None
        # User edited the low threshold -> stored state no longer applies.
        assert store.get("ALB", 90.0, 255.0) is None

    def test_persists_across_instances(self, tmp_path: Path) -> None:
        path = tmp_path / "alert_state.json"
        AlertStateStore(path).put("ALB", SymbolState("low", 113.0, 255.0, "2026-W49"))
        loaded = AlertStateStore(path).get("ALB", 113.0, 255.0)
        assert loaded == SymbolState("low", 113.0, 255.0, "2026-W49")

    def test_unreadable_file_starts_empty(self, tmp_path: Path) -> None:
        path = tmp_path / "alert_state.json"
        path.write_text("{not json", encoding="utf-8")
        assert AlertStateStore(path).get("ALB", 113.0, 255.0) is None

    def test_old_daily_ledger_format_is_ignored(self, tmp_path: Path) -> None:
        """The retired alert_history.json shape ({symbol: date}) must not crash."""
        path = tmp_path / "alert_state.json"
        path.write_text('{"ALB": "2026-09-24"}', encoding="utf-8")
        assert AlertStateStore(path).get("ALB", 113.0, 255.0) is None


class TestReminderWhatsAppWording:
    """The reminder reuses the approved stock_price_alert template.

    Template body: "...{{1}} is now trading at ${{2}} per share, which is {{3}}
    the alert threshold of ${{4}}..." - {{3}} carries "still below".
    """

    def test_crossing_vars(self) -> None:
        alert = PendingAlert("ALB", "Albemarle", 108.97, 113.0, "low")
        assert AlertManager._whatsapp_alert_vars(alert) == {
            "1": "ALB", "2": "108.97", "3": "below", "4": "113.00",
        }

    def test_reminder_vars(self) -> None:
        alert = PendingAlert("ALB", "Albemarle", 71.4, 75.0, "low", reminder=True)
        assert AlertManager._whatsapp_alert_vars(alert)["3"] == "still below"
        alert = PendingAlert("CRWD", "CrowdStrike", 280.0, 270.0, "high", reminder=True)
        assert AlertManager._whatsapp_alert_vars(alert)["3"] == "still above"
