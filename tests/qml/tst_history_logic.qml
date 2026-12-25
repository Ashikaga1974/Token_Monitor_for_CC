import QtQuick
import QtTest
import "../../package/contents/ui/HistoryLogic.js" as Logic

TestCase {
    name: "HistoryLogic"

    function session(start, peak) {
        return { start: start, end: new Date(start.getTime() + 5 * 3600 * 1000), peak: peak };
    }

    function test_startOfWeek_respects_first_day() {
        var friday = new Date(2026, 11, 25, 9, 30);
        compare(Logic.startOfWeek(friday, 1), new Date(2026, 11, 21));
        compare(Logic.startOfWeek(friday, 0), new Date(2026, 11, 20));
        compare(Logic.startOfWeek(new Date(2026, 11, 27), 1), new Date(2026, 11, 21));
    }

    // In Zeitzonen mit Sommerzeit liegt am 25.10.2026 ein 25h-Tag
    function test_addDays_stays_at_midnight_across_dst() {
        var day = Logic.addDays(new Date(2026, 9, 24), 2);
        compare(day, new Date(2026, 9, 26));
        compare(day.getHours(), 0);
    }

    function test_segment_within_one_day() {
        var parts = Logic.segmentsForDay([session(new Date(2026, 11, 21, 6, 0), 40)], new Date(2026, 11, 21));
        compare(parts.length, 1);
        fuzzyCompare(parts[0].x, 0.25, 0.0001);
        fuzzyCompare(parts[0].width, 5 / 24, 0.0001);
        fuzzyCompare(parts[0].fill, 0.4, 0.0001);
        verify(parts[0].isMain);
    }

    function test_segment_across_midnight() {
        var list = [session(new Date(2026, 11, 21, 22, 0), 70)];
        var first = Logic.segmentsForDay(list, new Date(2026, 11, 21))[0];
        var second = Logic.segmentsForDay(list, new Date(2026, 11, 22))[0];
        fuzzyCompare(first.width, 2 / 24, 0.0001);
        compare(first.fill, 1);
        verify(!first.isMain);
        compare(second.x, 0);
        fuzzyCompare(second.width, 3 / 24, 0.0001);
        fuzzyCompare(second.fill, 0.5, 0.0001);
        verify(second.isMain);
    }

    function test_session_ending_at_midnight_has_no_second_segment() {
        var list = [session(new Date(2026, 11, 21, 19, 0), 70)];
        fuzzyCompare(Logic.segmentsForDay(list, new Date(2026, 11, 21))[0].width, 5 / 24, 0.0001);
        compare(Logic.segmentsForDay(list, new Date(2026, 11, 22)).length, 0);
    }

    function test_key_figures() {
        var list = [session(new Date(2026, 11, 21, 6, 0), 95), session(new Date(2026, 11, 22, 6, 0), 45)];
        compare(Logic.averagePeak(list), 70);
        compare(Logic.averagePeak([]), null);
        compare(Logic.countAtLimit(list, 95), 1);
        compare(Logic.sessionsStartingBetween(list, new Date(2026, 11, 22), new Date(2026, 11, 23)).length, 1);
    }

    function test_parseSessions() {
        var parsed = Logic.parseSessions([{ start_iso: "2026-12-21T07:40:00+00:00", resets_at_iso: "2026-12-21T12:40:00+00:00",
            is_current: false, peak_pct: 7, weekly_delta_pct: null, usage: [] }]);
        compare(parsed[0].start.getTime(), Date.UTC(2026, 11, 21, 7, 40));
        compare(parsed[0].weeklyDelta, null);
        compare(Logic.parseSessions(undefined).length, 0);
    }
}
