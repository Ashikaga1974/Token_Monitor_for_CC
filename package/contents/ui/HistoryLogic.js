.pragma library

var MINUTES_PER_DAY = 1440;

// Mitternacht am Tag "offset" Tage nach date. Über den Date-Konstruktor statt +24h,
// damit Tage mit Zeitumstellung (23h/25h) korrekt bleiben.
function addDays(date, offset) {
    return new Date(date.getFullYear(), date.getMonth(), date.getDate() + offset);
}

// Beginn der Woche, die date enthält. firstDayOfWeek: 0 = Sonntag … 6 = Samstag.
function startOfWeek(date, firstDayOfWeek) {
    var back = (date.getDay() - firstDayOfWeek + 7) % 7;
    return addDays(date, -back);
}

// Wandelt die Backend-Antwort in Objekte mit lokalen Date-Werten um.
function parseSessions(raw) {
    return (raw || []).map(function(s) {
        return {
            start: new Date(s.start_iso),
            end: new Date(s.resets_at_iso),
            isCurrent: s.is_current,
            peak: s.peak_pct,
            weeklyDelta: s.weekly_delta_pct,
            usage: s.usage
        };
    });
}

// Sitzungen, die in [from, to) beginnen.
function sessionsStartingBetween(sessions, from, to) {
    return sessions.filter(function(s) { return s.start >= from && s.start < to; });
}

function averagePeak(sessions) {
    if (sessions.length === 0) return null;
    var sum = sessions.reduce(function(acc, s) { return acc + s.peak; }, 0);
    return sum / sessions.length;
}

function countAtLimit(sessions, limitPercent) {
    return sessions.filter(function(s) { return s.peak >= limitPercent; }).length;
}

function minuteOfDay(date) {
    return date.getHours() * 60 + date.getMinutes();
}

// Teile aller Sitzungen, die auf den Tag ab dayStart fallen. Sitzungen über Mitternacht
// ergeben je Tag einen Teil. x/width sind Anteile des Tages, fill der Anteil des Teils,
// den der über die ganze Sitzung laufende Verbrauchsstreifen einnimmt.
function segmentsForDay(sessions, dayStart) {
    var dayEnd = addDays(dayStart, 1);
    var result = [];
    sessions.forEach(function(s) {
        if (s.end <= dayStart || s.start >= dayEnd) return;
        var from = s.start < dayStart ? dayStart : s.start;
        var to = s.end > dayEnd ? dayEnd : s.end;
        var x0 = minuteOfDay(from) / MINUTES_PER_DAY;
        var x1 = to >= dayEnd ? 1 : minuteOfDay(to) / MINUTES_PER_DAY;
        var total = s.end - s.start;
        var part0 = (from - s.start) / total;
        var part1 = (to - s.start) / total;
        result.push({
            session: s,
            x: x0,
            width: x1 - x0,
            fill: Math.max(0, Math.min(1, (s.peak / 100 - part0) / (part1 - part0))),
            // Beschriftung nur im längeren Teil
            isMain: (part1 - part0) >= 0.5
        });
    });
    return result;
}
