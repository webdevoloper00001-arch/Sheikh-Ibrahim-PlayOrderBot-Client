"""
Configuration module for PlayOrderBot.

Loads environment variables safely via python-dotenv, validates required values,
and exposes strongly typed configuration settings.
Credentials and secrets are strictly protected from accidental logging.
"""

from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import re
from typing import Any, Dict, Optional, Set, Tuple
import urllib.parse
from dotenv import load_dotenv

logger = logging.getLogger("PlayOrderBot.Config")

DEFAULT_OFFICIAL_CHANNEL_URL: str = "https://t.me/saimbot556"
DEFAULT_OFFICIAL_CHANNEL_USERNAME: str = "@saimbot556"

VALID_TELEGRAM_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,32}$")
RESERVED_TELEGRAM_ROUTES = {
    "joinchat", "share", "addstickers", "addemoji", "iv",
    "contact", "proxy", "socks", "setlanguage", "c", "login", "invoice", "s"
}


def parse_telegram_channel_url(
    raw_url: Optional[str],
    default_url: Optional[str] = DEFAULT_OFFICIAL_CHANNEL_URL,
) -> Tuple[str, str]:
    """
    Parses and validates a Telegram channel URL, deriving its canonical URL and username.

    Supported formats:
        - https://t.me/channelname
        - https://t.me/channelname/
        - http://t.me/channelname (normalized to https)
        - https://telegram.me/channelname
        - t.me/channelname (normalized to https://t.me/channelname)
        - @channelname (normalized to https://t.me/channelname)

    Returns:
        Tuple[str, str]: (canonical_url, channel_username)
        e.g. ("https://t.me/saimbot556", "@saimbot556")

    Raises:
        ValueError: If raw_url is missing (when default_url is None) or is an invalid URL format.
    """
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

    # Handle handle-only input like "@saimbot556" or "saimbot556"
    if cleaned.startswith("@"):
        uname = cleaned.lstrip("@").strip()
        if not VALID_TELEGRAM_USERNAME_RE.match(uname) or uname.lower() in RESERVED_TELEGRAM_ROUTES:
            raise ValueError(f"Invalid Telegram channel username format: '{cleaned}'")
        return f"https://t.me/{uname}", f"@{uname}"

    # Ensure URL scheme for parsing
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

    # Reject multi-segment paths, e.g. /saimbot556/extra or /joinchat/xyz or /+xyz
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
            f"Invalid Telegram channel URL '{raw_url}': channel username '{channel_name}' contains invalid characters or length."
        )

    canonical_url = f"https://t.me/{channel_name}"
    channel_username = f"@{channel_name}"
    return canonical_url, channel_username


