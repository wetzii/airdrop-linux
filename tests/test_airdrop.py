import os, queue, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
from airdrop import core


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.tmp = Path(t.name); self.log = self.tmp / "log"; self.log.touch()
        self.bin = self.tmp / "bin"; self.bin.mkdir(); self.kdialog("exit 0")
        (self.bin / "notify-send").write_text("#!/bin/sh\n"); (self.bin / "notify-send").chmod(0o755)
        env = {"PATH": f"{HERE/'fake'}:{self.bin}:{os.environ['PATH']}", "FAKE_LOG": str(self.log),
               "AIRDROP_FORCE": "1"}
        p = mock.patch.dict(os.environ, env); p.start(); self.addCleanup(p.stop)

    def kdialog(self, body):
        f = self.bin / "kdialog"; f.write_text(f'#!/bin/sh\n{body}\n'); f.chmod(0o755)

    def cli(self, *args, text=None, **env):
        return subprocess.run([sys.executable, "-m", "airdrop", *args], cwd=HERE.parent, input=text,
                              env={**os.environ, **env}, capture_output=True, text=True, timeout=30)

    def recv(self, *args, **env):
        return self.cli("--dir", str(self.tmp), "--minutes", "0.02", *args, **env)


class Cli(Base):
    def both(self, fn):
        for old in ("", "1"):
            with self.subTest(old=old):
                self.log.write_text(""); fn(old)

    def test_accept(self):
        def go(old):
            r = self.recv(FAKE_OLD=old)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("\nEmpfangen: ", r.stdout)
            self.assertIn('a "1".jpg, b.jpg', r.stdout)
            self.assertNotIn("\x1b", r.stdout)
            self.assertTrue(self.log.read_text().endswith("stop receive\nstop radio\n"))
        self.both(go)

    def test_decline(self):
        self.kdialog("exit 1")
        def go(old):
            r = self.recv(FAKE_OLD=old)
            self.assertNotIn("\nEmpfangen: ", r.stdout)
            self.assertIn("answer n" if old else '"accept": false', self.log.read_text())
        self.both(go)

    def test_withdrawn_is_never_answered(self):
        self.kdialog("exec sleep 20")
        def go(old):
            r = self.recv(FAKE_OLD=old, FAKE_WITHDRAW="1")
            self.assertIn("zurückgezogen", r.stdout)
            self.assertNotIn("answer", self.log.read_text())
        self.both(go)

    def test_accept_all(self):
        self.kdialog("echo dialog >>$FAKE_LOG")
        def go(old):
            self.assertIn("\nEmpfangen: ", self.recv("--accept-all", FAKE_OLD=old).stdout)
            self.assertNotIn("dialog", self.log.read_text())
        self.both(go)

    def test_send(self):
        f = self.tmp / "x.jpg"; f.touch()
        def go(old):
            r = self.cli("send", str(f), text="1\n", FAKE_OLD=old)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('1) Annas "iPhone"', r.stdout)
            self.assertIn(f"start send --to abc -- {f}", self.log.read_text())
            r = self.cli("send", "--to", "abc", str(f), FAKE_OLD=old, FAKE_DECLINE="1")
            self.assertEqual(r.returncode, 1); self.assertIn("abgelehnt", r.stdout)
        self.both(go)

    def test_radio_failure(self):
        def go(old):
            r = self.recv(FAKE_OLD=old, FAKE_FAIL="1")
            self.assertEqual(r.returncode, 1); self.assertIn("no usable card", r.stdout)
        self.both(go)

    def test_signals_give_wifi_back(self):
        for sig in ("INT", "TERM", "KILL"):
            with self.subTest(sig=sig):
                self.log.write_text("")
                p = subprocess.Popen([sys.executable, "-m", "airdrop", "--dir", str(self.tmp)],
                                     cwd=HERE.parent, stdout=subprocess.DEVNULL)
                while "answer" not in self.log.read_text(): time.sleep(.05)
                subprocess.run(["kill", f"-{sig}", str(p.pid)]); p.wait(20); time.sleep(.5)
                self.assertIn("stop radio", self.log.read_text())


class Risk(Base):
    def check(self, driver, release):
        with mock.patch.dict(os.environ, AIRDROP_FORCE=""), \
             mock.patch("glob.glob", return_value=[f"/x/{driver}"]), \
             mock.patch("os.uname", return_value=mock.Mock(release=release)):
            return bool(core.risk())

    def test_only_intel_on_7(self):
        self.assertTrue(self.check("iwlwifi", "7.2.14-arch1-1"))
        self.assertFalse(self.check("iwlwifi", "6.18.60-1-lts"))
        self.assertFalse(self.check("mt7925e", "7.2.14-arch1-1"))


class LateAnswer(Base):
    def test_late_yes_does_not_reach_next_request(self):
        q = queue.Queue()
        with mock.patch.dict(os.environ, FAKE_OLD="1"):
            r = core.Receiver(str(self.tmp), q.put, False)
        self.addCleanup(r.wait)
        while q.get(timeout=5)["event"] != "request": pass
        r.asked -= core.ANSWER_SECONDS + 1
        self.assertFalse(r.answer(1, True))
        time.sleep(.2); self.assertNotIn("answer", self.log.read_text())


@unittest.skipUnless(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")
                     or os.environ.get("GDK_BACKEND"), "kein Display")
class Gui(Base):
    def drive(self, **env):
        shots = os.environ.get("SHOTS", "")
        r = subprocess.run([sys.executable, str(HERE / "drive_gui.py"), str(self.tmp), shots],
                           env={**os.environ, **env}, capture_output=True, text=True, timeout=50)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotIn("CRITICAL", r.stderr)
        log = self.log.read_text()
        self.assertIn("start send --to abc", log)
        self.assertEqual(log.count("start radio"), log.count("stop radio"), log)

    def test_json(self): self.drive()
    def test_text(self): self.drive(FAKE_OLD="1", SHOTS="")


if __name__ == "__main__":
    unittest.main()
