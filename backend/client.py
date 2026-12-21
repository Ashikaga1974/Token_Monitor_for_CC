"""OAuth client and credentials handling for Claude Code Anthropic API."""

import json
import logging
import os
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional, Dict, Tuple

logger = logging.getLogger(__name__)

# Standard-Endpoint von Anthropic. Nur die Base-URL ist konfigurierbar,
# der Usage-Pfad bleibt fix, damit ein Fehlkonfig nicht den API-Vertrag bricht.
DEFAULT_API_BASE_URL = "https://api.anthropic.com"
USAGE_API_PATH = "/api/oauth/usage"
API_BETA_HEADER = "oauth-2025-04-20"


def get_api_config_path() -> Path:
    """Liefert den Pfad zur API-Konfigurationsdatei (gleiches Verzeichnis wie Notification-Config)."""
    base_dir = Path.home() / ".local" / "share" / "token-monitor"
    try:
        base_dir.mkdir(parents=True, exist_ok=True)
        if (base_dir.stat().st_mode & 0o777) != 0o700:
            os.chmod(base_dir, 0o700)
    except OSError:
        pass
    return base_dir / "api_config.json"


def _normalize_base_url(url: Optional[str]) -> Optional[str]:
    """Validiert und normalisiert eine Base-URL. Gibt None zurück, wenn ungueltig.

    Akzeptiert nur http/https mit Host. Entfernt abschliessende Slashes,
    damit das Zusammensetzen mit USAGE_API_PATH keine doppelten Slashes erzeugt.
    """
    if not url or not isinstance(url, str):
        return None
    candidate = url.strip()
    if not candidate:
        return None
    parsed = urllib.parse.urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return candidate.rstrip("/")


# In-Memory-Cache der aktiven Base-URL; beim Import aus der Config geladen.
_api_base_url: str = DEFAULT_API_BASE_URL


def load_api_base_url() -> str:
    """Laedt die persistierte Base-URL; faellt bei Fehlen/Ungueltigkeit auf den Default zurueck."""
    global _api_base_url
    cfg_path = get_api_config_path()
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            normalized = _normalize_base_url(data.get("base_url"))
            if normalized:
                _api_base_url = normalized
                return _api_base_url
        except Exception as e:
            logger.warning(f"Failed to load API config from {cfg_path}: {e}")
    _api_base_url = DEFAULT_API_BASE_URL
    return _api_base_url


def set_api_base_url(url: Optional[str]) -> str:
    """Setzt und persistiert die Base-URL. Leere/ungueltige Werte setzen den Default.

    Rueckgabe: die tatsaechlich aktive (normalisierte) Base-URL.
    """
    global _api_base_url
    normalized = _normalize_base_url(url) or DEFAULT_API_BASE_URL
    _api_base_url = normalized
    cfg_path = get_api_config_path()
    try:
        cfg_path.write_text(json.dumps({"base_url": normalized}, indent=2), encoding="utf-8")
        if cfg_path.is_file() and (cfg_path.stat().st_mode & 0o777) != 0o600:
            os.chmod(cfg_path, 0o600)
    except Exception as e:
        logger.error(f"Failed to save API config to {cfg_path}: {e}")
    return normalized


def get_api_base_url() -> str:
    """Liefert die aktuell aktive Base-URL."""
    return _api_base_url


def get_usage_api_url() -> str:
    """Setzt die aktive Base-URL mit dem fixen Usage-Pfad zur vollstaendigen Endpoint-URL zusammen."""
    return f"{_api_base_url}{USAGE_API_PATH}"


# Beim Import einmalig persistierten Wert laden
load_api_base_url()


def get_claude_credentials_path() -> Path:
    """Returns the path to Claude Code's .credentials.json."""
    env_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    if env_dir:
        return Path(env_dir).expanduser() / ".credentials.json"
    return Path.home() / ".claude" / ".credentials.json"


