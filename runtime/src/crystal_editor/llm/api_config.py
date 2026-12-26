"""Local API options shared by the setup CLI and the request gateway."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from crystal_editor import REPO_ROOT
from crystal_editor.llm.editor_budget import priced_model


# ===========================================================
#                Configuration Keys & Defaults
# ===========================================================
ENV_FILE = REPO_ROOT / ".api.env"
REQUIRED_KEYS = ("API_BASE_URL", "MODEL", "API_KEY")
KEYS = (*REQUIRED_KEYS, "REASONING_EFFORT")
LIVE_KEYS = (*KEYS, "CRYSTAL_HTTPS_PROXY")
EFFORTS = ("low", "medium")


# ===========================================================
#                       Input Validation
# ===========================================================
def normalize_effort(raw: str | None) -> str:
    """Validate the shared setup, gateway and live search effort."""
    value = (raw or "").strip().lower() or "low"
    if value not in EFFORTS:
        raise ValueError("REASONING_EFFORT must be one of " + ", ".join(EFFORTS))
    return value


def read_env_file(path: Path = ENV_FILE) -> dict[str, str]:
    """Read allowlisted KEY=VALUE entries from a local .api.env file.

    Args:
        path: Path to the local API environment file.

    Returns:
        Dictionary containing any present keys from KEYS.
    """
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if key in KEYS:
            # 密钥中的特殊字符按原文保留，避免经过 shell 展开。
            values[key] = val.strip()
    return values


def normalize_base_url(raw: str) -> tuple[str, bool]:
    """Validate and normalize an HTTP(S) API base URL.

    Args:
        raw: Raw URL string provided by the user.

    Returns:
        Tuple of (normalized_url, stripped_responses_suffix).

    Raises:
        ValueError: If the URL is empty, contains control characters, or lacks http(s) host.
    """
    value = raw.strip()
    if not value or "\n" in value or "\r" in value:
        raise ValueError("API_BASE_URL must be a single non-empty line.")
    parsed = urlparse(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("API_BASE_URL must start with https:// and include a host.")
    cleaned = value.rstrip("/")
    stripped = False
    # 网关会自行追加接口路径，配置只保留服务根地址。
    if cleaned.endswith("/responses"):
        cleaned = cleaned[: -len("/responses")].rstrip("/")
        stripped = True
    return cleaned, stripped


def validate_single_line(name: str, raw: str) -> str:
    """Validate that a required setting is a single non-empty line.

    Args:
        name: Setting name for error reporting.
        raw: Raw string value.

    Returns:
        Stripped setting value.

    Raises:
        ValueError: If empty or multi-line.
    """
    value = raw.strip()
    if not value or "\n" in value or "\r" in value:
        raise ValueError(f"{name} must be a single non-empty line.")
    return value


def mask_secret(secret: str) -> str:
    """Mask a secret key for terminal display without revealing its prefix or body.

    Args:
        secret: Raw secret string.

    Returns:
        Masked string suitable for logs or terminal output.
    """
    if not secret:
        return "(not set)"
    return "****"


# ===========================================================
#                     Storage & Precedence
# ===========================================================
def write_env_file(values: dict[str, str], path: Path = ENV_FILE) -> None:
    """Atomically write API settings to .api.env with owner-only (0600) permissions.

    Args:
        values: Mapping containing API_BASE_URL, MODEL, and API_KEY.
        path: Target file path.
    """
    required = {
        name: validate_single_line(name, values[name]) for name in REQUIRED_KEYS
    }
    lines = [
        "# Local external LLM API configuration (gitignored, mode 0600).",
        "# Non-empty environment variables override these settings for live runs.",
        *(f"{key}={value}" for key, value in required.items()),
        f"REASONING_EFFORT={normalize_effort(values.get('REASONING_EFFORT'))}",
        "",
    ]
    payload = "\n".join(lines).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    # 临时文件先限制为仅本人可读写，再写入密钥。
    fd, tmp_name = tempfile.mkstemp(prefix=".api.env.tmp.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        os.chmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_path, path)
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def effective_config(path: Path | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """Resolve effective API settings with environment variables taking precedence over .api.env.

    Args:
        path: Local .api.env file path.

    Returns:
        Tuple of (values, sources). Sources are env, file, default or unset.
    """
    saved = read_env_file(ENV_FILE if path is None else path)
    effective: dict[str, str] = {}
    sources: dict[str, str] = {}
    for key in KEYS:
        env_val = os.environ.get(key, "").strip()
        if env_val:
            effective[key] = env_val
            sources[key] = "env"
        elif saved.get(key):
            effective[key] = saved[key]
            sources[key] = "file"
        else:
            effective[key] = ""
            sources[key] = "unset"
    if not effective["REASONING_EFFORT"]:
        sources["REASONING_EFFORT"] = "default"
    effective["REASONING_EFFORT"] = normalize_effort(effective["REASONING_EFFORT"])
    return effective, sources


def live_config(*, require_https: bool = False) -> dict[str, str]:
    """Resolve only the settings needed by a paid API client."""
    cfg, _ = effective_config()
    values = {name: validate_single_line(name, cfg[name]) for name in REQUIRED_KEYS}
    priced_model(values["MODEL"])
    values["API_BASE_URL"], _ = normalize_base_url(values["API_BASE_URL"])
    if require_https and not values["API_BASE_URL"].startswith("https://"):
        raise ValueError("Model access requires an HTTPS endpoint")
    values["REASONING_EFFORT"] = normalize_effort(cfg.get("REASONING_EFFORT"))
    return values


# ===========================================================
#                 Offline Credential Isolation
# ===========================================================
def offline_env(env=None):
    """Strip model settings from a subprocess without changing the controller."""
    return {
        k: v for k, v in (os.environ if env is None else env).items() if k not in LIVE_KEYS
    }


def clear_api_env() -> None:
    """Remove inherited API settings before running non-model tasks."""
    for key in LIVE_KEYS:
        os.environ.pop(key, None)
