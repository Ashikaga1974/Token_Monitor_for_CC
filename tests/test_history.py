"""Unit tests for deriving past 5-hour sessions from snapshots (backend/history.py)."""

from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from backend.history import build_session_history, load_session_history
from backend.server import StatHTTPRequestHandler
from backend.storage import SnapshotRecord, StorageDB

RESET = datetime(2026, 12, 21, 12, 40, tzinfo=timezone.utc)
WEEK_RESET = datetime(2026, 12, 25, 14, 0, tzinfo=timezone.utc)
LATER = RESET + timedelta(days=30)


def snapshot(minutes, five_hour, weekly=None, reset=RESET, week_reset=WEEK_RESET):
    """Snapshot x Minuten nach Beginn des Fensters, das zu `reset` endet."""
    return SnapshotRecord(
        timestamp=reset - timedelta(hours=5) + timedelta(minutes=minutes),
        five_hour_utilization=five_hour,
        five_hour_resets_at=reset,
        seven_day_all_utilization=weekly,
        seven_day_all_resets_at=week_reset,
        seven_day_sonnet_utilization=None,
        seven_day_sonnet_resets_at=None,
    )


class TestBuildSessionHistory(unittest.TestCase):
    def test_empty_records_yield_no_sessions(self):
        self.assertEqual(build_session_history([], LATER), [])

    def test_reset_jitter_stays_one_session_with_full_minute(self):
        a = snapshot(10, 0.10)
        b = snapshot(20, 0.20)
        a.five_hour_resets_at = RESET - timedelta(milliseconds=400)
        sessions = build_session_history([a, b], LATER)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["resets_at_iso"], RESET.isoformat())
        self.assertEqual(sessions[0]["start_iso"], (RESET - timedelta(hours=5)).isoformat())

    def test_adjacent_windows_are_separate_and_sorted(self):
        following = RESET + timedelta(hours=5)
        sessions = build_session_history([snapshot(5, 0.3, reset=following), snapshot(5, 0.9)], LATER)
        self.assertEqual([s["peak_pct"] for s in sessions], [90.0, 30.0])

    def test_stale_low_value_does_not_lower_peak_or_curve(self):
        sessions = build_session_history(
            [snapshot(10, 0.85), snapshot(20, 0.65), snapshot(30, 0.85)], LATER
        )
        self.assertEqual(sessions[0]["peak_pct"], 85.0)
        self.assertEqual([p["y"] for p in sessions[0]["usage"]], [85.0, 85.0, 85.0])

    def test_curve_keeps_last_value_per_bucket_and_ends_at_peak(self):
        sessions = build_session_history(
            [snapshot(0, 0.01), snapshot(2, 0.04), snapshot(150, 0.5)], LATER
        )
        self.assertEqual(sessions[0]["usage"], [{"x": 0.0067, "y": 4.0}, {"x": 0.5, "y": 50.0}])

    def test_weekly_delta(self):
        sessions = build_session_history([snapshot(5, 0.1, 0.40), snapshot(90, 0.6, 0.48)], LATER)
        self.assertEqual(sessions[0]["weekly_delta_pct"], 8.0)

    def test_weekly_delta_ignores_stale_start_value(self):
        earlier = snapshot(5, 0.5, 0.40, reset=RESET - timedelta(hours=6))
        sessions = build_session_history(
            [earlier, snapshot(5, 0.1, 0.30), snapshot(90, 0.6, 0.45)], LATER
        )
        self.assertEqual(sessions[1]["weekly_delta_pct"], 5.0)

    def test_weekly_delta_is_none_on_weekly_reset_or_missing_data(self):
        crossing = [
            snapshot(5, 0.1, 0.90),
            snapshot(90, 0.6, 0.02, week_reset=WEEK_RESET + timedelta(days=7)),
        ]
        self.assertIsNone(build_session_history(crossing, LATER)[0]["weekly_delta_pct"])
        self.assertIsNone(build_session_history([snapshot(5, 0.1)], LATER)[0]["weekly_delta_pct"])

    def test_is_current_only_before_reset(self):
        records = [snapshot(5, 0.1)]
        self.assertTrue(build_session_history(records, RESET - timedelta(minutes=1))[0]["is_current"])
        self.assertFalse(build_session_history(records, RESET)[0]["is_current"])


class TestHistoryStorageAndEndpoint(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = StorageDB(db_path=Path(self.temp_dir.name) / "history.db")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_snapshots_without_reset_are_ignored(self):
        start = datetime.now(timezone.utc)
        reset = start + timedelta(hours=4)
        self.db.insert_snapshot(0.2, reset, 0.1, None, timestamp=start)
        self.db.insert_snapshot(0.9, None, 0.1, None, timestamp=start + timedelta(minutes=5))
        sessions = load_session_history(self.db)["sessions"]
        self.assertEqual([s["peak_pct"] for s in sessions], [20.0])

    def _get(self, path, headers=None):
        handler = StatHTTPRequestHandler.__new__(StatHTTPRequestHandler)
        handler.path = path
        handler.headers = headers or {}
        handler.wfile = io.BytesIO()
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()
        handler.do_GET()
        return handler.send_response.call_args[0][0], json.loads(handler.wfile.getvalue())

    def test_history_endpoint(self):
        with patch("backend.server.load_session_history", return_value={"sessions": []}):
            self.assertEqual(self._get("/history"), (200, {"sessions": []}))

    def test_history_endpoint_reports_errors(self):
        with patch("backend.server.load_session_history", side_effect=OSError("db locked")):
            self.assertEqual(self._get("/history"), (500, {"error": "db locked"}))

    def test_history_endpoint_rejects_browser_origin(self):
        self.assertEqual(self._get("/history", {"Origin": "https://example.com"})[0], 403)


if __name__ == "__main__":
    unittest.main()
