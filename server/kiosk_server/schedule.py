"""When is a slide allowed to play.

The tablet runs this same rule offline (android/.../Schedule.java); both read
fixtures/schedule_cases.tsv, so the two cannot drift apart.

Fields: start_at and end_at are UTC epoch seconds or 0 for no limit, days is a
bit mask with Monday as 1 and Sunday as 64, minute_from and minute_to are
minutes of the local day. A window with minute_from > minute_to runs past
midnight and belongs to the day it started on. from == to means all day.
"""
from __future__ import annotations

ALL_DAYS = 127


def active(start_at: int, end_at: int, days: int, minute_from: int, minute_to: int,
           now: int, tz_offset_min: int) -> bool:
    if start_at and now < start_at:
        return False
    if end_at and now >= end_at:
        return False
    local = now + tz_offset_min * 60
    day = (local // 86400 + 3) % 7  # 1970-01-01 was a Thursday, so index 0 is Monday
    minute = (local % 86400) // 60
    mask = days if days else ALL_DAYS
    if minute_from == minute_to:
        return bool(mask & (1 << day))
    if minute_from < minute_to:
        return bool(mask & (1 << day)) and minute_from <= minute < minute_to
    if minute >= minute_from:
        return bool(mask & (1 << day))
    if minute < minute_to:
        return bool(mask & (1 << ((day - 1) % 7)))
    return False
