"""Local-only API client. Persist usage and model outputs without credentials."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import json
import os
import time
from base64 import b64encode
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from crystal_editor.llm.api_config import live_config


# ===========================================================
#                   Redirect & Proxy Policy
# ===========================================================
class Direct(HTTPRedirectHandler):
    """Block redirects for authenticated model requests."""

    def redirect_request(self, *args, **kwargs):
        """Decline redirection to keep credentials at the configured endpoint."""
        return None


class ExplicitProxy(ProxyHandler):
    """Route HTTPS through the configured tunnel even if NO_PROXY is inherited."""

    def proxy_open(self, req, proxy, scheme):
        """Set the CONNECT destination without consulting system proxy exclusions."""
        parts = urlsplit(proxy)
        if parts.username is not None:
            credentials = unquote(parts.username) + ":" + unquote(parts.password or "")
            token = b64encode(credentials.encode()).decode("ascii")
            req.add_unredirected_header("Proxy-Authorization", "Basic " + token)
        req.set_proxy(parts.netloc.rsplit("@", 1)[-1], parts.scheme)


def proxy_handler():
    """Ignore ambient proxies and use only the explicitly configured HTTPS route."""
    proxy = os.environ.get("CRYSTAL_HTTPS_PROXY", "").strip()
    if not proxy:
        return ProxyHandler({})
    if "://" not in proxy:
        proxy = "http://" + proxy
    parts = urlsplit(proxy)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.port == 0
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or any(ch.isspace() for ch in proxy)
    ):
        raise ValueError(
            "Invalid CRYSTAL_HTTPS_PROXY. Use an HTTP(S) proxy host and port."
        )
    return ExplicitProxy({"https": proxy.rstrip("/")})


# ===========================================================
#                  Strict Responses Requests
# ===========================================================
def request(
    prompt,
    route,
    limit=3400,
    timeout=155,
    *,
    idempotency=None,
    expected=None,
    text_format=None,
    paired_effort=None,
):
    """Send one strict Responses request and redact secrets from the receipt.

    Args:
        prompt: Ordered Responses input messages.
        route: Required Responses endpoint name.
        limit: Maximum output tokens.
        timeout: Transport timeout in seconds.
        idempotency: Optional retry identity.
        expected: Model and effort pinned to the run.
        text_format: Strict JSON schema for the response.
        paired_effort: Effort required by a paired request.

    Returns:
        A redacted receipt with timing, usage and output or error metadata.

    Raises:
        ValueError: The route, schema or model configuration is inconsistent.
    """
    if (
        route != "responses"
        or not isinstance(prompt, list)
        or not text_format
        or not text_format.get("strict")
        or text_format.get("type") != "json_schema"
    ):
        raise ValueError("Strict Responses messages required")
    cfg = live_config(require_https=True)
    url = cfg["API_BASE_URL"]
    effort = cfg["REASONING_EFFORT"]
    if paired_effort is not None and paired_effort != effort:
        raise ValueError("Configured effort changed")
    if expected is not None and (cfg["MODEL"], effort) != expected:
        raise ValueError("Run settings changed before dispatch")
    # 显式断点与 30m 缓存期限同时传递，后续请求沿用原消息顺序。
    body = {
        "model": cfg["MODEL"],
        "text": {"format": text_format},
        "input": prompt,
        "max_output_tokens": limit,
        "store": False,
        "prompt_cache_options": {"mode": "explicit", "ttl": "30m"},
        "service_tier": "default",
        "reasoning": {"effort": effort},
    }
    req = Request(
        url + "/" + route,
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + cfg["API_KEY"],
            **({"Idempotency-Key": idempotency} if idempotency else {}),
        },
    )
    opener = build_opener(proxy_handler(), Direct)
    start = time.monotonic()
    row = {
        "route": route,
        "effort": effort,
        "model": cfg["MODEL"],
        "limit": limit,
        "time": time.time(),
        "text": "",
        "tokens": None,
    }
    try:
        with opener.open(req, timeout=timeout) as response:
            row["http"] = response.status
            data = json.load(response)
        usage = data.get("usage") or {}
        row.update(
            served=data.get("model"), tokens=usage.get("total_tokens"), usage=usage
        )
        text = "".join(
            p.get("text", "")
            for t in data.get("output", [])
            for p in t.get("content", [])
            if p.get("type") == "output_text"
        )
        row["status"] = data.get("status")
        row["service_tier"] = data.get("service_tier")
        details = data.get("incomplete_details")
        row["incomplete_details"] = json.loads(
            json.dumps(details).replace(cfg["API_KEY"], "[redacted]")
        )
        row["incomplete"] = bool(details)
        row["text"] = text.replace(cfg["API_KEY"], "[redacted]")
    except HTTPError as exc:
        row.update(http=exc.code, error="HTTPError")
        if exc.code == 429 and exc.headers:
            after = exc.headers.get("Retry-After", "")
            if after.isdecimal() and len(after) <= 6:
                row["retry_after_s"] = int(after)
        try:
            data = json.load(exc)
            if exc.code == 429 and isinstance(data, dict) and data.get("usage"):
                row["usage"] = (
                    True  # A rate rejection with reported usage is unsafe to retry.
                )
            err = data["error"]
            for field in ("code", "param"):
                value = err.get(field)
                row[field] = (
                    value.replace(cfg["API_KEY"], "[redacted]")[:120]
                    if isinstance(value, str)
                    else None
                )
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            # 错误响应缺少结构化字段时只保留 HTTP 元数据，避免泄露正文。
            row["code"] = None
    except Exception as exc:  # noqa: BLE001 - keep only the class name, never service content
        row.update(error=type(exc).__name__)
    return dict(row, seconds=round(time.monotonic() - start, 3))
