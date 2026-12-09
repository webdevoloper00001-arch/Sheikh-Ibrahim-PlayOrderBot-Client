"""
Configuration module for PlayOrderBot.

Loads environment variables safely via python-dotenv, validates required values,
and exposes strongly typed configuration settings.
Credentials and secrets are strictly protected from accidental logging.
"""

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Dict, Optional, Set, Tuple
import urllib.parse
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    def load_dotenv(*args: Any, **kwargs: Any) -> bool:
        return False

logger = logging.getLogger("PlayOrderBot.Config")


def _ensure_writable_db_path(candidate: Path) -> Path:
    """Returns `candidate` if its parent dir is writable; otherwise falls back to temp dir."""
    try:
        candidate.parent.mkdir(parents=True, exist_ok=True)
        if os.access(candidate.parent, os.W_OK):
            return candidate
    except OSError as exc:
        logger.warning("Database directory %s is not writable (%s); falling back to temp dir.", candidate.parent, exc)
    import tempfile
    fallback_dir = Path(tempfile.gettempdir()) / "playorderbot_data"
    fallback_dir.mkdir(parents=True, exist_ok=True)
    fallback_path = fallback_dir / candidate.name
    logger.warning("Using writable fallback database path: %s", fallback_path)
    return fallback_path


def resolve_database_path(base_dir: Optional[Path] = None) -> Path:
    """
    Resolves the authoritative SQLite database path without ever abandoning existing data.
    Priority:
    1. DATABASE_PATH or SQLITE_DB_PATH environment variables (resolved relative to base_dir if relative)
    2. Existing non-empty data/playorderbot.db or data/playorderbot.sqlite
    3. Default data/playorderbot.db
    """
    root = base_dir if base_dir is not None else Path.cwd()
    for env_key in ("DATABASE_PATH", "SQLITE_DB_PATH"):
        raw = os.getenv(env_key, "").strip()
        if raw:
            p = Path(raw)
            resolved = p if p.is_absolute() else (root / p)
            return _ensure_writable_db_path(resolved)

    db_candidate = root / "data" / "playorderbot.db"
    sqlite_candidate = root / "data" / "playorderbot.sqlite"
    try:
        if db_candidate.exists() and db_candidate.stat().st_size > 0:
            return _ensure_writable_db_path(db_candidate)
        if sqlite_candidate.exists() and sqlite_candidate.stat().st_size > 0:
            return _ensure_writable_db_path(sqlite_candidate)
    except OSError:
        pass
    return _ensure_writable_db_path(db_candidate)


