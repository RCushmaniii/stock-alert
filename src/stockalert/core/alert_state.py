"""
Crossing-based alert state, persisted across restarts.

The rule:

* **Crossing.** A stock alerts once when its price crosses INTO its high or low
  band. Sitting past the line is silent: a price parked below its low
  threshold is not news on the second, third and fourth check.
* **Re-arm with a buffer.** The alert re-arms only after the price moves back
  across the line by ``REARM_FRACTION`` (2%). Without the buffer a price
  hovering on the line re-fires every time it ticks across it: the cloud
  monitor's log shows ALB alerting four times on 2026-09-15 at $112.87-$113.00
  against a $113.00 line.
* **Weekly reminder.** If a stock is still past its line at 09:35 New York time
  on the first trading day of the week (Monday, or Tuesday when Monday is a
  market holiday), it gets one "still past your line" reminder. A crossing
  alert earlier the same week counts as that week's notice.

State lives next to config.json so the rule survives restarts and config
reloads. It replaces the once-per-day ledger (``alert_history.json``), which
still re-sent the same alert every trading day while a stock stayed past its
line.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Literal

import pytz

from stockalert.utils.market_hours import is_market_holiday_date

logger = logging.getLogger(__name__)

Zone = Literal["none", "high", "low"]

NEW_YORK = pytz.timezone("America/New_York")

# How far back across the line the price must move before the alert re-arms.
REARM_FRACTION = 0.02

# Reminder time on the first trading day of the week, New York wall clock.
# Five minutes after the open, so it reports a real opening price.
REMINDER_TIME = time(9, 35)


def new_york_now(now: datetime | None = None) -> datetime:
    """``now`` (default: current time) as an aware America/New_York datetime."""
    if now is None:
        return datetime.now(NEW_YORK)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(NEW_YORK)


def trading_week_key(day: date) -> str:
    """ISO week identifier for ``day``, e.g. ``2026-W49``."""
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def first_trading_day_of_week(day: date) -> date | None:
    """First weekday of ``day``'s Monday-Sunday week that is not a market holiday."""
    monday = day - timedelta(days=day.weekday())
    for offset in range(5):
        candidate = monday + timedelta(days=offset)
        if not is_market_holiday_date(candidate):
            return candidate
    return None


def reminder_due_at(now: datetime | None = None) -> datetime | None:
    """This week's reminder moment (aware, New York), or None if the week has no trading day."""
    ny = new_york_now(now)
    first = first_trading_day_of_week(ny.date())
    if first is None:
        return None
    return NEW_YORK.localize(datetime.combine(first, REMINDER_TIME))


def classify_zone(price: float, low: float, high: float, previous: Zone) -> Zone:
    """Band the price falls in, holding the previous band until the re-arm buffer is cleared.

    Args:
        price: Current price.
        low: Low threshold (alert at or below).
        high: High threshold (alert at or above).
        previous: Band recorded on the last check.

    Returns:
        ``"high"``, ``"low"`` or ``"none"``.
    """
    if price >= high:
        return "high"
    if price <= low:
        return "low"
    # Inside the band, but not yet far enough back to re-arm.
    if previous == "high" and price > high * (1 - REARM_FRACTION):
        return "high"
    if previous == "low" and price < low * (1 + REARM_FRACTION):
        return "low"
    return "none"


@dataclass
class SymbolState:
    """Persisted alert state for one symbol.

    ``low``/``high`` record the thresholds the state was computed against.
    When the user edits a threshold the stored state no longer applies and the
    symbol is re-baselined.
    """

    zone: Zone
    low: float
    high: float
    reminder_week: str | None = None


class AlertStateStore:
    """Per-symbol crossing state with JSON persistence.

    ``path`` None keeps the state in memory only, for tests and for any caller
    that must not touch the user's AppData.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._states: dict[str, SymbolState] = self._load()

    def _load(self) -> dict[str, SymbolState]:
        if self._path is None or not self._path.exists():
            return {}
        try:
            with self._path.open(encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("alert state is not a JSON object")
            states: dict[str, SymbolState] = {}
            for symbol, raw in data.items():
                zone = raw.get("zone")
                if zone not in ("none", "high", "low"):
                    raise ValueError(f"bad zone for {symbol}: {zone!r}")
                states[str(symbol)] = SymbolState(
                    zone=zone,
                    low=float(raw["low"]),
                    high=float(raw["high"]),
                    reminder_week=raw.get("reminder_week"),
                )
            return states
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            # Unreadable state must never stop alerts. Every symbol re-baselines
            # silently; the next weekly reminder covers anything already past
            # its line.
            logger.warning(f"Ignoring unreadable alert state {self._path}: {e}")
            return {}

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(
                    {s: asdict(st) for s, st in self._states.items()},
                    f,
                    indent=2,
                    sort_keys=True,
                )
            tmp.replace(self._path)
        except OSError as e:
            logger.error(f"Failed to save alert state {self._path}: {e}")

    def get(self, symbol: str, low: float, high: float) -> SymbolState | None:
        """Stored state for ``symbol``, or None if absent or computed for other thresholds."""
        with self._lock:
            state = self._states.get(symbol)
        if state is None or state.low != low or state.high != high:
            return None
        return state

    def put(self, symbol: str, state: SymbolState) -> None:
        """Store ``state`` for ``symbol`` and persist it if anything changed."""
        with self._lock:
            if self._states.get(symbol) == state:
                return
            self._states[symbol] = state
            self._save()
