"""Tests for CLI collection and hook installation."""

import io
import json
import sys
import unittest
from unittest.mock import patch

import urllib.error

from backend.cli import collect_from_stdin, format_model_display_name, get_current_model, describe_fetch_error
from backend.storage import StorageDB, SnapshotRecord
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile


class TestCliHook(unittest.TestCase):
    def setUp(self):
        self.storage_patcher = patch("backend.cli.StorageDB")
        self.mock_storage = self.storage_patcher.start()

    def tearDown(self):
        self.storage_patcher.stop()

    def test_collect_from_stdin_passthrough(self):
        sample_json = json.dumps({
            "workspace": {"current_dir": "/tmp"},
            "rate_limits": {
                "five_hour": {"used_percentage": 25.0, "resets_at": 1792159200}
            }
        })
        
        # Test that stdin is passed through to stdout when passthrough=True
        with patch("sys.stdin", io.StringIO(sample_json)), patch("sys.stdout", new_callable=io.StringIO) as mock_stdout:
            res = collect_from_stdin(passthrough=True)
            self.assertEqual(res, {"status": "collected"})
            self.assertEqual(mock_stdout.getvalue(), sample_json)

    def test_collect_from_stdin_standalone_silent(self):
        sample_json = json.dumps({
            "workspace": {"current_dir": "/tmp"},
            "rate_limits": {
                "five_hour": {"used_percentage": 25.0, "resets_at": 1792159200}
            }
        })
        
        # Without passthrough (standalone mode), stdout stays completely silent (no raw JSON in terminal)
        with patch("sys.stdin", io.StringIO(sample_json)), patch("sys.stdout", new_callable=io.StringIO) as mock_stdout:
            res = collect_from_stdin(passthrough=False)
            self.assertEqual(res, {"status": "collected"})
            self.assertEqual(mock_stdout.getvalue(), "")

    def test_collect_from_stdin_empty(self):
        with patch("sys.stdin", io.StringIO("")), patch("sys.stdout", new_callable=io.StringIO) as mock_stdout:
            res = collect_from_stdin(passthrough=True)
            self.assertEqual(res, {})
            self.assertEqual(mock_stdout.getvalue(), "")

    def test_format_model_display_name(self):
        self.assertEqual(format_model_display_name("claude-sonnet-5-5"), "Sonnet 5.5")
        self.assertEqual(format_model_display_name("claude-opus-4-8"), "Opus 4.8")
        self.assertEqual(format_model_display_name("claude-3-7-sonnet-20250219"), "Sonnet 3.7")
        self.assertEqual(format_model_display_name("claude-opus-4-7"), "Opus 4.7")
        self.assertEqual(format_model_display_name("claude-custom-model"), "Custom Model")
        self.assertEqual(format_model_display_name(""), "")

    def test_get_current_model_from_records(self):
        now = datetime.now(timezone.utc)
        records = [
            SnapshotRecord(
                timestamp=now,
                five_hour_utilization=0.1,
                five_hour_resets_at=None,
                seven_day_all_utilization=0.2,
                seven_day_all_resets_at=None,
                seven_day_sonnet_utilization=None,
                seven_day_sonnet_resets_at=None,
                raw_response=json.dumps({
                    "model": {"id": "claude-sonnet-5-5", "display_name": "Sonnet 5.5"}
                }),
            )
        ]
        # In Abwesenheit von settings.json (oder wenn Snapshot ganz frisch ist)
        model = get_current_model(records, settings_path=Path("/nonexistent/settings.json"), now=now)
        self.assertIsNotNone(model)
        self.assertEqual(model["id"], "claude-sonnet-5-5")
        self.assertEqual(model["display_name"], "Sonnet 5.5")

    def test_get_current_model_stale_record_falls_back_to_settings(self):
        now = datetime.now(timezone.utc)
        stale_time = datetime.fromtimestamp(now.timestamp() - 7200, tz=timezone.utc)  # 2 Stunden alt
        records = [
            SnapshotRecord(
                timestamp=stale_time,
                five_hour_utilization=0.1,
                five_hour_resets_at=None,
                seven_day_all_utilization=0.2,
                seven_day_all_resets_at=None,
                seven_day_sonnet_utilization=None,
                seven_day_sonnet_resets_at=None,
                raw_response=json.dumps({
                    "model": {"id": "claude-sonnet-5-5", "display_name": "Sonnet 5.5"}
                }),
            )
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            settings_file = Path(tmpdir) / "settings.json"
            settings_file.write_text(json.dumps({"model": "claude-opus-4-8"}), encoding="utf-8")
            model = get_current_model(records, settings_path=settings_file, now=now)
            self.assertIsNotNone(model)
            self.assertEqual(model["id"], "claude-opus-4-8")
            self.assertEqual(model["display_name"], "Opus 4.8")

    def test_collect_from_stdin_low_utilization(self):
        # 1.0 % Nutzung muss als 0.01 (1 %) in die DB geschrieben werden, nicht als 1.0 (100 %)
        sample_json = json.dumps({
            "rate_limits": {
                "five_hour": {"utilization": 1.0, "resets_at": "2026-10-13T19:49:59+00:00"}
            }
        })
        with patch("sys.stdin", io.StringIO(sample_json)):
            res = collect_from_stdin(passthrough=False)
            self.assertEqual(res, {"status": "collected"})
            self.mock_storage().insert_snapshot.assert_called_once()
            call_kwargs = self.mock_storage().insert_snapshot.call_args.kwargs
            self.assertAlmostEqual(call_kwargs["five_hour_util"], 0.01)

    def test_repair_unnormalized_snapshots(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            test_db = StorageDB(Path(tmpdir) / "test.db")
            # Manuell fehlerhaften 1.0-Snapshot einfügen
            raw = json.dumps({
                "five_hour": {"utilization": 1.0, "resets_at": "2026-10-13T19:49:59+00:00"},
                "limits": [{"kind": "session", "percent": 1}]
            })
            conn = test_db._get_connection()
            try:
                conn.execute(
                    "INSERT INTO usage_snapshots (timestamp, five_hour_utilization, raw_response) VALUES (?, ?, ?)",
                    (datetime.now(timezone.utc).isoformat(), 1.0, raw),
                )
                conn.commit()
            finally:
                conn.close()
            # Re-init oder explizite Reparatur aufrufen
            fixed_count = test_db.repair_unnormalized_snapshots()
            self.assertEqual(fixed_count, 1)

            latest = test_db.get_latest_snapshot()
            self.assertIsNotNone(latest)
            self.assertAlmostEqual(latest.five_hour_utilization, 0.01)

    def test_describe_fetch_error_classifies_expired_token(self):
        # Abgelaufener OAuth-Token (401) ist die typische Ursache klebender Werte
        err = urllib.error.HTTPError("http://x", 401, "Unauthorized", {}, None)
        msg = describe_fetch_error(err)
        self.assertIn("401", msg)
        self.assertIn("Token", msg)

    def test_describe_fetch_error_classifies_rate_limit(self):
        err = urllib.error.HTTPError("http://x", 429, "Too Many Requests", {}, None)
        self.assertIn("429", describe_fetch_error(err))

    def test_describe_fetch_error_generic_http(self):
        err = urllib.error.HTTPError("http://x", 500, "Server Error", {}, None)
        self.assertIn("500", describe_fetch_error(err))

    def test_describe_fetch_error_network(self):
        err = urllib.error.URLError("connection refused")
        self.assertIn("Netzwerkfehler", describe_fetch_error(err))

    def test_describe_fetch_error_missing_credentials(self):
        err = FileNotFoundError("creds")
        self.assertIn("Credentials", describe_fetch_error(err))




class TestApiThrottling(unittest.TestCase):
    """Schutz vor 429-Dauerschleifen, wenn Abrufe fehlschlagen (z. B. abgelaufener Token)."""

    def setUp(self):
        import backend.cli as cli
        from backend.client import reset_rate_limit

        self.cli = cli
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        reset_rate_limit()
        cli._last_api_attempt_ts = 0.0
        cli._remember_fetch_error(None)
        self.addCleanup(cli._remember_fetch_error, None)
        self.patchers = [
            patch("backend.cli.StorageDB", lambda: StorageDB(tmp_path / "h.db")),
            patch("backend.cli.get_default_db_path", lambda: tmp_path / "h.db"),
            patch("backend.cli.is_claude_process_running", return_value=True),
            patch("backend.cli.has_renewed_token", return_value=False),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self):
        from backend.client import reset_rate_limit

        for p in self.patchers:
            p.stop()
        reset_rate_limit()
        self.cli._last_api_attempt_ts = 0.0
        self.tmp.cleanup()

    def test_failed_fetch_respects_min_interval(self):
        err = urllib.error.HTTPError("http://x", 401, "Unauthorized", {}, None)
        with patch("backend.cli.fetch_usage_api", side_effect=err) as mock_fetch:
            self.cli.refresh_and_compute_stats()
            self.cli.refresh_and_compute_stats()
        # Ohne Snapshot darf ein Fehlschlag trotzdem nicht sofort erneut anfragen
        self.assertEqual(mock_fetch.call_count, 1)

    def test_skipped_rejected_token_does_not_restart_min_interval(self):
        from backend.client import TokenRejectedError

        with patch("backend.cli.fetch_usage_api", side_effect=TokenRejectedError()) as mock_fetch:
            self.cli.refresh_and_compute_stats()
            self.cli.refresh_and_compute_stats()
        # Jeder Ping prüft erneut lokal, damit ein erneuerter Token sofort verwendet wird
        self.assertEqual(mock_fetch.call_count, 2)

    def _seed_snapshot(self, timestamp):
        """Legt einen Snapshot an, damit die Stats auch ohne API-Antwort berechnet werden."""
        self.cli.StorageDB().insert_snapshot(0.1, None, 0.2, None, timestamp=timestamp)

    def test_renewed_token_bypasses_min_interval(self):
        err = urllib.error.HTTPError("http://x", 401, "Unauthorized", {}, None)
        with patch("backend.cli.fetch_usage_api", side_effect=err) as mock_fetch:
            self.cli.refresh_and_compute_stats()
            with patch("backend.cli.has_renewed_token", return_value=True):
                self.cli.refresh_and_compute_stats()
        self.assertEqual(mock_fetch.call_count, 2)

    def test_fetch_error_persists_until_success(self):
        self._seed_snapshot(datetime.now(timezone.utc) - timedelta(hours=1))
        err = urllib.error.HTTPError("http://x", 401, "Unauthorized", {}, None)
        with patch("backend.cli.fetch_usage_api", side_effect=err) as mock_fetch:
            self.cli.refresh_and_compute_stats()
            waiting = self.cli.refresh_and_compute_stats()
        self.assertEqual(mock_fetch.call_count, 1)
        self.assertIn("401", waiting["fetch_error"])

        usage = {"five_hour": {"utilization": 5}, "seven_day": {"utilization": 21}}
        with patch("backend.cli.fetch_usage_api", return_value=usage):
            self.assertIsNone(self.cli.refresh_and_compute_stats(force=True)["fetch_error"])
        self.assertIsNone(self.cli.refresh_and_compute_stats()["fetch_error"])

    def test_newer_hook_snapshot_clears_fetch_error(self):
        self.cli._remember_fetch_error("Fehler", datetime.now(timezone.utc).timestamp() - 30)
        self._seed_snapshot(datetime.now(timezone.utc))
        self.assertIsNone(self.cli.refresh_and_compute_stats()["fetch_error"])

    def test_force_does_not_reset_rate_limit_backoff(self):
        import backend.client as client

        client._rate_limited_until = __import__("time").time() + 120
        with patch("backend.cli.fetch_usage_api") as mock_fetch:
            self.cli.refresh_and_compute_stats(force=True)
        mock_fetch.assert_not_called()
        self.assertTrue(client.is_rate_limited())
