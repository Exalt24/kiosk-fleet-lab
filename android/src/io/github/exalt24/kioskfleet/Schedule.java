package io.github.exalt24.kioskfleet;

/** The same rule as server/kiosk_server/schedule.py; both read fixtures/schedule_cases.tsv. */
final class Schedule {
    private Schedule() {}

    static boolean active(long startAt, long endAt, int days, int minuteFrom, int minuteTo, long now, int tzOffsetMin) {
        if (startAt != 0 && now < startAt) return false;
        if (endAt != 0 && now >= endAt) return false;
        long local = now + tzOffsetMin * 60L;
        int day = (int) Math.floorMod(Math.floorDiv(local, 86400L) + 3, 7L); // 1970-01-01 was a Thursday; 0 is Monday
        int minute = (int) (Math.floorMod(local, 86400L) / 60);
        int mask = days == 0 ? 127 : days;
        if (minuteFrom == minuteTo) return (mask & (1 << day)) != 0;
        if (minuteFrom < minuteTo) return (mask & (1 << day)) != 0 && minute >= minuteFrom && minute < minuteTo;
        if (minute >= minuteFrom) return (mask & (1 << day)) != 0;
        if (minute < minuteTo) return (mask & (1 << Math.floorMod(day - 1, 7))) != 0;
        return false;
    }
}