@dataclass(frozen=True)
class AppConfig:
    """Strongly-typed application configuration."""
    bot_token: str
    admin_ids: Set[int] = field(default_factory=set)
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
    min_payout_bdt_paisa: int = 30000     # 300.00 BDT
    default_usd_bdt_rate: float = 60.0    # 1 USD = 60 BDT
    default_language: str = "en"          # Default UI language: 'en' or 'bn'
    official_channel_username: str = DEFAULT_OFFICIAL_CHANNEL_USERNAME
    official_channel_url: str = DEFAULT_OFFICIAL_CHANNEL_URL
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
    webhook_mode: bool = False
    webhook_secret: str = ""
    webhook_lease_seconds: int = 65
    admin_web_dist_dir: Optional[str] = None
    admin_webapp_url: Optional[str] = None
    firebase_project_id: str = "playorderbot-a371b"
    telegram_connect_timeout: float = 15.0
    telegram_read_timeout: float = 20.0
    telegram_write_timeout: float = 20.0
    telegram_pool_timeout: float = 10.0

    def is_feature_enabled(self, feature_name: str) -> bool:
        """Check whether a specific named feature flag is enabled."""
        norm = feature_name.strip().lower().replace("-", "_")
        attr_name = norm if norm.startswith("enable_") else f"enable_{norm}"
        return bool(getattr(self, attr_name, False))

    def get_admin_webapp_url(self) -> Optional[str]:
        """Returns validated Admin Mini App URL, or None if missing or invalid."""
        return validate_admin_webapp_url(self.admin_webapp_url)

    def __post_init__(self) -> None:
        object.__setattr__(self, "data_dir", self.base_dir / "data")
        object.__setattr__(self, "database_path", self.data_dir / "playorderbot.db")
        object.__setattr__(self, "evidence_dir", self.data_dir / "evidence")

    def is_admin(self, telegram_id: Any) -> bool:
        """Check if a given numeric or string Telegram ID belongs to an administrator."""
        if telegram_id is None:
            return False
        try:
            return int(telegram_id) in self.admin_ids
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
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.evidence_dir.mkdir(parents=True, exist_ok=True)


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

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not bot_token:
        raise ValueError("Configuration Error: TELEGRAM_BOT_TOKEN is missing or empty in environment.")

    raw_admins = (os.getenv("TELEGRAM_ADMIN_IDS") or "").strip()
    if not raw_admins:
        legacy_admins = (os.getenv("ADMIN_IDS") or "").strip()
        if legacy_admins:
            raw_admins = legacy_admins
            logger.info("Using legacy ADMIN_IDS fallback; prefer canonical TELEGRAM_ADMIN_IDS.")
    admin_ids = parse_admin_ids(raw_admins)

    try:
        reward_paisa = int(os.getenv("DEFAULT_REWARD_BDT_PAISA", "6000"))
    except ValueError:
        reward_paisa = 6000

    try:
        min_payout = int(os.getenv("MIN_PAYOUT_BDT_PAISA", "30000"))
    except ValueError:
        min_payout = 30000

    try:
        usd_rate = float(os.getenv("DEFAULT_USD_BDT_RATE", "60.0"))
    except ValueError:
        usd_rate = 60.0

    default_lang = os.getenv("DEFAULT_LANGUAGE", "en").strip().lower()
    if default_lang not in ("bn", "en"):
        default_lang = "en"

    raw_port = os.getenv("PORT", "8080").strip()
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
    else:
        g_account_path = local_default_secret
        if g_account_info is None:
            if local_default_secret.is_file():
                g_source = "local default"
                logger.info("Google Play credential source selected: local default (secrets/google-service-account.json).")
            else:
                g_source = "missing"
                logger.info("Google Play credential source selected: missing (no credentials configured).")

    raw_owned = os.getenv("GOOGLE_PLAY_OWNED_PACKAGES", "com.imagefiletoolkit.image_file_toolkit,com.serenebyte.popshot").strip()
    owned_packages = {p.strip() for p in raw_owned.split(",") if p.strip()}

    raw_skus = os.getenv("GOOGLE_PLAY_ALLOWED_SKUS", "").strip()
    allowed_skus = {s.strip() for s in raw_skus.split(",") if s.strip()}

    auto_verify_raw = os.getenv("ENABLE_GOOGLE_PLAY_VERIFICATION")
    if auto_verify_raw is None:
        auto_verify_raw = os.getenv("GOOGLE_PLAY_AUTO_VERIFY", "true")
    auto_verify = auto_verify_raw.strip().lower() not in ("false", "0", "no", "off")

    # Official Telegram Channel configuration
    # Single environment variable OFFICIAL_CHANNEL_URL drives both join button URL and derived username.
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

    # Optional override for channel username if explicitly set in environment, otherwise derived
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
    webhook_secret = (os.getenv("TELEGRAM_WEBHOOK_SECRET") or os.getenv("WEBHOOK_SECRET_TOKEN") or "").strip()

    raw_lease = os.getenv("WEBHOOK_LEASE_SECONDS", "65").strip()
    try:
        lease_sec = int(raw_lease)
        if not (15 <= lease_sec <= 600):
            lease_sec = 65
    except ValueError:
        lease_sec = 65

    admin_dist = os.getenv("ADMIN_WEB_DIST_DIR", "").strip() or None
    raw_admin_webapp = (os.getenv("ADMIN_WEBAPP_URL") or os.getenv("ADMIN_MINI_APP_URL") or "").strip()
    admin_webapp_url = validate_admin_webapp_url(raw_admin_webapp)
    firebase_proj = (os.getenv("FIREBASE_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT") or "playorderbot-a371b").strip()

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

    return AppConfig(
        bot_token=bot_token,
        admin_ids=admin_ids,
        port=port,
        google_service_account_path=g_account_path,
        google_service_account_info=g_account_info,
        google_service_account_source=g_source,
        owned_package_names=owned_packages,
        allowed_product_skus=allowed_skus,
        google_play_auto_verify=auto_verify,
        default_reward_bdt_paisa=reward_paisa,
        min_payout_bdt_paisa=min_payout,
        default_usd_bdt_rate=usd_rate,
        default_language=default_lang,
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
        webhook_mode=webhook_mode,
        webhook_secret=webhook_secret,
        webhook_lease_seconds=lease_sec,
        admin_web_dist_dir=admin_dist,
        admin_webapp_url=admin_webapp_url,
        firebase_project_id=firebase_proj,
        telegram_connect_timeout=tg_connect_timeout,
        telegram_read_timeout=tg_read_timeout,
        telegram_write_timeout=tg_write_timeout,
        telegram_pool_timeout=tg_pool_timeout,
    )