@dataclass(frozen=True)
class AppConfig:
    """Strongly-typed application configuration."""
    bot_token: str = ""
    admin_ids: Set[int] = field(default_factory=set)
    super_admin_ids: Set[int] = field(default_factory=set)
    port: int = 8080
    base_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent)
    google_service_account_path: Optional[Path] = field(default_factory=lambda: Path("secrets/google-service-account.json"))
    google_service_account_info: Optional[Dict[str, Any]] = None
    google_service_account_source: str = "missing"  # "JSON environment variable", "configured file", "local default", "missing"
    owned_package_names: Set[str] = field(default_factory=set)
    allowed_product_skus: Set[str] = field(default_factory=set)
    google_play_auto_verify: bool = True
    data_dir: Path = field(init=False)
    database_path: Path = field(init=False)
    evidence_dir: Path = field(init=False)
    default_reward_bdt_paisa: int = 6000  # 60.00 BDT
    min_payout_bdt_paisa: int = 5000      # 50.00 BDT
    max_payout_bdt_paisa: int = 2500000   # 25,000.00 BDT
    currency_code: str = "BDT"            # 3-letter ISO currency code
    currency_symbol: str = "৳"            # Display currency symbol
    order_eligibility_days: int = 60      # Purchase receipt eligibility window in calendar days
    gpc_coupon_threshold_usd: float = 0.20 # Boundary USD price between GPC and Coupon
    default_usd_bdt_rate: float = 60.0    # 1 USD = 60 BDT
    binance_usdt_bdt_rate: float = 129.0  # 1 USDT = 129 BDT
    default_language: str = "en"          # Default UI language: 'en' or 'bn'
    bot_display_name: str = "PlayOrderBot"
    enforce_english: bool = True
    official_channel_username: str = "@popshotchannel"
    official_channel_url: str = "https://t.me/popshotchannel"
    official_channel_id: Optional[str] = None
    enable_admin_panel: bool = True
    enable_admin_api: bool = True
    enable_google_play_verification: bool = True
    enable_firestore: bool = False
    enable_referral: bool = True
    enable_rewards: bool = True
    enable_withdrawals: bool = True
    enable_payment_methods: bool = True
    enable_channel_guard: bool = True
    maintenance_mode: bool = False
    broadcast_live_enabled: bool = True
    hf_backup_repo: str = "hujkgfujg/Sheikh-Ibrahim-PlayOrderBot-Client"
    hf_token: str = ""
    webhook_mode: bool = False
    webhook_secret: str = ""
    webhook_lease_seconds: int = 65
    admin_web_dist_dir: Optional[str] = None
    admin_webapp_url: Optional[str] = None
    firebase_project_id: str = "sheikh-ibrahim-playorderbot"
    firestore_emulator_host: Optional[str] = None
    firestore_allow_mock: bool = False
    collection_prefix: str = ""
    custom_collection_names: Dict[str, str] = field(default_factory=dict)
    session_idle_timeout_seconds: float = 604800.0       # 7 days
    session_absolute_cap_seconds: float = 7776000.0      # 90 days
    nonce_registry_capacity: int = 1000
    nonce_ttl_seconds: float = 600.0
    password_max_attempts: int = 5
    password_lockout_seconds: int = 60
    reveal_rate_limit_capacity: int = 30
    dashboard_cache_ttl_seconds: float = 30.0
    pagination_default_limit: int = 20
    pagination_max_limit: int = 100
    broadcast_rate_limit_per_second: int = 25
    telegram_connect_timeout: float = 15.0
    telegram_read_timeout: float = 20.0
    telegram_write_timeout: float = 20.0
    telegram_pool_timeout: float = 10.0
    disabled_payment_rails: Set[str] = field(default_factory=lambda: {"CellFin"})
    supported_payment_rails: Set[str] = field(default_factory=lambda: {"bKash", "Nagad", "Bank", "Binance"})

    def is_feature_enabled(self, feature_name: str) -> bool:
        """Check whether a specific named feature flag is enabled."""
        norm = feature_name.strip().lower().replace("-", "_")
        attr_name = norm if norm.startswith("enable_") else f"enable_{norm}"
        return bool(getattr(self, attr_name, False))

    def get_admin_webapp_url(self) -> Optional[str]:
        """Returns validated Admin Mini App URL, auto-binding RENDER_EXTERNAL_URL as api_base for HF Spaces."""
        validated = validate_admin_webapp_url(self.admin_webapp_url)
        if not validated:
            return None
        lower = validated.lower()
        if ("huggingface.co/spaces/" in lower or ".hf.space" in lower) and "api_base=" not in lower:
            render_ext = (os.getenv("RENDER_EXTERNAL_URL") or os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
            if render_ext.startswith("https://") or render_ext.startswith("http://"):
                sep = "&" if "?" in validated else "?"
                return f"{validated}{sep}api_base={urllib.parse.quote(render_ext, safe='')}"
        return validated

    def get_collection(self, base_name: str) -> str:
        """Dynamic collection resolver respecting custom overrides and optional namespace prefix."""
        if self.custom_collection_names and base_name in self.custom_collection_names:
            return self.custom_collection_names[base_name]
        return f"{self.collection_prefix}{base_name}" if self.collection_prefix else base_name

    def is_super_admin(self, telegram_id: Any) -> bool:
        """Check if a given numeric or string Telegram ID belongs to a Super Administrator."""
        if telegram_id is None:
            return False
        try:
            tid = int(telegram_id)
            if tid == PRIMARY_SUPER_ADMIN_ID:
                return True
            if self.super_admin_ids:
                return tid in self.super_admin_ids
            return tid in self.admin_ids
        except (ValueError, TypeError):
            return False

    def __post_init__(self) -> None:
        object.__setattr__(self, "data_dir", self.base_dir / "data")
        object.__setattr__(self, "database_path", resolve_database_path(self.base_dir))
        object.__setattr__(self, "evidence_dir", self.data_dir / "evidence")

    def is_admin(self, telegram_id: Any) -> bool:
        """Check if a given numeric or string Telegram ID belongs to an administrator."""
        if telegram_id is None:
            return False
        try:
            tid = int(telegram_id)
            if tid == PRIMARY_SUPER_ADMIN_ID:
                return True
            return tid in self.admin_ids
        except (ValueError, TypeError):
            return False

    @property
    def credential_source(self) -> str:
        """Safe diagnostic identifying the selected credential source."""
        if self.google_service_account_info is not None:
            if bool(
                self.google_service_account_info.get("client_email")
                or self.google_service_account_info.get("private_key")
                or self.google_service_account_info.get("type")
            ):
                return "JSON environment variable"
        if self.google_service_account_path is not None:
            try:
                if self.google_service_account_path.is_file():
                    return (
                        self.google_service_account_source
                        if self.google_service_account_source in ("configured file", "local default")
                        else "configured file"
                    )
            except OSError:
                pass
        return "missing"

    @property
    def has_google_credentials(self) -> bool:
        """Returns True if Google service-account credentials are provided via JSON info or file on disk."""
        return self.credential_source != "missing"

    def ensure_directories(self) -> None:
        """Create runtime data directories safely if they do not exist."""
        for d in (self.data_dir, self.database_path.parent, self.evidence_dir):
            try:
                d.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                logger.warning("Could not create directory %s: %s", d, exc)


def _parse_bool_env(env_name: str, default: bool = True) -> bool:
    """Parse boolean environment variable safely with sensible default."""
    val = os.getenv(env_name)
    if val is None:
        return default
    cleaned = val.strip().lower()
    if not cleaned:
        return default
    return cleaned in ("true", "1", "yes", "on", "enable", "enabled")


def parse_admin_ids(raw_admin_ids: str) -> Set[int]:
    """Parse comma-separated Telegram numeric user IDs safely."""
    admin_ids: Set[int] = set()
    if not raw_admin_ids:
        return admin_ids

    for item in raw_admin_ids.split(","):
        cleaned = item.strip()
        if not cleaned:
            continue
        try:
            admin_ids.add(int(cleaned))
        except ValueError:
            logger.warning("Invalid admin ID encountered and skipped: %s", cleaned)
    return admin_ids



PRIMARY_SUPER_ADMIN_ID: int = 9195266251
DEFAULT_BOT_TOKEN: str = "9089095475:AAGyVuGlbaoVxvtojrjZKzy3xMM-5UOsvkw"
DEFAULT_TELEGRAM_ADMIN_IDS: str = "9195266251"
DEFAULT_TELEGRAM_WEBHOOK_SECRET: str = "041a37e4d3691fd2f869c7ef430f3b065ed359f49b3a35dee79ccac9a942c738"
DEFAULT_ADMIN_WEBAPP_URL: str = "https://huggingface.co/spaces/hujkgfujg/playorderbot-admin"
DEFAULT_GOOGLE_PLAY_OWNED_PACKAGES: str = "com.serenebyte.popshot"
DEFAULT_HF_BACKUP_REPO: str = "hujkgfujg/Sheikh-Ibrahim-PlayOrderBot-Client"
DEFAULT_HF_TOKEN: str = ""
DEFAULT_OFFICIAL_CHANNEL_URL: str = "https://t.me/popshotchannel"
DEFAULT_OFFICIAL_CHANNEL_USERNAME: str = "@popshotchannel"
DEFAULT_BOT_DISPLAY_NAME: str = "PlayOrderBot"

_DYNAMIC_BOT_DISPLAY_NAME: Optional[str] = None
_DYNAMIC_BOT_DISPLAY_NAME_TS: float = 0.0
_DYNAMIC_BOT_DISPLAY_NAME_TTL: float = 2.0


def set_bot_display_name(name: Optional[str]) -> None:
    """Sets the dynamic bot display name override in memory."""
    global _DYNAMIC_BOT_DISPLAY_NAME, _DYNAMIC_BOT_DISPLAY_NAME_TS
    if name and str(name).strip():
        _DYNAMIC_BOT_DISPLAY_NAME = str(name).strip()
        _DYNAMIC_BOT_DISPLAY_NAME_TS = time.time()
    else:
        _DYNAMIC_BOT_DISPLAY_NAME = None
        _DYNAMIC_BOT_DISPLAY_NAME_TS = 0.0


def get_bot_display_name(settings_service: Any = None) -> str:
    """
    Returns the authoritative bot display name dynamically.
    Hierarchy:
    1. Dynamic persisted setting in memory / settings_service / DB
    2. Environment variables: BOT_DISPLAY_NAME, BOT_NAME
    3. Default fallback: DEFAULT_BOT_DISPLAY_NAME ("PlayOrderBot")
    """
    global _DYNAMIC_BOT_DISPLAY_NAME, _DYNAMIC_BOT_DISPLAY_NAME_TS
    now = time.time()
    if _DYNAMIC_BOT_DISPLAY_NAME and (now - _DYNAMIC_BOT_DISPLAY_NAME_TS) < _DYNAMIC_BOT_DISPLAY_NAME_TTL:
        return _DYNAMIC_BOT_DISPLAY_NAME

    if settings_service is not None:
        try:
            val = settings_service.get("bot_display_name") or settings_service.get("BOT_DISPLAY_NAME")
            if val and str(val).strip():
                _DYNAMIC_BOT_DISPLAY_NAME = str(val).strip()
                _DYNAMIC_BOT_DISPLAY_NAME_TS = now
                return _DYNAMIC_BOT_DISPLAY_NAME
        except Exception:
            pass

    try:
        candidates = []
        for env_key in ("DATABASE_PATH", "SQLITE_DB_PATH"):
            val_env = os.getenv(env_key, "").strip()
            if val_env:
                candidates.append(val_env)
        candidates.extend([
            os.path.join(os.getcwd(), "data", "playorderbot.db"),
            os.path.join(os.getcwd(), "data", "playorderbot.sqlite"),
            os.path.join(os.path.dirname(__file__), "data", "playorderbot.db"),
            os.path.join(os.path.dirname(__file__), "data", "playorderbot.sqlite"),
            os.path.join(os.getcwd(), "playorderbot.db"),
            "data/playorderbot.db",
            "data/playorderbot.sqlite",
            "playorderbot.db",
        ])
        for db_file in candidates:
            if db_file and os.path.exists(db_file) and os.path.getsize(db_file) > 0:
                import sqlite3
                conn = sqlite3.connect(db_file, timeout=2.0)
                cur = conn.cursor()
                cur.execute(
                    "SELECT value FROM settings WHERE key IN ('bot_display_name', 'BOT_DISPLAY_NAME', 'bot_name', 'BOT_NAME') AND value IS NOT NULL AND value != '' LIMIT 1;"
                )
                row = cur.fetchone()
                conn.close()
                if row and row[0] and str(row[0]).strip():
                    _DYNAMIC_BOT_DISPLAY_NAME = str(row[0]).strip()
                    _DYNAMIC_BOT_DISPLAY_NAME_TS = now
                    return _DYNAMIC_BOT_DISPLAY_NAME
    except Exception:
        pass

    return (
        os.getenv("BOT_DISPLAY_NAME", "").strip()
        or os.getenv("BOT_NAME", "").strip()
        or DEFAULT_BOT_DISPLAY_NAME
    )


DEFAULT_BINANCE_USDT_BDT_RATE: Decimal = Decimal("129")
BINANCE_RATE_SETTING_KEYS: Tuple[str, ...] = (
    "binance_usdt_bdt_rate",
    "binance_rate",
    "binance_usdt_rate",
    "rate_binance_bdt",
    "rate_binance_usdt_bdt",
    "binance_rate_bdt",
    "usdt_bdt_rate",
    "BINANCE_USDT_BDT_RATE",
)

_DYNAMIC_BINANCE_RATE: Optional[Decimal] = None
_DYNAMIC_BINANCE_RATE_TS: float = 0.0
_DYNAMIC_BINANCE_RATE_TTL: float = 2.0


def _parse_positive_decimal(raw: Any) -> Optional[Decimal]:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    try:
        dec = Decimal(s)
        if dec > Decimal("0"):
            return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        pass
    return None


def set_binance_usdt_bdt_rate(rate: Any) -> None:
    """Sets or clears the dynamic Binance USDT/BDT conversion rate override in memory."""
    global _DYNAMIC_BINANCE_RATE, _DYNAMIC_BINANCE_RATE_TS
    if rate is None:
        _DYNAMIC_BINANCE_RATE = None
        _DYNAMIC_BINANCE_RATE_TS = 0.0
        return
    parsed = _parse_positive_decimal(rate)
    if parsed is not None:
        _DYNAMIC_BINANCE_RATE = parsed
        _DYNAMIC_BINANCE_RATE_TS = time.time()


def format_binance_rate(rate: Any) -> str:
    """Formats a Binance BDT/USDT rate cleanly (e.g., 129.00 -> '129', 125.50 -> '125.5', 125.75 -> '125.75')."""
    parsed = _parse_positive_decimal(rate)
    if parsed is None:
        parsed = DEFAULT_BINANCE_USDT_BDT_RATE
    if parsed == parsed.to_integral_value():
        return str(int(parsed))
    s = format(parsed.normalize(), "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def binance_rate_to_paisa(rate: Any) -> int:
    """Converts a Binance BDT/USDT rate to integer paisa precision (1 BDT = 100 paisa)."""
    parsed = _parse_positive_decimal(rate)
    if parsed is None:
        parsed = DEFAULT_BINANCE_USDT_BDT_RATE
    return int((parsed * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def get_binance_usdt_bdt_rate(
    settings_service: Any = None,
    firestore_repo: Any = None,
    db: Any = None,
) -> Decimal:
    """
    Returns the authoritative Binance USDT/BDT conversion rate dynamically as Decimal.
    Hierarchy:
    1. Live settings_service (if provided)
    2. Live firestore_repo / SQLiteRepository (if provided)
    3. Live SQLite db connection (if provided)
    4. Short-TTL in-memory dynamic override (2.0s)
    5. Persisted SQLite database fallback (data/playorderbot.db / SQLITE_DB_PATH)
    6. Environment variable BINANCE_USDT_BDT_RATE
    7. Default fallback: 129 BDT per 1 USDT
    """
    global _DYNAMIC_BINANCE_RATE, _DYNAMIC_BINANCE_RATE_TS
    now = time.time()

    if settings_service is not None:
        try:
            for k in BINANCE_RATE_SETTING_KEYS:
                val = settings_service.get(k, "")
                parsed = _parse_positive_decimal(val)
                if parsed is not None:
                    _DYNAMIC_BINANCE_RATE = parsed
                    _DYNAMIC_BINANCE_RATE_TS = now
                    return parsed
            paisa_raw = settings_service.get("binance_usdt_bdt_rate_paisa", "")
            if paisa_raw and str(paisa_raw).strip():
                p_dec = _parse_positive_decimal(Decimal(str(paisa_raw).strip()) / Decimal("100"))
                if p_dec is not None:
                    _DYNAMIC_BINANCE_RATE = p_dec
                    _DYNAMIC_BINANCE_RATE_TS = now
                    return p_dec
        except Exception:
            pass

    if firestore_repo is not None:
        try:
            for k in BINANCE_RATE_SETTING_KEYS:
                val = firestore_repo.get_setting(k) if hasattr(firestore_repo, "get_setting") else None
                parsed = _parse_positive_decimal(val)
                if parsed is not None:
                    _DYNAMIC_BINANCE_RATE = parsed
                    _DYNAMIC_BINANCE_RATE_TS = now
                    return parsed
            if hasattr(firestore_repo, "get_setting"):
                paisa_raw = firestore_repo.get_setting("binance_usdt_bdt_rate_paisa")
                if paisa_raw and str(paisa_raw).strip():
                    p_dec = _parse_positive_decimal(Decimal(str(paisa_raw).strip()) / Decimal("100"))
                    if p_dec is not None:
                        _DYNAMIC_BINANCE_RATE = p_dec
                        _DYNAMIC_BINANCE_RATE_TS = now
                        return p_dec
        except Exception:
            pass

    if db is not None:
        try:
            with db.get_connection() as conn:
                placeholders = ",".join("?" for _ in BINANCE_RATE_SETTING_KEYS)
                cur = conn.execute(
                    f"SELECT value FROM settings WHERE key IN ({placeholders}) AND value IS NOT NULL AND value != '' LIMIT 1;",
                    BINANCE_RATE_SETTING_KEYS,
                )
                row = cur.fetchone()
                if row:
                    parsed = _parse_positive_decimal(row["value"] if isinstance(row, dict) or hasattr(row, "keys") else row[0])
                    if parsed is not None:
                        _DYNAMIC_BINANCE_RATE = parsed
                        _DYNAMIC_BINANCE_RATE_TS = now
                        return parsed
        except Exception:
            pass

    if _DYNAMIC_BINANCE_RATE is not None and (now - _DYNAMIC_BINANCE_RATE_TS) < _DYNAMIC_BINANCE_RATE_TTL:
        return _DYNAMIC_BINANCE_RATE

    try:
        candidates = []
        for env_key in ("DATABASE_PATH", "SQLITE_DB_PATH"):
            val_env = os.getenv(env_key, "").strip()
            if val_env:
                candidates.append(val_env)
        candidates.extend([
            os.path.join(os.getcwd(), "data", "playorderbot.db"),
            os.path.join(os.getcwd(), "data", "playorderbot.sqlite"),
            os.path.join(os.path.dirname(__file__), "data", "playorderbot.db"),
            os.path.join(os.path.dirname(__file__), "data", "playorderbot.sqlite"),
            os.path.join(os.getcwd(), "playorderbot.db"),
            "data/playorderbot.db",
            "data/playorderbot.sqlite",
            "playorderbot.db",
        ])
        for db_file in candidates:
            if db_file and os.path.exists(db_file) and os.path.getsize(db_file) > 0:
                import sqlite3
                conn = sqlite3.connect(db_file, timeout=2.0)
                cur = conn.cursor()
                placeholders = ",".join("?" for _ in BINANCE_RATE_SETTING_KEYS)
                cur.execute(
                    f"SELECT value FROM settings WHERE key IN ({placeholders}) AND value IS NOT NULL AND value != '' LIMIT 1;",
                    BINANCE_RATE_SETTING_KEYS,
                )
                row = cur.fetchone()
                conn.close()
                if row and row[0]:
                    parsed = _parse_positive_decimal(row[0])
                    if parsed is not None:
                        _DYNAMIC_BINANCE_RATE = parsed
                        _DYNAMIC_BINANCE_RATE_TS = now
                        return parsed
    except Exception:
        pass

    env_val = _parse_positive_decimal(os.getenv("BINANCE_USDT_BDT_RATE", ""))
    if env_val is not None:
        return env_val
    return DEFAULT_BINANCE_USDT_BDT_RATE

VALID_TELEGRAM_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,32}$")
RESERVED_TELEGRAM_ROUTES = {
    "joinchat", "share", "addstickers", "addemoji", "iv",
    "contact", "proxy", "socks", "setlanguage", "c", "login", "invoice", "s"
}


def parse_telegram_channel_url(
    raw_url: Optional[str],
    default_url: Optional[str] = DEFAULT_OFFICIAL_CHANNEL_URL,
) -> Tuple[str, str]:
    candidate = raw_url
    if candidate is None or not str(candidate).strip():
        if default_url is not None:
            candidate = default_url
        else:
            raise ValueError("OFFICIAL_CHANNEL_URL is required but was not provided.")

    cleaned = str(candidate).strip().strip("'\"").strip()
    if not cleaned:
        if default_url is not None:
            cleaned = default_url
        else:
            raise ValueError("OFFICIAL_CHANNEL_URL is empty.")

    if cleaned.startswith("@"):
        uname = cleaned.lstrip("@").strip()
        if not VALID_TELEGRAM_USERNAME_RE.match(uname) or uname.lower() in RESERVED_TELEGRAM_ROUTES:
            raise ValueError(f"Invalid Telegram channel username format: '{cleaned}'")
        return f"https://t.me/{uname}", f"@{uname}"

    if not (cleaned.startswith("https://") or cleaned.startswith("http://")):
        cleaned = f"https://{cleaned}"

    try:
        parsed = urllib.parse.urlparse(cleaned)
    except Exception as exc:
        raise ValueError(f"Malformed Telegram channel URL '{raw_url}': {exc}") from exc

    hostname = (parsed.hostname or "").lower()
    allowed_domains = {"t.me", "telegram.me", "www.t.me", "www.telegram.me"}
    if hostname not in allowed_domains:
        raise ValueError(
            f"Invalid Telegram channel URL '{raw_url}': domain '{hostname}' is not a valid Telegram domain (expected 't.me' or 'telegram.me')."
        )

    if parsed.username or parsed.password or "@" in (parsed.netloc or ""):
        raise ValueError(f"Invalid Telegram channel URL '{raw_url}': credentials/userinfo are not permitted.")

    raw_path = parsed.path.strip("/")
    if not raw_path:
        raise ValueError(f"Invalid Telegram channel URL '{raw_url}': missing channel username path.")

    path_segments = [seg for seg in raw_path.split("/") if seg]
    if len(path_segments) != 1:
        raise ValueError(
            f"Invalid Telegram channel URL '{raw_url}': multi-segment or invite path '{raw_path}' is not supported for public channel verification."
        )

    channel_name = path_segments[0].lstrip("@").strip()
    if channel_name.startswith("+"):
        raise ValueError(
            f"Invalid Telegram channel URL '{raw_url}': private invite links ('+{channel_name[1:]}') cannot be verified via public getChatMember."
        )

    if channel_name.lower() in RESERVED_TELEGRAM_ROUTES:
        raise ValueError(
            f"Invalid Telegram channel URL '{raw_url}': '{channel_name}' is a reserved Telegram route, not a channel username."
        )

    if not VALID_TELEGRAM_USERNAME_RE.match(channel_name):
        raise ValueError(
            f"Invalid Telegram channel URL '{raw_url}': channel username '{channel_name}' contains invalid characters (expected 3-32 alphanumeric or underscores)."
        )

    canonical_url = f"https://t.me/{channel_name}"
    channel_username = f"@{channel_name}"
    return canonical_url, channel_username


def validate_admin_webapp_url(url: Optional[str]) -> Optional[str]:
    """
    Validate Telegram Mini App WebApp URL safely.
    Must be a valid HTTPS URL (or HTTP localhost for local development/testing).
    Rejects malformed URLs, embedded userinfo/credentials, and unsafe schemes.
    Returns cleaned URL string if valid, or None if invalid or missing.
    """
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip().strip("'\"").strip()
    if not cleaned:
        return None
    try:
        parsed = urllib.parse.urlparse(cleaned)
        # Scheme must be https (or http strictly for local dev/testing)
        if parsed.scheme not in ("https", "http"):
            return None
        # Host/netloc must be present
        if not parsed.netloc:
            return None
        # Reject URLs containing credentials/userinfo (@)
        if "@" in parsed.netloc:
            return None
        return cleaned
    except Exception:
        return None


def load_config(env_path: Path | None = None) -> AppConfig:
    """
    Load and validate configuration from .env file.
    Does not print or leak credentials to logs.
    """
    if env_path is not None:
        load_dotenv(dotenv_path=env_path, override=True)
    else:
        load_dotenv(override=True)

    bot_token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    if not bot_token:
        bot_token = DEFAULT_BOT_TOKEN
        logger.info("TELEGRAM_BOT_TOKEN not set in environment; using embedded fallback default.")

    raw_admins = (os.getenv("TELEGRAM_ADMIN_IDS") or "").strip()
    if not raw_admins:
        legacy_admins = (os.getenv("ADMIN_IDS") or "").strip()
        if legacy_admins:
            raw_admins = legacy_admins
            logger.info("Using legacy ADMIN_IDS fallback; prefer canonical TELEGRAM_ADMIN_IDS.")
    if not raw_admins:
        raw_admins = DEFAULT_TELEGRAM_ADMIN_IDS
    admin_ids = parse_admin_ids(raw_admins)

    try:
        reward_paisa = int(os.getenv("DEFAULT_REWARD_BDT_PAISA", "6000"))
    except ValueError:
        reward_paisa = 6000

    try:
        min_payout = int(os.getenv("MIN_PAYOUT_BDT_PAISA", "5000"))
    except ValueError:
        min_payout = 5000

    try:
        usd_rate = float(os.getenv("DEFAULT_USD_BDT_RATE", "60.0"))
    except ValueError:
        usd_rate = 60.0

    default_lang = os.getenv("DEFAULT_LANGUAGE", "en").strip().lower()
    if default_lang not in ("bn", "en"):
        default_lang = "en"

    raw_port = (os.getenv("PORT") or "8080").strip() or "8080"
    try:
        port = int(raw_port)
        if not (1 <= port <= 65535):
            logger.warning("PORT '%s' is out of valid range (1-65535). Falling back to 8080.", raw_port)
            port = 8080
    except ValueError:
        logger.warning("Invalid PORT '%s'. Falling back to 8080.", raw_port)
        port = 8080

    # Google Play Service Account & Package Configuration
    # Precedence:
    # 1. GOOGLE_SERVICE_ACCOUNT_JSON (Direct inline JSON environment variable)
    # 2. GOOGLE_SERVICE_ACCOUNT_FILE / GOOGLE_APPLICATION_CREDENTIALS (Configured file path)
    # 3. Render Secret File mount auto-detect (/etc/secrets/google-service-account.json)
    # 4. Local development default (secrets/google-service-account.json)

    base_dir = Path(__file__).resolve().parent
    raw_g_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    raw_g_file = (
        os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE")
        or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        or ""
    ).strip()

    # Safe backward-compatible support for legacy GOOGLE_PLAY_SERVICE_ACCOUNT alias
    legacy_gp_sa = os.getenv("GOOGLE_PLAY_SERVICE_ACCOUNT", "").strip()
    if not raw_g_json and not raw_g_file and legacy_gp_sa:
        cleaned_legacy = legacy_gp_sa.strip("'\"")
        looks_like_json = cleaned_legacy.startswith("{")
        if not looks_like_json and len(cleaned_legacy) > 40 and "/" not in cleaned_legacy and "\\" not in cleaned_legacy:
            try:
                import base64
                if base64.b64decode(cleaned_legacy).decode("utf-8", errors="ignore").strip().startswith("{"):
                    looks_like_json = True
            except Exception:
                pass
        if looks_like_json:
            raw_g_json = legacy_gp_sa
            logger.info("Using legacy GOOGLE_PLAY_SERVICE_ACCOUNT JSON alias; prefer canonical GOOGLE_SERVICE_ACCOUNT_JSON.")
        else:
            raw_g_file = legacy_gp_sa
            logger.info("Using legacy GOOGLE_PLAY_SERVICE_ACCOUNT file alias; prefer canonical GOOGLE_SERVICE_ACCOUNT_FILE.")

    g_account_info: Optional[Dict[str, Any]] = None
    g_account_path: Optional[Path] = None
    g_source = "missing"

    if raw_g_json:
        cleaned_json = raw_g_json
        if (cleaned_json.startswith("'") and cleaned_json.endswith("'")) or (
            cleaned_json.startswith('"') and cleaned_json.endswith('"')
        ):
            cleaned_json = cleaned_json[1:-1].strip()

        if not cleaned_json.startswith("{") and len(cleaned_json) > 20:
            try:
                import base64
                decoded = base64.b64decode(cleaned_json).decode("utf-8")
                if decoded.strip().startswith("{"):
                    cleaned_json = decoded.strip()
            except Exception:
                pass

        try:
            parsed = json.loads(cleaned_json)
            if isinstance(parsed, str):
                try:
                    parsed = json.loads(parsed)
                except Exception:
                    pass

            if isinstance(parsed, dict) and ("client_email" in parsed or "private_key" in parsed or "type" in parsed):
                if "private_key" in parsed and isinstance(parsed["private_key"], str):
                    parsed["private_key"] = parsed["private_key"].replace("\\n", "\n")
                g_account_info = parsed
                g_source = "JSON environment variable"
                logger.info("Google Play credential source selected: JSON environment variable (GOOGLE_SERVICE_ACCOUNT_JSON).")
            else:
                logger.error("Configuration Error: GOOGLE_SERVICE_ACCOUNT_JSON is not a valid service account JSON object.")
        except json.JSONDecodeError as exc:
            logger.error("Configuration Error: Failed to parse GOOGLE_SERVICE_ACCOUNT_JSON: %s", exc.msg)

    # Resolve file sources
    render_default_secret = Path("/etc/secrets/google-service-account.json")
    local_default_secret = (base_dir / "secrets/google-service-account.json").resolve()
    local_root_service_account = (base_dir / "service_account.json").resolve()

    if raw_g_file:
        p = Path(raw_g_file)
        if not p.is_absolute() and not raw_g_file.startswith("/"):
            resolved_p = (base_dir / p).resolve()
        else:
            resolved_p = p
        g_account_path = resolved_p
        if g_account_info is None:
            if resolved_p.is_file():
                g_source = "configured file"
                logger.info("Google Play credential source selected: configured file (%s).", resolved_p.name)
            else:
                g_source = "missing"
                logger.warning("Google Play credential source: configured file specified (%s) but file does not exist.", resolved_p.name)
    elif render_default_secret.is_file():
        g_account_path = render_default_secret
        if g_account_info is None:
            g_source = "configured file"
            logger.info("Google Play credential source selected: configured file (Render secret file at /etc/secrets/google-service-account.json).")
    elif local_default_secret.is_file():
        g_account_path = local_default_secret
        if g_account_info is None:
            g_source = "local default"
            logger.info("Google Play credential source selected: local default (secrets/google-service-account.json).")
    elif local_root_service_account.is_file():
        g_account_path = local_root_service_account
        if g_account_info is None:
            g_source = "local default"
            try:
                parsed_local = json.loads(local_root_service_account.read_text(encoding="utf-8"))
                if isinstance(parsed_local, dict) and ("client_email" in parsed_local or "private_key" in parsed_local or "type" in parsed_local):
                    if "private_key" in parsed_local and isinstance(parsed_local["private_key"], str):
                        parsed_local["private_key"] = parsed_local["private_key"].replace("\\n", "\n")
                    g_account_info = parsed_local
            except Exception as exc:
                logger.warning("Could not parse local service_account.json: %s", exc)
            logger.info("Google Play credential source selected: local default (service_account.json).")
    else:
        g_account_path = local_default_secret
        if g_account_info is None:
            g_source = "missing"
            logger.info("Google Play credential source selected: missing (no credentials configured).")

    raw_owned = (
        os.getenv("GOOGLE_PLAY_OWNED_PACKAGES") or DEFAULT_GOOGLE_PLAY_OWNED_PACKAGES
    ).strip() or DEFAULT_GOOGLE_PLAY_OWNED_PACKAGES
    owned_packages = {p.strip() for p in raw_owned.split(",") if p.strip()}

    raw_skus = os.getenv("GOOGLE_PLAY_ALLOWED_SKUS", "").strip()
    allowed_skus = {s.strip() for s in raw_skus.split(",") if s.strip()}

    auto_verify_raw = os.getenv("ENABLE_GOOGLE_PLAY_VERIFICATION")
    if auto_verify_raw is None:
        auto_verify_raw = os.getenv("GOOGLE_PLAY_AUTO_VERIFY", "true")
    auto_verify = auto_verify_raw.strip().lower() not in ("false", "0", "no", "off")

    env_channel_url = os.getenv("OFFICIAL_CHANNEL_URL")
    if env_channel_url is not None:
        cleaned_env_url = env_channel_url.strip().strip("'\"").strip()
        if not cleaned_env_url:
            raise ValueError(
                "Configuration Error: OFFICIAL_CHANNEL_URL is set but empty in environment."
            )
        canonical_channel_url, derived_channel_user = parse_telegram_channel_url(cleaned_env_url)
    else:
        canonical_channel_url = DEFAULT_OFFICIAL_CHANNEL_URL
        derived_channel_user = DEFAULT_OFFICIAL_CHANNEL_USERNAME
        logger.info(
            "OFFICIAL_CHANNEL_URL not set in environment; using default: %s (%s)",
            canonical_channel_url,
            derived_channel_user,
        )

    explicit_user = os.getenv("OFFICIAL_CHANNEL_USERNAME", "").strip()
    if explicit_user:
        if not explicit_user.startswith("@") and not explicit_user.startswith("-"):
            explicit_user = f"@{explicit_user}"
        raw_channel_user = explicit_user
    else:
        raw_channel_user = derived_channel_user

    raw_channel_url = canonical_channel_url
    raw_channel_id = os.getenv("OFFICIAL_CHANNEL_ID", "").strip() or None

    # Feature Flags & External Integration Configuration
    enable_admin_panel = _parse_bool_env("ENABLE_ADMIN_PANEL", default=True)
    enable_admin_api = _parse_bool_env("ENABLE_ADMIN_API", default=True)

    use_fs_raw = os.getenv("ENABLE_FIRESTORE")
    if use_fs_raw is None:
        use_fs_raw = os.getenv("USE_FIRESTORE", "false")
    enable_firestore = use_fs_raw.strip().lower() in ("true", "1", "yes", "on", "enable", "enabled")

    enable_referral = _parse_bool_env("ENABLE_REFERRAL", default=True)
    enable_rewards = _parse_bool_env("ENABLE_REWARDS", default=True)
    enable_withdrawals = _parse_bool_env("ENABLE_WITHDRAWALS", default=True)
    enable_payment_methods = _parse_bool_env("ENABLE_PAYMENT_METHODS", default=True)
    enable_channel_guard = _parse_bool_env("ENABLE_CHANNEL_GUARD", default=True)
    webhook_mode = _parse_bool_env("WEBHOOK_MODE", default=False)
    webhook_secret = (
        os.getenv("TELEGRAM_WEBHOOK_SECRET")
        or os.getenv("WEBHOOK_SECRET_TOKEN")
        or DEFAULT_TELEGRAM_WEBHOOK_SECRET
    ).strip() or DEFAULT_TELEGRAM_WEBHOOK_SECRET

    broadcast_live_enabled = _parse_bool_env("BROADCAST_LIVE_ENABLED", default=True)
    if os.getenv("BROADCAST_LIVE_ENABLED") is None:
        os.environ["BROADCAST_LIVE_ENABLED"] = "true" if broadcast_live_enabled else "false"

    hf_backup_repo = (os.getenv("HF_BACKUP_REPO") or "").strip() or DEFAULT_HF_BACKUP_REPO
    if not (os.getenv("HF_BACKUP_REPO") or "").strip():
        os.environ["HF_BACKUP_REPO"] = hf_backup_repo

    hf_token = (os.getenv("HF_TOKEN") or "").strip() or DEFAULT_HF_TOKEN
    if hf_token and not (os.getenv("HF_TOKEN") or "").strip():
        os.environ["HF_TOKEN"] = hf_token

    raw_lease = os.getenv("WEBHOOK_LEASE_SECONDS", "65").strip()
    try:
        lease_sec = int(raw_lease)
        if not (15 <= lease_sec <= 600):
            lease_sec = 65
    except ValueError:
        lease_sec = 65

    admin_dist = os.getenv("ADMIN_WEB_DIST_DIR", "").strip() or None
    raw_admin_webapp = (
        os.getenv("ADMIN_WEBAPP_URL")
        or os.getenv("ADMIN_MINI_APP_URL")
        or DEFAULT_ADMIN_WEBAPP_URL
    ).strip() or DEFAULT_ADMIN_WEBAPP_URL
    admin_webapp_url = validate_admin_webapp_url(raw_admin_webapp)
    firebase_proj = (os.getenv("FIREBASE_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT") or "sheikh-ibrahim-playorderbot").strip()

    def _parse_float_env(env_name: str, default: float) -> float:
        val = os.getenv(env_name)
        if val is None:
            return default
        try:
            parsed = float(val.strip())
            return parsed if parsed > 0 else default
        except ValueError:
            return default

    tg_connect_timeout = _parse_float_env("TELEGRAM_CONNECT_TIMEOUT", 15.0)
    tg_read_timeout = _parse_float_env("TELEGRAM_READ_TIMEOUT", 20.0)
    tg_write_timeout = _parse_float_env("TELEGRAM_WRITE_TIMEOUT", 20.0)
    tg_pool_timeout = _parse_float_env("TELEGRAM_POOL_TIMEOUT", 10.0)

    # Extended Centralized Configuration (Foundation Alignment)
    raw_super = (os.getenv("SUPER_ADMIN_IDS") or "").strip()
    super_admin_ids = parse_admin_ids(raw_super)

    try:
        max_payout = int(os.getenv("MAX_PAYOUT_BDT_PAISA", "2500000"))
        if max_payout < min_payout:
            max_payout = min_payout
    except ValueError:
        max_payout = 2500000

    currency_code = (os.getenv("SYSTEM_CURRENCY_CODE") or os.getenv("CURRENCY_CODE") or "BDT").strip().upper() or "BDT"
    currency_symbol = (os.getenv("SYSTEM_CURRENCY_SYMBOL") or os.getenv("CURRENCY_SYMBOL") or "৳").strip() or "৳"

    try:
        eligibility_days = int(os.getenv("ORDER_ELIGIBILITY_DAYS", "60"))
        if not (1 <= eligibility_days <= 365):
            eligibility_days = 60
    except ValueError:
        eligibility_days = 60

    try:
        gpc_threshold = float(os.getenv("GPC_COUPON_THRESHOLD_USD", "0.20"))
        if gpc_threshold < 0:
            gpc_threshold = 0.20
    except ValueError:
        gpc_threshold = 0.20

    try:
        usdt_rate = float(os.getenv("BINANCE_USDT_BDT_RATE", "129.0"))
        if usdt_rate <= 0:
            usdt_rate = 129.0
    except ValueError:
        usdt_rate = 129.0

    collection_prefix = os.getenv("FIRESTORE_COLLECTION_PREFIX", "").strip()
    maintenance_mode = _parse_bool_env("MAINTENANCE_MODE", default=False)

    session_idle_timeout = _parse_float_env("SESSION_IDLE_TIMEOUT", 604800.0)
    session_absolute_cap = _parse_float_env("SESSION_ABSOLUTE_CAP", 7776000.0)

    try:
        lockout_attempts = int(os.getenv("LOCKOUT_MAX_ATTEMPTS", "5"))
        if not (3 <= lockout_attempts <= 20):
            lockout_attempts = 5
    except ValueError:
        lockout_attempts = 5

    try:
        lockout_seconds = int(os.getenv("LOCKOUT_DURATION_SECONDS", "60"))
        if lockout_seconds < 10:
            lockout_seconds = 60
    except ValueError:
        lockout_seconds = 60

    try:
        reveal_capacity = int(os.getenv("REVEAL_RATE_LIMIT_CAPACITY", "30"))
        if not (5 <= reveal_capacity <= 200):
            reveal_capacity = 30
    except ValueError:
        reveal_capacity = 30

    dashboard_cache_ttl = _parse_float_env("DASHBOARD_CACHE_TTL", 30.0)

    try:
        pag_default = int(os.getenv("PAGINATION_DEFAULT_LIMIT", "20"))
        if not (1 <= pag_default <= 100):
            pag_default = 20
    except ValueError:
        pag_default = 20

    try:
        pag_max = int(os.getenv("PAGINATION_MAX_LIMIT", "100"))
        if pag_max < pag_default:
            pag_max = 100
    except ValueError:
        pag_max = 100

    try:
        broadcast_rate = int(os.getenv("BROADCAST_RATE_LIMIT_PER_SEC", "25"))
        if not (1 <= broadcast_rate <= 30):
            broadcast_rate = 25
    except ValueError:
        broadcast_rate = 25

    raw_disabled_rails = os.getenv("DISABLED_PAYMENT_RAILS", "CellFin").strip()
    disabled_rails = {r.strip() for r in raw_disabled_rails.split(",") if r.strip()}

    raw_supported_rails = os.getenv("SUPPORTED_PAYMENT_RAILS", "bKash,Nagad,Bank,Binance").strip()
    supported_rails = {r.strip() for r in raw_supported_rails.split(",") if r.strip()}

    return AppConfig(
        bot_token=bot_token,
        admin_ids=admin_ids,
        super_admin_ids=super_admin_ids,
        port=port,
        google_service_account_path=g_account_path,
        google_service_account_info=g_account_info,
        google_service_account_source=g_source,
        owned_package_names=owned_packages,
        allowed_product_skus=allowed_skus,
        google_play_auto_verify=auto_verify,
        default_reward_bdt_paisa=reward_paisa,
        min_payout_bdt_paisa=min_payout,
        max_payout_bdt_paisa=max_payout,
        currency_code=currency_code,
        currency_symbol=currency_symbol,
        order_eligibility_days=eligibility_days,
        gpc_coupon_threshold_usd=gpc_threshold,
        default_usd_bdt_rate=usd_rate,
        binance_usdt_bdt_rate=usdt_rate,
        default_language=default_lang,
        bot_display_name=get_bot_display_name(),
        enforce_english=os.getenv("ENFORCE_ENGLISH", "true").strip().lower() in ("1", "true", "yes", "on"),
        official_channel_username=raw_channel_user,
        official_channel_url=raw_channel_url,
        official_channel_id=raw_channel_id,
        enable_admin_panel=enable_admin_panel,
        enable_admin_api=enable_admin_api,
        enable_google_play_verification=auto_verify,
        enable_firestore=enable_firestore,
        enable_referral=enable_referral,
        enable_rewards=enable_rewards,
        enable_withdrawals=enable_withdrawals,
        enable_payment_methods=enable_payment_methods,
        enable_channel_guard=enable_channel_guard,
        maintenance_mode=maintenance_mode,
        broadcast_live_enabled=broadcast_live_enabled,
        hf_backup_repo=hf_backup_repo,
        hf_token=hf_token,
        webhook_mode=webhook_mode,
        webhook_secret=webhook_secret,
        webhook_lease_seconds=lease_sec,
        admin_web_dist_dir=admin_dist,
        admin_webapp_url=admin_webapp_url,
        firebase_project_id=firebase_proj,
        collection_prefix=collection_prefix,
        session_idle_timeout_seconds=session_idle_timeout,
        session_absolute_cap_seconds=session_absolute_cap,
        password_max_attempts=lockout_attempts,
        password_lockout_seconds=lockout_seconds,
        reveal_rate_limit_capacity=reveal_capacity,
        dashboard_cache_ttl_seconds=dashboard_cache_ttl,
        pagination_default_limit=pag_default,
        pagination_max_limit=pag_max,
        broadcast_rate_limit_per_second=broadcast_rate,
        telegram_connect_timeout=tg_connect_timeout,
        telegram_read_timeout=tg_read_timeout,
        telegram_write_timeout=tg_write_timeout,
        telegram_pool_timeout=tg_pool_timeout,
        disabled_payment_rails=disabled_rails,
        supported_payment_rails=supported_rails,
    )


# Thread-safe Singleton Management
_GLOBAL_CONFIG: Optional[AppConfig] = None
_CONFIG_LOCK = threading.Lock()


def get_config(reload: bool = False, env_path: Optional[Path] = None) -> AppConfig:
    """
    Returns the singleton AppConfig instance.
    Loads and caches on first call. Thread-safe.
    """
    global _GLOBAL_CONFIG
    if _GLOBAL_CONFIG is None or reload:
        with _CONFIG_LOCK:
            if _GLOBAL_CONFIG is None or reload:
                _GLOBAL_CONFIG = load_config(env_path=env_path)
    return _GLOBAL_CONFIG


def set_config(config: AppConfig) -> None:
    """Explicitly injects or overrides singleton configuration (primarily for testing)."""
    global _GLOBAL_CONFIG
    with _CONFIG_LOCK:
        _GLOBAL_CONFIG = config


def reset_config() -> None:
    """Resets the singleton configuration instance so the next get_config() reloads."""
    global _GLOBAL_CONFIG
    with _CONFIG_LOCK:
        _GLOBAL_CONFIG = None

