"""Enforce the repository's source banners, shell entry points and plain text policy."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import os
import re
import unittest
from pathlib import Path


# ===========================================================
#                         Source Rules
# ===========================================================
ROOT = Path(__file__).resolve().parents[1]
CODE = {".py", ".sh", ".js", ".css"}
TEXT = CODE | {".md", ".html", ".svg", ".json", ".csv", ".txt", ".toml"}
SHELL_START = ["#!/usr/bin/env bash", "set +x", "set -euo pipefail"]
ENTRY_SECTIONS = [
    "External LLM API Configuration (Live Run Only)",
    "Evaluation & Runtime Configuration",
    "Path Resolution & Credential Loading",
    "CLI Mode Dispatch & Help",
    "Execution & Runner Handoff",
]
# Cover emoji presentation, keycaps, flags, pictographs, transport and dingbats.
# Plain digits, ASCII punctuation and mathematical arrows remain available.
EMOJI = re.compile(
    r"[\u00a9\u00ae\u203c\u2049\u20e3\u2122\u2139\u2194-\u2199\u21a9\u21aa"
    r"\u231a\u231b\u2328\u23cf\u23e9-\u23f3\u23f8-\u23fa\u24c2\u25aa\u25ab"
    r"\u25b6\u25c0\u25fb-\u25fe\u2600-\u27bf\u2934\u2935\u2b05-\u2b07"
    r"\u2b1b\u2b1c\u2b50\u2b55\u3030\u303d\u3297\u3299\ufe0f"
    r"\U0001f000-\U0001faff]"
)


def sources():
    """Find source and public text without reading linked or installed resources."""
    for directory, folders, files in os.walk(ROOT):
        base = Path(directory)
        folders[:] = [
            name
            for name in folders
            if not name.startswith(".")
            and name not in {"__pycache__", "node_modules"}
            and base / name not in {ROOT / "runs", ROOT / "runtime/resources"}
            and not (base / name).is_symlink()
        ]
        for name in files:
            path = base / name
            if path.is_symlink():
                continue
            if path.suffix in TEXT or name.endswith(".html.in"):
                yield path


# ===========================================================
#                     Source Style Checks
# ===========================================================
class SourceStyle(unittest.TestCase):
    """Protect the shared layout across Python, Bash and browser sources."""

    def check_banners(self, lines, suffix):
        """Verify the exact centered titles, rule width and section spacing."""
        prefix, tail = {".css": ("/* ", " */"), ".js": ("// ", "")}.get(
            suffix, ("# ", "")
        )
        rule = prefix + "=" * 59 + tail
        titles = []
        for i, line in enumerate(lines):
            if not line.lstrip().startswith(prefix + "==="):
                continue
            if i >= 2 and lines[i - 2] == line:
                continue
            indent = line[: len(line) - len(line.lstrip())]
            self.assertEqual(line, indent + rule)
            self.assertLess(i + 3, len(lines))
            self.assertEqual(lines[i + 2], line)
            title = lines[i + 1].strip().removeprefix(prefix).removesuffix(tail).strip()
            self.assertRegex(title, r"^[A-Za-z][A-Za-z0-9 &()/-]{0,58}$")
            expected = indent + prefix + title.center(59) + tail
            self.assertEqual(lines[i + 1], expected.rstrip())
            self.assertTrue(lines[i + 3].strip(), f"Empty section {title}")
            if i:
                self.assertGreaterEqual(i, 3)
                self.assertEqual(lines[i - 2 : i], ["", ""])
                self.assertTrue(lines[i - 3].strip(), f"Extra space before {title}")
            titles.append(title)
        self.assertGreaterEqual(len(titles), 2)
        return titles

    def test_source_style(self):
        """Reject emoji, missing banners and inconsistent command entry points."""
        paths = set(sources())
        self.assertIn(ROOT / "runtime/src/crystal_editor/cli.py", paths)
        self.assertIn(ROOT / "data/crystals.js", paths)
        self.assertIn(ROOT / "assets/architecture.svg", paths)
        for path in sorted(paths):
            with self.subTest(path=path.relative_to(ROOT)):
                text = path.read_text(encoding="utf-8")
                match = EMOJI.search(text)
                if match:
                    line = text.count("\n", 0, match.start()) + 1
                    self.fail(f"U+{ord(match[0]):04X} on line {line}")
                # 生成的数据和第三方库也检查字符，横幅约束只适用于手写源码。
                if (
                    path.suffix not in CODE
                    or path.is_relative_to(ROOT / "data")
                    or path.is_relative_to(ROOT / "assets/vendor")
                ):
                    continue
                lines = text.splitlines()
                titles = self.check_banners(lines, path.suffix)
                if path.suffix == ".sh":
                    self.assertEqual(lines[:3], SHELL_START)
                if path in (ROOT / "generate.sh", ROOT / "editor.sh"):
                    self.assertEqual(titles, ENTRY_SECTIONS)