def read_oauth_credentials() -> Tuple[str, Optional[float]]:
    """Reads the OAuth token and its expiry (Unix seconds, None if unknown) from local Claude configuration."""
    creds_path = get_claude_credentials_path()
    if not creds_path.is_file():
        raise FileNotFoundError(f"Claude credentials not found at: {creds_path}")

    with open(creds_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Check for claudeAiOauth block
    oauth_info = data.get("claudeAiOauth", {})
    token = oauth_info.get("accessToken")
    if not token:
        raise ValueError("No accessToken found in claudeAiOauth object.")

    # Claude Code speichert expiresAt in Millisekunden
    expires_at_ms = oauth_info.get("expiresAt")
    expires_at = expires_at_ms / 1000.0 if isinstance(expires_at_ms, (int, float)) else None
    return token, expires_at


import time

_rate_limited_until: float = 0.0
_consecutive_rate_limits: int = 0

# Obergrenze gegen unsinnige Retry-After-Werte. Nicht unter die echten Serverwerte senken:
# zu frühe Anfragen laufen sofort in den nächsten 429.
MAX_RATE_LIMIT_BACKOFF_SECONDS = 3600

# Ein mit 401 abgelehnter Token wird erst nach dieser Zeit erneut probiert, sofern Claude Code ihn
# nicht vorher erneuert. Wiederholte 401 mit demselben Token beantwortet Anthropic mit 429.
REJECTED_TOKEN_RETRY_SECONDS = 1800
_rejected_token: Optional[str] = None
_rejected_token_until: float = 0.0


class TokenRejectedError(Exception):
    """Abruf übersprungen: Der Token wurde bereits mit 401 abgelehnt und seitdem nicht erneuert."""


class TokenExpiredError(TokenRejectedError):
    """Abruf übersprungen: Der Token ist laut expiresAt abgelaufen und würde sicher mit 401 enden."""


def _is_expired(expires_at: Optional[float]) -> bool:
    """Prüft den Ablaufzeitpunkt; ein unbekannter Zeitpunkt gilt als nicht abgelaufen."""
    return expires_at is not None and time.time() >= expires_at


def has_renewed_token() -> bool:
    """Prüft lokal, ob Claude Code nach einem 401 einen neuen, gültigen Token hinterlegt hat."""
    if _rejected_token is None:
        return False
    try:
        token, expires_at = read_oauth_credentials()
    except (OSError, ValueError):
        return False
    return token != _rejected_token and not _is_expired(expires_at)


def reset_rejected_token() -> None:
    """Vergisst den abgelehnten Token, sodass der nächste Abruf ihn wieder verwendet."""
    global _rejected_token, _rejected_token_until
    _rejected_token = None
    _rejected_token_until = 0.0


def get_rate_limit_remaining_seconds() -> float:
    """Returns the remaining backoff wait time after an HTTP 429 response (in seconds)."""
    global _rate_limited_until
    sim_file = Path.home() / ".local" / "share" / "token-monitor" / "simulate_rate_limit"
    if not sim_file.exists():
        sim_file = Path.home() / ".local" / "share" / "kde-claude-stat" / "simulate_rate_limit"
    if sim_file.exists():
        try:
            val = float(sim_file.read_text().strip())
            rem = val - time.time()
            if rem > 0:
                return rem
            sim_file.unlink(missing_ok=True)
        except Exception:
            return 120.0
    rem = _rate_limited_until - time.time()
    return max(0.0, rem)


def reset_rate_limit() -> None:
    """Resets any active rate limit backoff (e.g. on manual user refresh)."""
    global _rate_limited_until, _consecutive_rate_limits
    _rate_limited_until = 0.0
    _consecutive_rate_limits = 0
    for folder in ("token-monitor", "kde-claude-stat"):
        sim_file = Path.home() / ".local" / "share" / folder / "simulate_rate_limit"
        if sim_file.exists():
            try:
                sim_file.unlink(missing_ok=True)
            except OSError:
                pass


def is_rate_limited() -> bool:
    """Checks whether an active HTTP 429 backoff is currently in effect."""
    return get_rate_limit_remaining_seconds() > 0.0


def fetch_usage_api(timeout: int = 10, retry_rejected_token: bool = False) -> Dict[str, Any]:
    """Queries current usage directly from the Anthropic OAuth Usage API.

    retry_rejected_token erzwingt einen Versuch auch mit einem zuvor abgelehnten Token
    (manueller Refresh). Sonst wird dafür TokenRejectedError ohne Netzwerkzugriff ausgelöst.
    Ein laut expiresAt abgelaufener Token wird nie gesendet (TokenExpiredError).
    """
    global _rate_limited_until, _rejected_token, _rejected_token_until
    api_url = get_usage_api_url()
    rem = get_rate_limit_remaining_seconds()
    if rem > 0.0:
        logger.warning(
            f"Rate limit active (HTTP 429). Request skipped. Wait time: {int(rem)}s."
        )
        raise urllib.error.HTTPError(
            api_url, 429, f"Rate limited. Backoff active for {int(rem)}s", {}, None
        )

    token, expires_at = read_oauth_credentials()
    if _is_expired(expires_at):
        raise TokenExpiredError("Token has expired and has not been renewed yet")
    if not retry_rejected_token and token == _rejected_token and time.time() < _rejected_token_until:
        raise TokenRejectedError("Token was rejected (401) and has not been renewed yet")
    if token != _rejected_token:
        # Vor dem Senden vergessen: Scheitert der neue Token an 5xx/Netz, würde has_renewed_token()
        # sonst bei jedem Widget-Ping den Mindestabstand umgehen.
        reset_rejected_token()

    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "anthropic-beta": API_BETA_HEADER,
            "User-Agent": "Token Monitor for Claude Code/1.0",
        },
    )

    global _consecutive_rate_limits
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_body = resp.read().decode("utf-8")
            _consecutive_rate_limits = 0
            reset_rejected_token()
            return json.loads(raw_body)
    except urllib.error.HTTPError as err:
        if err.code == 429:
            _consecutive_rate_limits += 1
            retry_header = err.headers.get("Retry-After") if err.headers else None
            try:
                seconds = int(retry_header) if retry_header else 0
            except ValueError:
                seconds = 0

            # Exponentieller Backoff: 60s -> 120s -> 240s -> 300s; ein längeres Retry-After hat Vorrang
            exp_backoff = min(60 * (2 ** (_consecutive_rate_limits - 1)), 300)
            effective_backoff = min(max(exp_backoff, seconds), MAX_RATE_LIMIT_BACKOFF_SECONDS)

            _rate_limited_until = time.time() + effective_backoff
            logger.warning(
                f"HTTP 429 Rate Limit (#{_consecutive_rate_limits}) von Anthropic. "
                f"Pause aktiv für {effective_backoff}s (Retry-After: {retry_header})."
            )
        else:
            if err.code == 401:
                _rejected_token = token
                _rejected_token_until = time.time() + REJECTED_TOKEN_RETRY_SECONDS
            logger.error(f"HTTP error during usage API request: {err.code} {err.reason}")
        raise
    except urllib.error.URLError as err:
        logger.error(f"Network error during usage API request: {err.reason}")
        raise

