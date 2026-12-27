"""No external requests, credentials, package installation or large indexes are needed."""


# ===========================================================
#                           Imports
# ===========================================================
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import build_report
import setup_api
import setup_resources as resources
from crystal_editor import REPO_ROOT, cli
from crystal_editor.agent.v6_engine import FusionTrack
from crystal_editor.llm import api_config, gateway
from crystal_editor.llm.v5_cost import MODEL, Ledger, spec
from crystal_editor.llm.v5_protocol import extend, start
from crystal_editor.physics import editor_mp
from crystal_editor.physics.v5_scope import AREA, boundary
from crystal_editor.tools.v5_program import FORMAT
from test_editor import install_fixture
from test_editor_v5 import PROFILE, item


# ===========================================================
#                    Local Response Fixture
# ===========================================================
class Response(io.BytesIO):
    """Provide a context-managed in-memory HTTP response."""

    status = 200


# ===========================================================
#                 Resource Installation Tests
# ===========================================================
class Installation(unittest.TestCase):
    """Exercise installation with local fixture resources."""

    def setUp(self):
        """Build temporary resource files and their manifest."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.res = self.root / "resources"
        self.res.mkdir()
        self.member = "kaggle_v5/model"
        self.files = {
            resources.CSV: b"evaluation",
            resources.PHASE: b"phase",
            self.member: b"weights",
        }
        bundle = io.BytesIO()
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.writestr("bundle/model", self.files[self.member])
            archive.writestr("../ignored", b"unselected")
        self.bundle = bundle.getvalue()
        manifest = self.res / "manifest.json"

        def checksum(b):
            """Compute an expected fixture digest."""
            return hashlib.sha256(b).hexdigest()

        manifest.write_text(
            json.dumps(
                dict(
                    files_sha256={k: checksum(v) for k, v in self.files.items()},
                    documentation={
                        "files": {},
                        "other_assets": {
                            "kaggle_zip": {
                                "suggested_download_name": "data.zip",
                                "sha256": checksum(self.bundle),
                            }
                        },
                    },
                )
            )
        )
        self.enterContext(patch.multiple(resources, RES=self.res, MANIFEST=manifest))
        self.urls = {
            resources.ZIP_URL: self.bundle,
            resources.CSV_URL: b"evaluation",
            resources.PHASE_URLS[0]: b"bad mirror",
            resources.PHASE_URLS[1]: b"phase",
        }

    def test_default_and_explicit_download(self):
        """Cover default and explicit download modes."""

        def provide(url, timeout):
            """Serve the requested local fixture."""
            return Response(self.urls[url])

        with (
            patch.object(resources, "urlopen", side_effect=provide) as fetch,
            patch.object(editor_mp, "ensure") as ensure,
        ):
            for extra in ([], ["--download"], ["--verify-only"]):
                with patch.object(sys, "argv", ["setup", *extra]):
                    resources.main()
            self.assertEqual(fetch.call_count, 4)
            self.assertEqual(ensure.call_count, 3)
            self.assertTrue(ensure.call_args.args[-1])
        self.assertFalse((self.root / "ignored").exists())
        self.assertEqual(len(resources.verify_installed(self.res)), 3)
        (self.res / resources.CSV).unlink()
        self.assertEqual(len(resources.verify_installed(self.res, search=True)), 2)
        with self.assertRaises(FileNotFoundError):
            resources.verify_installed(self.res)

    def test_offline_archive_and_link(self):
        """Install offline archives and link existing resources."""
        source = self.root / "source"
        for name, data in self.files.items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        resources.link_from_existing(source)
        self.assertTrue(all((self.res / k).is_symlink() for k in self.files))
        bundle = self.root / "input.zip"
        bundle.write_bytes(self.bundle)
        resources.install_archives(
            bundle, source / resources.CSV, source / resources.PHASE
        )
        self.assertFalse(any((self.res / k).is_symlink() for k in self.files))
        resources.verify_installed(self.res)
        with self.assertRaises(ValueError):
            resources.install_stream(
                io.BytesIO(b"bad"), self.res / self.member, "invalid"
            )
        self.assertEqual((self.res / self.member).read_bytes(), b"weights")
        (source / resources.CSV).write_bytes(b"bad")
        with self.assertRaises(ValueError):
            resources.link_from_existing(source)

    def test_index_skip_rebuild_and_verify_only(self):
        """Check index reuse, replacement and verification-only behavior."""
        meta = dict(entries=1, keys=1)
        data = {"meta": meta, "rows": [[[["O", 1]], -1.0, "o", "O"]]}
        index = self.res / "mp_full.json.gz"
        with (
            patch.object(editor_mp, "EXPECTED", meta),
            patch.object(editor_mp, "read_entries") as extract,
            patch.object(editor_mp, "extract", return_value=data),
        ):
            for _ in range(2):
                editor_mp.ensure(None, index)
            extract.assert_called_once()
            index.write_bytes(b"truncated")
            with self.assertRaises(OSError):
                editor_mp.ensure(None, index, True)
            editor_mp.ensure(None, index)
            self.assertEqual(extract.call_count, 2)

    def test_ambiguous_mode(self):
        """Reject conflicting installation modes."""
        with (
            self.assertRaises(SystemExit),
            contextlib.redirect_stderr(io.StringIO()),
            patch.object(sys, "argv", ["setup", "--bundle", "bundle.zip"]),
        ):
            resources.main()


# ===========================================================
#                    Credential & API Tests
# ===========================================================
class Configuration(unittest.TestCase):
    """Exercise credential storage and request safety."""

    def setUp(self):
        """Prepare isolated settings and a temporary configuration path."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / ".api.env"
        for mod in (setup_api, api_config):
            self.enterContext(patch.object(mod, "ENV_FILE", self.path))
        self.secret = uuid.uuid4().hex
        self.enterContext(
            patch.dict(
                os.environ,
                dict(
                    API_BASE_URL="https://example.invalid/v1/responses",
                    MODEL=MODEL,
                    API_KEY=self.secret,
                ),
                clear=True,
            )
        )
        self.log = self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_local_lifecycle(self):
        """Write, mask and remove local settings."""
        self.assertEqual(setup_api.main(["--from-env"]), 0)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(api_config.read_env_file(self.path)["REASONING_EFFORT"], "low")
        os.environ["REASONING_EFFORT"] = "medium"
        self.assertEqual(setup_api.main(["--from-env"]), 0)
        os.environ.clear()
        self.assertEqual(setup_api.main(["--show"]), 0)
        self.assertNotIn(self.secret, self.log.getvalue())
        self.assertIn("medium", self.log.getvalue())
        self.assertEqual(setup_api.main(["--clear"]), 0)
        self.assertFalse(self.path.exists())

    def receipt(self, model=MODEL):
        """Provide a complete cached Responses receipt for the real gateway parser."""
        return {
            "model": model,
            "status": "completed",
            "service_tier": "default",
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": '{"edits":["probe"]}'}],
                }
            ],
            "usage": {
                "input_tokens": 1300,
                "input_tokens_details": {
                    "cached_tokens": 0,
                    "cache_write_tokens": 1152,
                    "cache_write_tokens_details": {
                        "ttl_30m_tokens": 1152,
                        "ttl_12h_tokens": 0,
                    },
                },
                "output_tokens": 24,
                "output_tokens_details": {"reasoning_tokens": 8},
                "total_tokens": 1324,
            },
        }

    def probe(self, reply, error=None):
        """Capture the production wire request and reject any credential disclosure."""
        with (
            patch.object(gateway, "build_opener") as factory,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            factory.return_value.open.return_value = Response(
                json.dumps(reply).encode()
            )
            self.assertEqual(setup_api.main(["--test"]), int(error is not None))
            if error:
                self.assertIn(error, err.getvalue())
            self.assertNotIn(self.secret, self.log.getvalue() + err.getvalue())
            factory.return_value.open.assert_called_once()
            req = factory.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url, os.environ["API_BASE_URL"])
            return json.loads(req.data), factory.call_args.args[0].proxies

    def test_strict_probe(self):
        """Require a strict two-message cache probe for cold and warm responses."""
        data, proxies = self.probe(self.receipt())
        self.assertEqual(proxies, {})
        self.assertEqual([msg["role"] for msg in data["input"]], ["developer", "user"])
        for msg in data["input"]:
            self.assertEqual(
                msg["content"][-1]["prompt_cache_breakpoint"], {"mode": "explicit"}
            )
        self.assertEqual(
            data["prompt_cache_options"], {"mode": "explicit", "ttl": "30m"}
        )
        self.assertEqual(data["service_tier"], "default")
        self.assertTrue(data["text"]["format"]["strict"])
        self.assertEqual(data["text"]["format"]["type"], "json_schema")
        self.assertEqual(data["reasoning"]["effort"], "low")
        warm = self.receipt()
        details = warm["usage"]["input_tokens_details"]
        details.update(cached_tokens=1152, cache_write_tokens=0)
        details["cache_write_tokens_details"]["ttl_30m_tokens"] = 0
        self.assertEqual(self.probe(warm)[0], data)

    def test_probe_billing_failures(self):
        """Reject unsupported cache accounting, tier upgrades and invalid token totals."""
        for field in ("ttl_30m_tokens", "ttl_12h_tokens"):
            reply = self.receipt()
            del reply["usage"]["input_tokens_details"]["cache_write_tokens_details"][
                field
            ]
            self.probe(reply, field)
        reply = self.receipt()
        del reply["usage"]
        self.probe(reply, "30m cache billing")
        reply = self.receipt()
        details = reply["usage"]["input_tokens_details"]
        details["cache_write_tokens_details"] = {
            "ttl_30m_tokens": 0,
            "ttl_12h_tokens": 1152,
        }
        self.probe(reply, "12h")
        details["cache_write_tokens_details"]["ttl_12h_tokens"] = 0
        self.probe(reply, "Inconsistent usage")
        details["cache_write_tokens"] = 0
        self.probe(reply, "No explicit 30m")
        self.probe(dict(self.receipt(), service_tier="priority"), "service tier")
        self.assertNotIn("API TEST OK", self.log.getvalue())

    def test_snapshot_and_ledger(self):
        """Settle a valid dated snapshot through both the probe and the actual ledger."""
        snapshot = MODEL + "-2026-12-24"
        reply = self.receipt(snapshot)
        self.probe(reply)
        reply["output"][0]["content"][0]["text"] = json.dumps(
            {"edits": [item("R set 0 K")] * 10}
        )
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.return_value = Response(
                json.dumps(reply).encode()
            )
            meter = Ledger(self.path.parent, 1_000_000)
            prompt = extend(start("p30000"), ["DRAFT"])
            row = asyncio.run(
                meter.ask("p30000_general_low", 1, "draft", prompt, FORMAT)
            )
            self.assertEqual(row["response"]["served"], snapshot)
            self.assertEqual(meter.finish()["ttl_30m"], 1152)
        for name in ("other", MODEL + "-2026-02-30", snapshot + "-x"):
            self.probe(self.receipt(name), "Unpriced")
        os.environ["MODEL"] = snapshot
        self.probe(self.receipt(snapshot))
        self.probe(self.receipt(MODEL + "-2026-12-23"), "requested snapshot")
        os.environ["MODEL"] = "unpriced"
        with (
            patch.object(gateway, "build_opener") as factory,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(setup_api.main(["--test"]), 1)
            self.assertIn("Unpriced", err.getvalue())
            with self.assertRaises(ValueError):
                Ledger(self.path.parent, 1_000_000, model="unpriced")
            factory.assert_not_called()

    def test_proxy_and_effort(self):
        """Use only explicit proxy settings and reject unsupported effort before I/O."""
        os.environ["HTTPS_PROXY"] = "http://ignored.invalid:8080"
        self.assertEqual(self.probe(self.receipt())[1], {})
        os.environ["CRYSTAL_HTTPS_PROXY"] = " "
        self.assertEqual(self.probe(self.receipt())[1], {})
        os.environ["CRYSTAL_HTTPS_PROXY"] = "proxy.invalid:1234"
        os.environ["NO_PROXY"] = "*"
        req = gateway.Request(os.environ["API_BASE_URL"])
        gateway.proxy_handler().https_open(req)
        self.assertEqual(req.host, "proxy.invalid:1234")
        self.assertEqual(req._tunnel_host, "example.invalid")
        self.assertNotIn("CRYSTAL_HTTPS_PROXY", api_config.offline_env())
        for effort in api_config.EFFORTS:
            os.environ["REASONING_EFFORT"] = effort
            self.assertEqual(setup_api.main(["--from-env"]), 0)
            data, proxies = self.probe(self.receipt())
            self.assertEqual(proxies, {"https": "http://proxy.invalid:1234"})
            self.assertEqual(data["reasoning"]["effort"], effort)
        with patch.object(gateway, "build_opener") as factory:
            os.environ["CRYSTAL_HTTPS_PROXY"] = "ftp://proxy.invalid"
            with self.assertRaisesRegex(ValueError, "CRYSTAL_HTTPS_PROXY"):
                gateway.request(
                    extend(start(), ["DRAFT"]), "responses", text_format=FORMAT
                )
            for effort in ("default", "high", "xhigh", "none", "minimal"):
                os.environ["REASONING_EFFORT"] = effort
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(setup_api.main(["--from-env"]), 2)
                    self.assertIn("low, medium", err.getvalue())
                with self.assertRaisesRegex(ValueError, "low, medium"):
                    api_config.live_config()
            factory.assert_not_called()

    def test_effective_v6_config(self):
        """Read the persisted policy and effort from the real entry point without physics."""
        for options, rule in (
            ([], "C"),
            (["--gear", "adaptive"], "C"),
            (["--gear", "wave_w2"], "wave_w2"),
        ):
            argv = ["cli", "--track", "v6_fusion", "--allow-paid", *options]
            os.environ["REASONING_EFFORT"] = "medium"
            with (
                patch.object(sys, "argv", argv),
                patch.object(cli, "AREA", self.path.parent),
                patch.object(cli, "boundary"),
                patch.object(sys, "addaudithook"),
                patch.object(resources, "verify_installed"),
                patch("crystal_editor.llm.editor_protocol.initialize_tools"),
                patch.dict(
                    sys.modules,
                    {"crystal_editor.physics.local_physics": SimpleNamespace(CPU=object)},
                ),
                patch.object(cli, "search") as search,
            ):
                cli.main()
                args, root, panel, profiles, _, config = search.call_args.args
                saved = json.loads((root / "config.json").read_bytes())
                self.assertEqual(saved["gear"], rule)
                self.assertEqual(saved["REASONING_EFFORT"], "medium")
                track = FusionTrack(
                    root,
                    panel,
                    profiles,
                    None,
                    None,
                    gear_policy=args.gear,
                    effort=config["REASONING_EFFORT"],
                )
                task = track.plan(1)[0]
                self.assertEqual(task["gear_policy"], rule)
                owner = task["owner"]
                prompt = extend(start(owner), ["DRAFT"])
                self.assertEqual(
                    spec(owner, 1, "draft", prompt, FORMAT, None)["effort"], "medium"
                )

    def test_gateway_and_identity(self):
        """Reject changes to the gateway request identity."""
        prompt = extend(start("p30000"), ["DRAFT"])
        with patch.object(gateway, "build_opener") as factory:
            factory.return_value.open.return_value = Response(b"{}")
            gateway.request(
                prompt, "responses", text_format=FORMAT, expected=(MODEL, "low")
            )
            data = json.loads(factory.return_value.open.call_args.args[0].data)
            self.assertEqual(data["input"], prompt)
            self.assertTrue(
                all(
                    m["content"][0]["prompt_cache_breakpoint"]["mode"] == "explicit"
                    for m in prompt
                )
            )
            self.assertEqual(
                data["prompt_cache_options"], {"mode": "explicit", "ttl": "30m"}
            )
            for wrong in ("wrong", None):
                with self.assertRaises(ValueError):
                    gateway.request(
                        prompt, "responses", text_format=FORMAT, expected=(wrong, "low")
                    )
            with self.assertRaises(ValueError):
                gateway.request("flat", "responses", text_format=FORMAT)
            factory.return_value.open.assert_called_once()

    def test_reject_credential_urls(self):
        """Reject API URLs containing credentials."""
        for url in (
            "https://user:pass@example.invalid",
            "https://example.invalid/?key=a",
            "http://example.invalid",
        ):
            with self.assertRaises(ValueError):
                api_config.normalize_base_url(url)


# ===========================================================
#                    Runner Isolation Tests
# ===========================================================
class EntryPoints(unittest.TestCase):
    """Check CLI defaults and search isolation."""

    def test_local_report_check(self):
        """Allow only missing local HTML and reject stale or absent public files."""
        outputs = [("report.html", "local"), ("figure.svg", "public")]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(build_report, "ROOT", Path(tmp)),
            patch.object(build_report, "products", return_value=outputs),
            patch.object(sys, "argv", ["build_report.py", "--check"]),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            html = Path(tmp) / "report.html"
            figure = Path(tmp) / "figure.svg"
            with self.assertRaisesRegex(ValueError, "figure.svg"):
                build_report.main()
            figure.write_text("public")
            build_report.main()
            self.assertFalse(html.exists())
            html.write_text("stale")
            with self.assertRaisesRegex(ValueError, "report.html"):
                build_report.main()
            self.assertEqual(html.read_text(), "stale")
            html.write_text("local")
            build_report.main()
            figure.write_text("stale")
            with self.assertRaisesRegex(ValueError, "figure.svg"):
                build_report.main()

    def test_demo_dispatch(self):
        """Check the README example without starting a search or opening credentials."""
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "generate.sh"
            script.write_bytes((REPO_ROOT / "generate.sh").read_bytes())
            # 在隔离目录用 echo 替代解释器，只检查实际转发的参数。
            command = ["bash", str(script), "--demo"]
            env = {"PYTHON_BIN": "echo"}
            output = subprocess.check_output(command, env=env, text=True)
            self.assertEqual(
                output.split(),
                "-m crystal_editor --track no_llm_open --pool 1 --roots 1 --waves 1".split(),
            )
            override = subprocess.run(
                [*command, "--track", "v5_react", "--allow-paid"],
                env=env,
                capture_output=True,
            )
            self.assertEqual(override.returncode, 2)
            self.assertFalse(override.stdout)

    def test_safe_defaults_and_waves(self):
        """Require explicit authorization and verify wave budgets."""
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            cli.arguments(["--track", "v5_react"])
        self.assertEqual(cli.plan(48, 3), [(96, 48), (52, 26), (52, 26)])
        for name in cli.TRACKS:
            args = cli.arguments(
                ["--track", name, "--allow-paid", "--roots", "48"]
            )
            panel, profiles = cli.inputs(args)
            self.assertEqual(len(panel), len(profiles))
            self.assertEqual(len(panel), 48)
            self.assertEqual(panel[0]["id"].startswith("p4"), name == "v6_fusion")

    def test_control_path_and_alias_isolation(self):
        """Block forbidden paths including filesystem aliases."""
        rules = REPO_ROOT / "runtime/src/crystal_editor/baselines/rules.py"
        self.assertTrue(rules.is_file())
        for control in [True, False]:
            check = boundary(AREA / "fresh", control=control)
            check("open", [REPO_ROOT / "data/roots.json"])
            with self.assertRaises(PermissionError):
                check("open", [REPO_ROOT / ".api.env" if control else rules])
            with tempfile.TemporaryDirectory() as tmp:
                alias = Path(tmp) / "neutral"
                alias.symlink_to(REPO_ROOT / "data/crystals.js")
                with self.assertRaises(PermissionError):
                    check("open", [alias])
                if not control:
                    disguised = Path(tmp) / "numpy/f2py/rules.py"
                    with self.assertRaises(PermissionError):
                        check("open", [disguised])
                    policy = Path(tmp) / "policy"
                    policy.symlink_to(rules)
                    with self.assertRaises(PermissionError):
                        check("open", [policy])

    def test_editor_cold_start(self):
        """Load the editor with the real search boundary in a fresh interpreter."""
        self.check_cold_start("editor")

    def test_control_cold_start(self):
        """Load the controls without accessing credentials or sealed inputs."""
        self.check_cold_start("control")

    def check_cold_start(self, mode):
        """Isolate each permanent audit hook from the test process and its imports."""
        probe = Path(__file__).with_name("cold_start.py")
        subprocess.run(
            [sys.executable, "-B", str(probe), mode],
            cwd=REPO_ROOT,
            check=True,
            timeout=90,
        )

    def test_no_llm_dispatch(self):
        """Dispatch a control track without model access."""

        class Worker:
            """Provide an offline control worker."""

            name = "mock"

            def call(self, kind, items):
                """Return synthetic data for the control packet."""
                return [
                    dict(PROFILE, ed=-0.02, valid=True, id=row["id"]) for row in items
                ]

        install_fixture()
        for track in cli.CONTROLS:
            with (
                tempfile.TemporaryDirectory() as tmp,
                patch.object(gateway, "build_opener", side_effect=AssertionError),
            ):
                args = cli.arguments(["--track", track])
                asyncio.run(
                    cli.search(
                        args, Path(tmp), *cli.inputs(args), Worker(), {}
                    )
                )
                seal = json.loads((Path(tmp) / "sealed.json").read_bytes())
                self.assertEqual(seal["cost"]["usd"], 0)
                self.assertEqual(seal["waves"][0]["assigned"], 2)
