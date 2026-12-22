import json, os, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))


class Base(unittest.IsolatedAsyncioTestCase):
    """Eigener Dienst-Socket, eigener Zielordner und garantiert das falsche owly."""

    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="ad"); self.addCleanup(t.cleanup)
        self.tmp = Path(t.name); self.log = self.tmp / "log"; self.log.touch()
        self.dir = self.tmp / "in"; self.dir.mkdir(); (self.tmp / "run").mkdir()
        self.bin = self.tmp / "bin"; self.bin.mkdir()
        for name, body in (("notify-send", 'echo "$@" >>"$FAKE_LOG.notify"'), ("xdg-user-dir", f'echo "{self.dir}"'),
                           ("pkexec", 'echo "pkexec $@" >>"$FAKE_LOG"')):
            f = self.bin / name; f.write_text(f"#!/bin/sh\n{body}\n"); f.chmod(0o755)
        self.env(PATH=f"{HERE/'fake'}:{self.bin}:{os.environ['PATH']}", FAKE_LOG=str(self.log), AIRDROP_FORCE="1",
                 XDG_RUNTIME_DIR=str(self.tmp / "run"), FAKE="", FAKE_OLD="", PYTHONPATH=str(HERE.parent),
                 WAYLAND_DISPLAY="", DISPLAY="")
        # Nie versehentlich das echte owly: das nähme das WLAN weg.
        self.assertEqual(shutil.which("owly"), str(HERE / "fake/owly"))

    def env(self, **env):
        p = mock.patch.dict(os.environ, env); p.start(); self.addCleanup(p.stop)

    def logged(self):
        return self.log.read_text()

    def notified(self):
        f = Path(f"{self.log}.notify"); return f.read_text() if f.exists() else ""

    def wait_for(self, text, seconds=10):
        end = time.monotonic() + seconds
        while text not in self.logged():
            self.assertLess(time.monotonic(), end, f"{text!r} kam nie:\n{self.logged()}"); time.sleep(.03)

    def cli(self, *args, text=None, timeout=30, **env):
        return subprocess.run([sys.executable, "-P", "-m", "airdrop", *args], cwd=self.tmp, input=text,
                              env={**os.environ, **env}, capture_output=True, text=True, timeout=timeout)
