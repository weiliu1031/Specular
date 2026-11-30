"""Standalone Lite installation, native no-JVM preparation, and process evidence."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import ModuleType
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills/specular-lite"


def load_module(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("lite_test_helper", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LiteSkillTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.installed = self.root / "installed skill"
        shutil.copytree(SKILL, self.installed, ignore=shutil.ignore_patterns("__pycache__"))
        self.cache = self.root / "cache"
        self.environment = {**os.environ, "SPECULAR_LITE_CACHE": str(self.cache)}
        self.prepare = load_module(self.installed / "scripts/prepare.py")

    def test_bundle_matches_shared_sources(self) -> None:
        bundler = load_module(ROOT / "scripts/infra/bundle_lite.py")
        self.assertEqual((self.installed / "assets/shared.zip").read_bytes(), bundler.bundle())

    def test_copied_skill_reads_counterexample_without_repo_or_site_packages(self) -> None:
        trace = self.root / "counterexample.json"
        shutil.copyfile(ROOT / "tools/inv_checking_tool/tests/test_data/trace.json", trace)
        log = self.root / "check.log"
        log.write_text("Error: Invariant Safety is violated.\nCounterExample written: counterexample.json\n")
        result = subprocess.run(
            [sys.executable, "-S", str(self.installed / "scripts/read_tlc.py"), str(log), "--summary", "--json"],
            cwd=self.root,
            env=self.environment,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertGreater(summary["trace_length"], 0)
        self.assertTrue(summary["actions"])
        guides = next(self.cache.glob("shared-*")) / "skills"
        for path in (
            "code_analysis/guide.md",
            "spec_generation/references/base-spec-methodology.md",
            "tla-checking-workflow/references/spec-fidelity-checklist.md",
            "bug-confirmation/phases/02-reproduction.md",
            "bug-classification/guide.md",
        ):
            self.assertEqual((guides / path).read_bytes(), (ROOT / "skills" / path).read_bytes())

    @unittest.skipUnless(os.name == "posix", "fixture uses POSIX executables")
    def test_preparation_resolves_native_tools_without_jvm(self) -> None:
        native_bin = self.root / "native bin"
        native_bin.mkdir()
        tlx = native_bin / "tlx"
        sema = native_bin / "specular-sema"
        for binary in (tlx, sema):
            binary.write_text("#!/bin/sh\nexit 0\n")
            binary.chmod(0o755)
        env = {**self.environment, "SPECULAR_NATIVE_BIN": str(native_bin)}
        with mock.patch.dict(os.environ, env):
            prepared = self.prepare.prepare()
        self.assertEqual(prepared["backend"], "native")
        self.assertEqual(prepared["tlx"], str(tlx.resolve()))
        self.assertEqual(prepared["sema"], str(sema.resolve()))
        self.assertTrue((Path(prepared["guides"]) / "code_analysis/guide.md").is_file())

    def test_preparation_fails_cleanly_when_native_tlx_and_cargo_missing(self) -> None:
        with (
            mock.patch.dict(os.environ, {"SPECULAR_LITE_CACHE": str(self.cache), "PATH": ""}, clear=True),
            mock.patch.object(
                self.prepare.urllib.request,
                "urlopen",
                side_effect=self.prepare.urllib.error.URLError("offline"),
            ),
            self.assertRaisesRegex(RuntimeError, "Native TLA\\+ checker 'tlx' not found"),
        ):
            self.prepare.prepare()

    @unittest.skipUnless(os.name == "posix", "fixture uses POSIX executables")
    def test_preparation_downloads_verified_prebuilt_release_without_cargo(self) -> None:
        import hashlib
        import io

        archive = self.root / "specular-native-linux-x64.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            for name in ("bin/tlx", "bin/specular-sema"):
                payload = b"#!/bin/sh\nexit 0\n"
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                info.mode = 0o755
                bundle.addfile(info, io.BytesIO(payload))
        archive_bytes = archive.read_bytes()
        digest = hashlib.sha256(archive_bytes).hexdigest()
        manifest = f"{digest}  specular-native-linux-x64.tar.gz\n".encode()

        def fake_urlopen(req, timeout=30):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("SHA256SUMS.txt"):
                return io.BytesIO(manifest)
            if url.endswith("specular-native-linux-x64.tar.gz"):
                return io.BytesIO(archive_bytes)
            raise AssertionError(f"unexpected url: {url}")

        with (
            mock.patch.dict(os.environ, {"SPECULAR_LITE_CACHE": str(self.cache), "PATH": ""}, clear=True),
            mock.patch.object(self.prepare.platform, "system", return_value="Linux"),
            mock.patch.object(self.prepare.platform, "machine", return_value="x86_64"),
            mock.patch.object(self.prepare.urllib.request, "urlopen", side_effect=fake_urlopen),
        ):
            prepared = self.prepare.prepare()
        self.assertEqual(prepared["backend"], "native")
        self.assertTrue(Path(prepared["tlx"]).is_relative_to(self.cache))
        self.assertTrue(Path(prepared["sema"]).is_relative_to(self.cache))

    def test_preparation_rejects_corrupt_prebuilt_bundle_checksum(self) -> None:
        import io

        def fake_urlopen(req, timeout=30):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("SHA256SUMS.txt"):
                return io.BytesIO(f"{'0' * 64}  specular-native-linux-x64.tar.gz\n".encode())
            return io.BytesIO(b"corrupted bytes")

        with (
            mock.patch.dict(os.environ, {"SPECULAR_LITE_CACHE": str(self.cache), "PATH": ""}, clear=True),
            mock.patch.object(self.prepare.platform, "system", return_value="Linux"),
            mock.patch.object(self.prepare.platform, "machine", return_value="x86_64"),
            mock.patch.object(self.prepare.urllib.request, "urlopen", side_effect=fake_urlopen),
            self.assertRaisesRegex(RuntimeError, "Checksum mismatch"),
        ):
            self.prepare.prepare()

    @unittest.skipUnless(os.name == "posix", "fixture uses POSIX executables")
    def test_preparation_auto_installs_tlx_via_cargo_into_cache(self) -> None:
        cargo_bin = self.root / "cargo-bin"
        cargo_bin.mkdir()
        fake_cargo = cargo_bin / "cargo"
        fake_cargo.write_text(
            f"#!{sys.executable}\n"
            "import os, pathlib, sys\n"
            "args = sys.argv[1:]\n"
            "root = pathlib.Path(args[args.index('--root') + 1])\n"
            "(root / 'bin').mkdir(parents=True, exist_ok=True)\n"
            "tlx = root / 'bin' / 'tlx'\n"
            "tlx.write_text('#!/bin/sh\\nexit 0\\n')\n"
            "tlx.chmod(0o755)\n"
        )
        fake_cargo.chmod(0o755)
        with (
            mock.patch.dict(os.environ, {"SPECULAR_LITE_CACHE": str(self.cache), "PATH": str(cargo_bin)}, clear=True),
            mock.patch.object(
                self.prepare.urllib.request,
                "urlopen",
                side_effect=self.prepare.urllib.error.URLError("offline"),
            ),
        ):
            prepared = self.prepare.prepare()
        self.assertEqual(prepared["backend"], "native")
        self.assertTrue(Path(prepared["tlx"]).is_relative_to(self.cache))

    def test_archives_cannot_write_outside_cache(self) -> None:
        archive = self.root / "bad.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("../escaped", "bad")
        with self.assertRaises(ValueError):
            self.prepare.unpack(archive, self.cache / "shared")
        self.assertFalse((self.cache / "shared").exists())
        self.assertFalse((self.cache / "escaped").exists())

    @unittest.skipUnless(os.name == "posix", "symbolic-link fixture")
    def test_tar_symlink_cannot_escape(self) -> None:
        archive = self.root / "bad.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            link = tarfile.TarInfo("pkg/escape")
            link.type = tarfile.SYMTYPE
            link.linkname = "../../outside"
            bundle.addfile(link)
        with self.assertRaises(ValueError):
            self.prepare.unpack(archive, self.cache / "pkg")
        self.assertFalse((self.cache / "pkg").exists())


@unittest.skipUnless(os.name == "posix", "process fixtures use POSIX executables and signals")
class LiteRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.runner = self.root / "tlc.py"
        shutil.copyfile(SKILL / "scripts/tlc.py", self.runner)
        self.tlx = self.root / "fake-tlx"
        self.sema = self.root / "fake-sema"
        (self.root / "prepare.py").write_text(
            f"def prepare():\n    return {{'backend': 'native', 'tlx': {str(self.tlx)!r}, 'sema': {str(self.sema)!r}}}\n"
        )
        self.spec = self.root / "model directory" / "Test.tla"
        self.spec.parent.mkdir()
        self.spec.write_text("fixture\n")
        (self.spec.parent / "Test.cfg").write_text("fixture\n")
        self.log = self.root / "check.log"

    def fake_tlx(self, body: str) -> None:
        self.tlx.write_text(f"#!{sys.executable}\n{body}\n")
        self.tlx.chmod(0o755)

    def command(self) -> list[str]:
        return [
            sys.executable,
            str(self.runner),
            "check",
            str(self.spec),
            "--config",
            "Test.cfg",
            "--log",
            str(self.log),
        ]

    def test_runner_supports_native_parse_and_check_without_java(self) -> None:
        self.fake_tlx("import sys\nprint('tlx:', sys.argv[1:])\nsys.exit(12)")
        self.sema.write_text(f"#!{sys.executable}\nimport sys\nprint('sema:', sys.argv[1:])\nsys.exit(0)\n")
        self.sema.chmod(0o755)

        parse_log = self.root / "parse.log"
        parse_res = subprocess.run(
            [sys.executable, str(self.runner), "parse", str(self.spec), "--log", str(parse_log)],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(parse_res.returncode, 0, parse_res.stderr)
        parse_rec = json.loads(parse_log.with_name("parse.log.run.json").read_text())
        self.assertEqual(parse_rec["command"], [str(self.sema), "Test.tla"])

        check_log = self.root / "native-check.log"
        check_res = subprocess.run(
            [
                sys.executable,
                str(self.runner),
                "check",
                str(self.spec),
                "--config",
                "Test.cfg",
                "--heap",
                "2g",
                "--workers",
                "4",
                "--log",
                str(check_log),
                "--",
                "-simulate",
                "num=10",
            ],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(check_res.returncode, 12, check_res.stderr)
        check_rec = json.loads(check_log.with_name("native-check.log.run.json").read_text())
        self.assertEqual(
            check_rec["command"],
            [
                str(self.tlx),
                "check",
                "-tlc",
                "-maxmem",
                "2048",
                "-workers",
                "4",
                "-dumpTrace",
                "json",
                str(check_log.with_name("native-check.log.trace.json").resolve()),
                "-config",
                "Test.cfg",
                "-simulate",
                "num=10",
                "Test.tla",
            ],
        )

    def test_runner_preserves_failure_output_exit_and_command(self) -> None:
        self.fake_tlx("import sys\nprint('counterexample output')\nprint('diagnostic', file=sys.stderr)\nsys.exit(12)")
        result = subprocess.run(
            self.command() + ["--", "-simulate", "num=10"], cwd=self.root, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 12, result.stderr)
        self.assertIn("counterexample output", self.log.read_text())
        self.assertIn("diagnostic", self.log.read_text())
        record = json.loads(self.log.with_name("check.log.run.json").read_text())
        self.assertEqual(record["exit_code"], 12)
        self.assertEqual(record["cwd"], str(self.spec.parent))
        self.assertEqual(record["command"][-3:], ["-simulate", "num=10", "Test.tla"])
        before = self.log.read_bytes()
        repeated = subprocess.run(self.command(), cwd=self.root, capture_output=True, text=True)
        self.assertNotEqual(repeated.returncode, 0)
        self.assertEqual(self.log.read_bytes(), before)

    def test_termination_stops_child_and_records_incomplete_execution(self) -> None:
        self.fake_tlx("import time\nprint('started', flush=True)\ntime.sleep(120)")
        with subprocess.Popen(self.command(), cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if self.log.exists() and "started" in self.log.read_text():
                        break
                    time.sleep(0.02)
                else:
                    self.fail("fixture child did not start")
                record = json.loads(self.log.with_name("check.log.run.json").read_text())
                process.send_signal(signal.SIGTERM)
                process.communicate(timeout=10)
                self.assertEqual(process.returncode, 143)
                with self.assertRaises(ProcessLookupError):
                    os.kill(record["pid"], 0)
                result = json.loads(self.log.with_name("check.log.run.json").read_text())
                self.assertTrue(result["interrupted"])
                self.assertEqual(result["exit_code"], 143)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    unittest.main()
