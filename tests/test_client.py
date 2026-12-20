"""Tests for the configurable API base URL handling in backend/client.py."""

from pathlib import Path
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

from backend import client
from backend.client import (
    DEFAULT_API_BASE_URL,
    USAGE_API_PATH,
    _normalize_base_url,
    get_api_base_url,
    get_usage_api_url,
    load_api_base_url,
    set_api_base_url,
)


class TestApiBaseUrl(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config_path = Path(self.temp_dir.name) / "api_config.json"
        # Config-Pfad auf temporaeres Verzeichnis umbiegen, damit keine echte Nutzer-Config betroffen ist
        self._patcher = patch.object(client, "get_api_config_path", return_value=self.config_path)
        self._patcher.start()
        # Modul-State vor jedem Test auf Default zuruecksetzen
        client._api_base_url = DEFAULT_API_BASE_URL

    def tearDown(self):
        self._patcher.stop()
        self.temp_dir.cleanup()

    def test_normalize_valid_urls(self):
        self.assertEqual(_normalize_base_url("https://example.com"), "https://example.com")
        self.assertEqual(_normalize_base_url("http://localhost:8080"), "http://localhost:8080")

    def test_normalize_strips_trailing_slash(self):
        self.assertEqual(_normalize_base_url("https://example.com/"), "https://example.com")
        self.assertEqual(_normalize_base_url("https://example.com/path/"), "https://example.com/path")

    def test_normalize_rejects_invalid(self):
        self.assertIsNone(_normalize_base_url(""))
        self.assertIsNone(_normalize_base_url("   "))
        self.assertIsNone(_normalize_base_url(None))
        self.assertIsNone(_normalize_base_url("ftp://example.com"))
        self.assertIsNone(_normalize_base_url("api.anthropic.com"))  # fehlendes Schema

    def test_set_and_get_base_url(self):
        set_api_base_url("https://proxy.internal:9000")
        self.assertEqual(get_api_base_url(), "https://proxy.internal:9000")

    def test_set_invalid_falls_back_to_default(self):
        set_api_base_url("not-a-url")
        self.assertEqual(get_api_base_url(), DEFAULT_API_BASE_URL)

    def test_set_empty_falls_back_to_default(self):
        set_api_base_url("")
        self.assertEqual(get_api_base_url(), DEFAULT_API_BASE_URL)

    def test_usage_url_composition_no_double_slash(self):
        set_api_base_url("https://proxy.internal/")
        self.assertEqual(get_usage_api_url(), "https://proxy.internal" + USAGE_API_PATH)

    def test_persistence_roundtrip(self):
        set_api_base_url("https://proxy.internal:9000")
        # State zuruecksetzen und aus Datei neu laden (simuliert Backend-Neustart)
        client._api_base_url = DEFAULT_API_BASE_URL
        loaded = load_api_base_url()
        self.assertEqual(loaded, "https://proxy.internal:9000")
        self.assertEqual(get_api_base_url(), "https://proxy.internal:9000")

    def test_load_missing_file_returns_default(self):
        self.assertFalse(self.config_path.exists())
        self.assertEqual(load_api_base_url(), DEFAULT_API_BASE_URL)

    def test_load_corrupt_file_returns_default(self):
        self.config_path.write_text("{ not valid json", encoding="utf-8")
        self.assertEqual(load_api_base_url(), DEFAULT_API_BASE_URL)


class TestFetchThrottling(unittest.TestCase):
    """Schutz vor 429 durch abgelehnte Token und zu frühe Wiederholungen."""

    def setUp(self):
        client.reset_rate_limit()
        client.reset_rejected_token()
        self.addCleanup(client.reset_rate_limit)
        self.addCleanup(client.reset_rejected_token)

    @staticmethod
    def _http_error(code, headers=None):
        return urllib.error.HTTPError("http://x", code, "error", headers or {}, None)

    def _fetch(self, token, error, **kwargs):
        """Führt einen Abruf mit gemocktem Netzwerk aus; liefert (Exception, Anzahl Requests)."""
        with patch.object(client, "read_oauth_token", return_value=token), patch.object(
            client.urllib.request, "urlopen", side_effect=error
        ) as mock_open:
            with self.assertRaises(Exception) as ctx:
                client.fetch_usage_api(**kwargs)
        return ctx.exception, mock_open.call_count

    def test_rejected_token_is_not_sent_again(self):
        self._fetch("old", self._http_error(401))
        exc, calls = self._fetch("old", self._http_error(401))
        self.assertIsInstance(exc, client.TokenRejectedError)
        self.assertEqual(calls, 0)

    def test_renewed_token_is_used_immediately(self):
        self._fetch("old", self._http_error(401))
        _, calls = self._fetch("new", self._http_error(500))
        self.assertEqual(calls, 1)

    def test_rejected_token_is_retried_on_request_or_after_timeout(self):
        self._fetch("old", self._http_error(401))
        _, calls = self._fetch("old", self._http_error(401), retry_rejected_token=True)
        self.assertEqual(calls, 1)
        client._rejected_token_until = 0.0
        _, calls = self._fetch("old", self._http_error(401))
        self.assertEqual(calls, 1)

    def test_long_retry_after_is_respected(self):
        self._fetch("t", self._http_error(429, {"Retry-After": "1800"}))
        self.assertGreater(client.get_rate_limit_remaining_seconds(), 1700)

    def test_retry_after_is_capped(self):
        self._fetch("t", self._http_error(429, {"Retry-After": "999999"}))
        self.assertLessEqual(
            client.get_rate_limit_remaining_seconds(), client.MAX_RATE_LIMIT_BACKOFF_SECONDS
        )

    def test_backoff_without_retry_after_starts_at_60s(self):
        self._fetch("t", self._http_error(429))
        self.assertAlmostEqual(client.get_rate_limit_remaining_seconds(), 60, delta=2)


if __name__ == "__main__":
    unittest.main()
