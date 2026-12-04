"""When the scraper runs: every INTERVAL minutes, on the clock (07:00, 08:00…), between START_TIME
and END_TIME local time, both included. Used by the scraper (when to run next) and by the dashboard
(which runs should already have happened, to warn when data is late).

A window that crosses midnight (START_TIME 22:00, END_TIME 06:00) works too.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


def parse_hhmm(value: str, name: str) -> time:
    try:
        hours, minutes = value.strip().split(":")
        return time(int(hours), int(minutes))
    except (ValueError, AttributeError):
        raise ValueError(f"{name} must look like 07:00, got {value!r}") from None


class RunWindow:
    def __init__(self, interval_minutes: int = 60, start: str = "00:00", end: str = "23:59",
                 tz: str = "Europe/Zurich"):
        if interval_minutes < 1:
            raise ValueError("SCRAPE_INTERVAL_MINUTES must be at least 1")
        self.interval = timedelta(minutes=interval_minutes)
        self.start = parse_hhmm(start, "START_TIME")
        self.end = parse_hhmm(end, "END_TIME")
        self.tz = ZoneInfo(tz)

    @property
    def always(self) -> bool:
        return self.start == time(0, 0) and self.end == time(23, 59)

    def label(self) -> str:
        return f"{self.start:%H:%M}–{self.end:%H:%M}"

    def _in_window(self, t: time) -> bool:
        if self.start <= self.end:
            return self.start <= t <= self.end
        return t >= self.start or t <= self.end          # crosses midnight

    def contains(self, moment: datetime) -> bool:
        return self._in_window(moment.astimezone(self.tz).time())

    def _slots_of(self, day: date) -> list[datetime]:
        """Run times of one local day: midnight + k × interval, kept if inside the window."""
        slots, t = [], datetime.combine(day, time(0, 0))
        while t.date() == day:
            if self._in_window(t.time()):
                slots.append(t.replace(tzinfo=self.tz))
            t += self.interval
        return slots

    def next_after(self, moment: datetime) -> datetime:
        """First run time strictly after `moment`."""
        day = moment.astimezone(self.tz).date()
        for offset in range(0, 8):
            for slot in self._slots_of(day + timedelta(days=offset)):
                if slot > moment:
                    return slot
        raise RuntimeError("no run time in the next 7 days: check START_TIME / END_TIME")

    def latest_before(self, moment: datetime, count: int = 2) -> list[datetime]:
        """The `count` most recent run times at or before `moment`, newest first."""
        found: list[datetime] = []
        day = moment.astimezone(self.tz).date()
        for offset in range(0, 8):
            for slot in reversed(self._slots_of(day - timedelta(days=offset))):
                if slot <= moment:
                    found.append(slot)
                    if len(found) == count:
                        return found
        return found
