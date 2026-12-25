"""Tests for the backend self-update in start_daemon.sh (isolated HOME, stubbed system commands)."""

import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
CONTENTS = REPO_ROOT / "package" / "contents"


@unittest.skipUnless(shutil.which("bash") and shutil.which("cmp"), "bash and cmp required")
class TestStartDaemon(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.home = base / "home"
        self.log = base / "calls.log"
        self.stubs = base / "stubs"
        self.stubs.mkdir()
        self.contents = base / "contents"
        shutil.copytree(CONTENTS / "scripts", self.contents / "scripts")
        shutil.copytree(CONTENTS / "backend", self.contents / "backend")
        self.installed = self.home / ".local/share/token-monitor/backend"
        # Attrappen protokollieren nur; curl meldet einen antwortenden Daemon
        for name in ("systemctl", "pkill", "curl"):
            stub = self.stubs / name
            stub.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.log}"\n')
            stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

    def run_script(self) -> str:
        self.log.write_text("")
        env = {**os.environ, "HOME": str(self.home), "PATH": f"{self.stubs}:{os.environ['PATH']}"}
        result = subprocess.run(
            ["bash", str(self.contents / "scripts/start_daemon.sh")],
            env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.log.read_text()

    def install_current_backend(self):
        shutil.copytree(self.contents / "backend", self.installed)

    def test_current_backend_is_left_running(self):
        self.install_current_backend()
        calls = self.run_script()
        self.assertNotIn("systemctl", calls)
        self.assertNotIn("pkill", calls)

    def test_outdated_backend_is_replaced_and_restarted(self):
        self.install_current_backend()
        (self.installed / "server.py").write_text("# old\n")
        (self.installed / "history.py").unlink()
        calls = self.run_script()
        self.assertLess(
            calls.index("systemctl --user stop token-monitor.service"),
            calls.index("systemctl --user start token-monitor.service"),
        )
        for name in ("server.py", "history.py"):
            self.assertEqual(
                (self.installed / name).read_bytes(), (self.contents / "backend" / name).read_bytes()
            )
        self.assertNotIn("systemctl", self.run_script())

    def test_update_keeps_user_data(self):
        self.install_current_backend()
        (self.installed / "server.py").write_text("# old\n")
        database = self.installed.parent / "history.db"
        database.write_bytes(b"data")
        self.run_script()
        self.assertEqual(database.read_bytes(), b"data")

    def test_first_start_installs_backend(self):
        self.run_script()
        self.assertTrue((self.installed / "server.py").is_file())


if __name__ == "__main__":
    unittest.main()
