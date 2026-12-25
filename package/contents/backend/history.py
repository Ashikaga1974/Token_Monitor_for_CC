"""Derives past 5-hour sessions from stored usage snapshots."""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from .storage import SnapshotRecord, StorageDB

SESSION_WINDOW = timedelta(hours=5)
# Die API liefert denselben Reset-Zeitpunkt mit Sekunden-Jitter (…:59:59 / …:00:00). Echte Fenster
# liegen mindestens 5h auseinander, daher trennt 1h sicher (gleiche Schwelle wie in calculator.py).
SAME_WINDOW_TOLERANCE_SECONDS = 3600.0
# Punktabstand der Verlaufskurve, wie beim 5h-Chart in calculator.py
CHART_BUCKET_SECONDS = 300.0


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _to_percent(ratio: float) -> float:
    return ratio * 100.0


def _round_to_minute(value: datetime) -> datetime:
    return (value + timedelta(seconds=30)).replace(second=0, microsecond=0)


def _build_window_index(resets: List[datetime]) -> Dict[datetime, datetime]:
    """Maps every jittered reset timestamp to one canonical reset per billing window."""
    index: Dict[datetime, datetime] = {}
    canonical: Optional[datetime] = None
    previous: Optional[datetime] = None
    for reset in sorted(set(resets)):
        if previous is None or (reset - previous).total_seconds() > SAME_WINDOW_TOLERANCE_SECONDS:
            canonical = _round_to_minute(reset)
        index[reset] = canonical
        previous = reset
    return index


class _SessionAccumulator:
    """Collects the snapshots of a single 5-hour window in chronological order."""

    def __init__(self, resets_at: datetime):
        self.resets_at = resets_at
        self.starts_at = resets_at - SESSION_WINDOW
        self.peak = 0.0
        self.points: Dict[int, Dict[str, float]] = {}
        self.weekly_windows: set = set()
        self.weekly_first: Optional[float] = None
        self.weekly_last: Optional[float] = None

    def add_usage(self, timestamp: datetime, percent: float) -> None:
        # Laufendes Maximum: Der Statusline-Hook paralleler Sitzungen meldet teils veraltete,
        # zu niedrige Werte. Innerhalb eines Fensters kann der Verbrauch nicht sinken.
        self.peak = max(self.peak, percent)
        elapsed = (timestamp - self.starts_at).total_seconds()
        x = max(0.0, min(1.0, elapsed / SESSION_WINDOW.total_seconds()))
        self.points[int(elapsed // CHART_BUCKET_SECONDS)] = {"x": round(x, 4), "y": round(self.peak, 1)}

    def add_weekly(self, window: datetime, running_percent: float) -> None:
        self.weekly_windows.add(window)
        if self.weekly_first is None:
            self.weekly_first = running_percent
        self.weekly_last = running_percent

    def weekly_delta(self) -> Optional[float]:
        # Bei einem Wochen-Reset mitten in der Sitzung ist die Differenz nicht aussagekräftig
        if len(self.weekly_windows) != 1:
            return None
        return round(self.weekly_last - self.weekly_first, 1)

    def to_dict(self, now: datetime) -> Dict[str, Any]:
        return {
            "start_iso": self.starts_at.isoformat(),
            "resets_at_iso": self.resets_at.isoformat(),
            "is_current": self.resets_at > now,
            "peak_pct": round(self.peak, 1),
            "weekly_delta_pct": self.weekly_delta(),
            "usage": [self.points[key] for key in sorted(self.points)],
        }


def build_session_history(
    records: List[SnapshotRecord], now: Optional[datetime] = None
) -> List[Dict[str, Any]]:
    """
    Groups snapshots into 5-hour sessions, oldest first.

    peak_pct is the highest recorded usage. weekly_delta_pct is the rise of the weekly limit between
    the first and last snapshot of the session, or None if it cannot be determined.
    Usage while no snapshots were recorded is unknown and therefore not included.
    """
    current_time = _as_utc(now or datetime.now(timezone.utc))
    usable = [
        r for r in records
        if r.five_hour_utilization is not None and r.five_hour_resets_at is not None
    ]
    usable.sort(key=lambda r: _as_utc(r.timestamp))

    session_index = _build_window_index([_as_utc(r.five_hour_resets_at) for r in usable])
    weekly_index = _build_window_index(
        [_as_utc(r.seven_day_all_resets_at) for r in usable if r.seven_day_all_resets_at]
    )

    sessions: Dict[datetime, _SessionAccumulator] = {}
    weekly_peaks: Dict[datetime, float] = {}
    for record in usable:
        resets_at = session_index[_as_utc(record.five_hour_resets_at)]
        session = sessions.setdefault(resets_at, _SessionAccumulator(resets_at))
        session.add_usage(_as_utc(record.timestamp), _to_percent(record.five_hour_utilization))

        if record.seven_day_all_utilization is None or record.seven_day_all_resets_at is None:
            continue
        week = weekly_index[_as_utc(record.seven_day_all_resets_at)]
        # Maximum über die ganze Woche, damit ein veralteter Startwert den Anteil nicht aufbläht
        weekly_peaks[week] = max(
            weekly_peaks.get(week, 0.0), _to_percent(record.seven_day_all_utilization)
        )
        session.add_weekly(week, weekly_peaks[week])

    return [sessions[key].to_dict(current_time) for key in sorted(sessions)]


def load_session_history(
    db: Optional[StorageDB] = None, now: Optional[datetime] = None
) -> Dict[str, Any]:
    """Loads all stored snapshots and returns the session history as a JSON-serializable dict."""
    storage = db or StorageDB()
    return {"sessions": build_session_history(storage.get_session_snapshots(), now)}
