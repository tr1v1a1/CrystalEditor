"""Configure, inspect, clear, or test local external LLM API settings (.api.env)."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import argparse
import getpass
import json
import os
import stat
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime/src"))
from crystal_editor.llm.api_config import (
    EFFORTS,
    ENV_FILE,
    KEYS,
    REQUIRED_KEYS,
    effective_config,
    mask_secret,
    normalize_base_url,
    normalize_effort,
    read_env_file,
    validate_single_line,
    write_env_file,
)
from crystal_editor.llm.editor_budget import invoice
from crystal_editor.llm.gateway import request


# ===========================================================
#                  Explicit Connection Probe
# ===========================================================
def test_connection(timeout: int = 60) -> None:
    """Probe the live gateway once and reconcile its cache and billing receipt."""
    # A stable, non-scientific prefix crosses the 1,024-token cache threshold.
    prefix = (
        "This is a cache preflight. Ignore the numbered markers and follow the user.\n"
        + " ".join(map(str, range(600)))
    )
    prompt = [
        {
            "role": role,
            "content": [
                {
                    "type": "input_text",
                    "text": text,
                    "prompt_cache_breakpoint": {"mode": "explicit"},
                }
            ],
        }
        for role, text in (
            ("developer", prefix),
            ("user", 'Return only {"edits":["probe"]}.'),
        )
    ]
    fmt = {
        "type": "json_schema",
        "name": "crystal_edits",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["edits"],
            "properties": {
                "edits": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 1,
                    "items": {"type": "string", "enum": ["probe"]},
                }
            },
        },
    }
    row = request(prompt, "responses", limit=1024, timeout=timeout, text_format=fmt)
    if row.get("http") != 200 or row.get("error"):
        raise RuntimeError(
            f"Explicit 30m cache probe failed (HTTP {row.get('http')}, "
            f"{row.get('error')}, parameter={row.get('param')})"
        )
    if row.get("status") != "completed" or row["incomplete"]:
        raise RuntimeError("Probe response did not complete")
    try:
        bill = invoice(row, requested=row["model"])
    except (KeyError, TypeError) as exc:
        raise RuntimeError(
            f"Missing or malformed 30m cache billing fields: {exc}"
        ) from exc
    if not (bill["ttl_30m"] or bill["cached"]):
        raise RuntimeError("No explicit 30m cache write or read reported for the probe")
    if bill["output"] > row["limit"]:
        raise RuntimeError("Probe exceeded its output token limit")
    try:
        parsed = json.loads(row["text"])
    except json.JSONDecodeError as exc:
        raise RuntimeError("Probe output is not valid JSON") from exc
    if parsed != {"edits": ["probe"]}:
        raise RuntimeError("Unexpected structured probe output")
    print(
        f"API TEST OK: HTTP 200 | model={row['served']} | total_tokens={row['tokens']} | "
        f"ttl_30m_tokens={bill['ttl_30m']} | cached={bill['cached']} | "
        f"reasoning={row['effort']} | elapsed={row['seconds']:.2f}s"
    )


# ===========================================================
#              Local Settings & Interactive Setup
# ===========================================================
def show_config(path: Path = ENV_FILE) -> None:
    """Print masked current API settings and their resolution sources."""
    effective, sources = effective_config(path)
    if path.is_file():
        mode = oct(stat.S_IMODE(path.stat().st_mode))
        print(f"Saved config file: {path} (mode {mode})")
    else:
        print(f"Saved config file: {path} (not created)")
    for name in KEYS:
        source = ".api.env" if sources[name] == "file" else sources[name]
        value = effective[name]
        if name == "API_KEY" and value:
            value = mask_secret(value)
        print(f"  {name:<16} : {value or '(not set)'} [{source}]")


def prompt_setup(args: argparse.Namespace, path: Path = ENV_FILE) -> dict[str, str]:
    """Collect API settings from flags, environment (--from-env), or interactive prompts.

    Args:
        args: Parsed CLI arguments.
        path: Existing .api.env path for default reuse.

    Returns:
        Validated settings including the optional reasoning effort.
    """
    existing = read_env_file(path)

    raw_effort = getattr(args, "effort", None)
    if args.from_env:
        raw_base = os.environ.get("API_BASE_URL", "")
        raw_model = os.environ.get("MODEL", "")
        raw_key = os.environ.get("API_KEY", "")
        if raw_effort is None:
            raw_effort = os.environ.get("REASONING_EFFORT", "low")
    else:
        raw_base = args.base_url or ""
        raw_model = args.model or ""
        raw_key = args.api_key or ""

    interactive = sys.stdin.isatty() and not args.from_env
    if raw_effort is not None and all(existing.get(k) for k in REQUIRED_KEYS):
        interactive = False

    if not raw_base:
        if not interactive:
            raw_base = "" if args.from_env else existing.get("API_BASE_URL", "")
        else:
            default_base = existing.get("API_BASE_URL", "")
            hint = (
                f" [{default_base}]"
                if default_base
                else " (e.g. https://api.example.com/v1)"
            )
            entered = input(f"API_BASE_URL{hint}: ").strip()
            raw_base = entered or default_base

    base_url, stripped = normalize_base_url(raw_base)
    if not base_url.startswith("https://"):
        raise ValueError("Model access requires an HTTPS endpoint")
    if stripped:
        print(f"Note: stripped trailing /responses -> saved API_BASE_URL={base_url}")

    if not raw_model:
        if not interactive:
            raw_model = "" if args.from_env else existing.get("MODEL", "")
        else:
            default_model = existing.get("MODEL", "")
            hint = f" [{default_model}]" if default_model else ""
            entered = input(f"MODEL{hint}: ").strip()
            raw_model = entered or default_model
    model = validate_single_line("MODEL", raw_model)

    if not raw_key:
        if not interactive:
            raw_key = "" if args.from_env else existing.get("API_KEY", "")
        else:
            default_key = existing.get("API_KEY", "")
            hint = f" [keep {mask_secret(default_key)}]" if default_key else ""
            entered = getpass.getpass(f"API_KEY (hidden){hint}: ").strip()
            raw_key = entered or default_key
    api_key = validate_single_line("API_KEY", raw_key)

    if raw_effort is None:
        saved = existing.get("REASONING_EFFORT") or "low"
        raw_effort = saved
        if interactive:
            hint = " / ".join(EFFORTS)
            raw_effort = (
                input(f"REASONING_EFFORT ({hint}) [{saved}]: ").strip() or saved
            )
    return {
        "API_BASE_URL": base_url,
        "MODEL": model,
        "API_KEY": api_key,
        "REASONING_EFFORT": normalize_effort(raw_effort),
    }


# ===========================================================
#                    CLI Options & Dispatch
# ===========================================================
def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for API setup."""
    parser = argparse.ArgumentParser(
        prog="bash generate.sh --API setup",
        description="Configure local external LLM API settings (.api.env) for live runs.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--base-url", help="API base URL (without trailing /responses)."
    )
    parser.add_argument("--model", help="Model identifier for live generation.")
    parser.add_argument("--api-key", "--key", dest="api_key", help="Bearer API key.")
    parser.add_argument(
        "--effort",
        type=str.lower,
        choices=EFFORTS,
        help="Set REASONING_EFFORT. Defaults to low.",
    )
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--from-env",
        action="store_true",
        help="Save API_BASE_URL, MODEL, API_KEY and optional REASONING_EFFORT from the environment.",
    )
    actions.add_argument(
        "--show", action="store_true", help="Show masked effective values and sources."
    )
    actions.add_argument(
        "--clear", action="store_true", help="Delete the saved local .api.env file."
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Send one real, potentially billable /responses request with the effective settings.",
    )
    parser.add_argument(
        "--no-test",
        action="store_true",
        help="Skip the interactive connectivity test prompt after saving.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=60,
        help="HTTP timeout in seconds for --test (default: 60).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point for bash generate.sh --API setup / --setup-api."""
    parser = build_parser()
    args = parser.parse_args(argv)
    direct = any(
        x is not None for x in (args.base_url, args.model, args.api_key, args.effort)
    )
    if (args.show or args.clear) and (
        direct or args.test or args.from_env or (args.show and args.clear)
    ):
        parser.error("Use --show or --clear alone")
    if args.test and args.no_test:
        parser.error("Choose --test or --no-test")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    try:
        if args.clear:
            ENV_FILE.unlink(missing_ok=True)
            print("Cleared saved API settings.")
            return 0
        if args.show:
            show_config(ENV_FILE)
            return 0

        run_test = args.test
        if direct or args.from_env or not run_test:
            values = prompt_setup(args, ENV_FILE)
            write_env_file(values, ENV_FILE)
            print(
                f"Saved local API configuration to {ENV_FILE} (mode 0600, gitignored)."
            )
            show_config(ENV_FILE)
            if (
                not (run_test or args.no_test or direct or args.from_env)
                and sys.stdin.isatty()
            ):
                answer = input(
                    "Send a potentially billable /responses test now? [y/N]: "
                )
                run_test = answer.strip().lower() in ("y", "yes")
        if not run_test:
            return 0
    except (OSError, ValueError, EOFError, KeyboardInterrupt) as exc:
        print(f"API setup aborted: {exc}", file=sys.stderr)
        return 2

    try:
        test_connection(args.timeout)
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"API TEST FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
