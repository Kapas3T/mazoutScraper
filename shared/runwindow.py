"""When the scraper runs: every INTERVAL minutes, on the clock (07:00, 08:00…), between START_TIME
and END_TIME local time, both included, and only Monday to Friday with ONLY_INCLUDE_WORKDAYS. Used by
the scraper (when to run next) and by the dashboard (which runs should already have happened, to warn
when data is late; which stretches without data are just the scraper resting, not an outage).

A window that crosses midnight (START_TIME 22:00, END_TIME 06:00) works too. With workdays only, a
run belongs to the calendar day it falls on: Friday 23:00 runs, Saturday 02:00 doesn't.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


def parse_hhmm(value: str, name: str) -> time:
    try:
        hours, minutes = value.strip().split(":")
        return time(int(hours), int(minutes))
    except (ValueError, AttributeError):
        raise ValueError(f"{name} must look like 07:00, got {value!r}") from None


class RunWindow:
    def __init__(self, interval_minutes: int = 60, start: str = "00:00", end: str = "23:59",
                 tz: str = "Europe/Zurich", workdays_only: bool = False):
        if interval_minutes < 1:
            raise ValueError("SCRAPE_INTERVAL_MINUTES must be at least 1")
        self.interval = timedelta(minutes=interval_minutes)
        self.start = parse_hhmm(start, "START_TIME")
        self.end = parse_hhmm(end, "END_TIME")
        self.tz = ZoneInfo(tz)
        self.workdays_only = workdays_only

    @property
    def always(self) -> bool:
        return self.start == time(0, 0) and self.end == time(23, 59)

    def label(self) -> str:
        return f"{self.start:%H:%M}–{self.end:%H:%M}" + (" Mon–Fri" if self.workdays_only else "")

    def runs_on(self, day: date) -> bool:
        return not self.workdays_only or day.weekday() < 5

    def _in_window(self, t: time) -> bool:
        if self.start <= self.end:
            return self.start <= t <= self.end
        return t >= self.start or t <= self.end          # crosses midnight

    def contains(self, moment: datetime) -> bool:
        local = moment.astimezone(self.tz)
        return self.runs_on(local.date()) and self._in_window(local.time())

    def _slots_of(self, day: date) -> list[datetime]:
        """Run times of one local day: midnight + k × interval, kept if inside the window."""
        if not self.runs_on(day):
            return []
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

    def _spans_of(self, day: date) -> list[tuple[datetime, datetime]]:
        """The stretches of one local day inside the window (two when it crosses midnight)."""
        if not self.runs_on(day):
            return []
        at = lambda d, t: datetime.combine(d, t, tzinfo=self.tz).astimezone(timezone.utc)
        if self.start <= self.end:
            return [(at(day, self.start), at(day, self.end))]
        return [(at(day, time(0, 0)), at(day, self.end)),
                (at(day, self.start), at(day + timedelta(days=1), time(0, 0)))]

    def _runs_of(self, day: date) -> list[tuple[datetime, datetime]]:
        """First and last run time (UTC) of each unbroken series of runs on one local day: two when the
        window crosses midnight. The same run times as _slots_of, without listing every one."""
        if not self.runs_on(day):
            return []
        step = int(self.interval.total_seconds()) // 60
        lo, hi = self.start.hour * 60 + self.start.minute, self.end.hour * 60 + self.end.minute
        spans = [(lo, hi)] if lo <= hi else [(0, hi), (lo, 24 * 60 - 1)]
        at = lambda m: ((datetime.combine(day, time(0, 0)) + timedelta(minutes=m))
                        .replace(tzinfo=self.tz).astimezone(timezone.utc))
        firsts_lasts = ((-(-a // step) * step, b // step * step) for a, b in spans)
        return [(at(first), at(last)) for first, last in firsts_lasts if first <= last]

    def rests_between(self, a: datetime, b: datetime) -> list[tuple[datetime, datetime]]:
        """The scraper's rests (nights, weekends) that overlap the time from `a` to `b`, oldest first, each
        as (last run before it, first run after it): two runs more than one interval apart. Empty when it
        runs around the clock."""
        first_day = a.astimezone(self.tz).date() - timedelta(days=7)
        days = (b.astimezone(self.tz).date() - first_day).days + 8
        runs = [run for n in range(days) for run in self._runs_of(first_day + timedelta(days=n))]
        return [(last, nxt) for (_, last), (nxt, _) in zip(runs, runs[1:])
                if nxt - last > self.interval and last < b and nxt > a]

    def active_between(self, a: datetime, b: datetime) -> timedelta:
        """How much of the time from `a` to `b` lies inside the window: the time during which runs were
        expected. Nights outside the window (and weekends, with workdays only) count for nothing."""
        a, b = a.astimezone(timezone.utc), b.astimezone(timezone.utc)   # UTC: correct across DST changes
        total, day, last = timedelta(), a.astimezone(self.tz).date(), b.astimezone(self.tz).date()
        while day <= last:
            for lo, hi in self._spans_of(day):
                lo, hi = max(lo, a), min(hi, b)
                if hi > lo:
                    total += hi - lo
            day += timedelta(days=1)
        return total
