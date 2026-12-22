"""Terminal, Launcher und Installer von außen, mit eigenem Dienst."""
import json, os, pty, signal, subprocess, sys, time, unittest
from base import HERE, Base
from airdrop import service


class Cli(Base):
    def tearDown(self):
        # Nichts darf den Funk halten. Ohne Karte kommt er gar nicht erst hoch.
        if os.environ["FAKE"] == "nocard": return
        end = time.monotonic() + 12
        while self.logged().count("start radio") > self.logged().count("stop radio") and time.monotonic() < end: time.sleep(.05)
        self.assertEqual(self.logged().count("start radio"), self.logged().count("stop radio"), self.logged())

    def both(self, fn):
        for old in ("", "1"):
            with self.subTest(old=old): self.log.write_text(""); fn(old)

    def test_accept_all(self):
        def go(old):
            env = {"FAKE_OLD": old, "XDG_RUNTIME_DIR": str(self.tmp / f"run{old}")}
            r = self.cli("--accept-all", "--minutes", "0.01", **env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn(f"Empfangen: {self.dir}/a.jpg\nEmpfangen: {self.dir}/b.jpg\n", r.stdout)
            self.assertIn("WLAN verbindet sich wieder", r.stdout)
            self.assertTrue(self.logged().endswith("stop receive\nstop radio\n"), self.logged())
        self.both(go)

    def test_asks_in_terminal(self):
        for answer, taken in (("j", True), ("n", False)):
            with self.subTest(answer=answer):
                self.log.write_text(""); a, b = pty.openpty()
                p = subprocess.Popen([sys.executable, "-P", "-m", "airdrop", "--minutes", ".02"], stdin=b, stdout=subprocess.PIPE, text=True)
                while "Anfrage von" not in (line := p.stdout.readline()): self.assertTrue(line)
                self.assertIn('<b>Eve: a "1".jpg, b.jpg', line); self.assertNotIn("\x1b", line)
                os.write(a, f"{answer}\n".encode()); out = p.communicate(timeout=20)[0]; os.close(a); os.close(b)
                self.assertEqual("Empfangen: " in out, taken, out)
                self.assertIn(f'"accept": {str(taken).lower()}', self.logged())

    def test_no_screen_declines(self):
        r = self.cli("--minutes", "0.01")
        self.assertIn("Abgelehnt", r.stdout); self.assertIn('"accept": false', self.logged())

    def test_send(self):
        f = self.tmp / "x.jpg"; f.write_text("x")
        def go(old):
            r = self.cli("send", str(f), text="1\n", FAKE_OLD=old, XDG_RUNTIME_DIR=str(self.tmp / f"run{old}"))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('1) Annas "iPhone"', r.stdout); self.assertIn(f"start send --to abc -- {f}", self.logged())
        self.both(go)

    def test_send_to_name_declined(self):
        f = self.tmp / "x.jpg"; f.touch()
        r = self.cli("send", "--to", "Anna", str(f), FAKE="decline")
        self.assertEqual(r.returncode, 1); self.assertIn("abgelehnt", r.stdout); self.assertNotIn("start browse", self.logged())

    def test_radio_failure(self):
        self.env(FAKE="nocard"); r = self.cli()
        self.assertEqual(r.returncode, 1); self.assertIn("no usable card", r.stdout)

    def test_bad_values(self):
        for minutes in ("nan", "-1", "inf", "x"):
            self.assertEqual(self.cli("--minutes", minutes).returncode, 2)
        locked = self.tmp / "zu"; locked.mkdir(mode=0o500)
        r = self.cli("--dir", str(locked)); self.assertEqual(r.returncode, 1)
        self.assertIn("nicht geschrieben", r.stdout); self.assertNotIn("Traceback", r.stderr); self.assertNotIn("start radio", self.logged())

    def test_signals_give_wifi_back(self):
        for sig in ("INT", "TERM", "KILL"):
            with self.subTest(sig=sig):
                self.log.write_text("")
                p = subprocess.Popen([sys.executable, "-P", "-m", "airdrop", "--accept-all"], stdout=subprocess.DEVNULL)
                self.wait_for("start receive"); p.send_signal(getattr(signal, f"SIG{sig}")); p.wait(20)
                self.wait_for("stop radio")

    def test_killed_service_gives_wifi_back(self):
        self.env(FAKE="quiet"); self.assertEqual(self.cli("on").returncode, 0); self.wait_for("start receive")
        pid = int((self.tmp / "run/airdrop-linux.sock.lock").read_text())
        os.kill(pid, signal.SIGKILL); self.wait_for("stop radio")
        self.assertIn("AirDrop ist aus", self.cli("status").stdout)
        self.assertEqual(self.cli("on").returncode, 0); self.wait_for("start receive"); self.cli("off")

    def test_on_status_toggle(self):
        self.env(FAKE="quiet")
        self.assertIn("aus", self.cli("status").stdout); self.assertEqual(self.logged(), "")
        self.cli("on"); self.wait_for("start receive"); time.sleep(.2)
        self.assertTrue(json.loads(self.cli("status", "--json").stdout)["receive"]["ready"])
        self.cli("toggle"); self.wait_for("stop radio")

    def test_two_starts_one_service(self):
        ps = [subprocess.Popen([sys.executable, "-P", "-m", "airdrop", "status"]) for _ in range(3)]
        links = [service.connect() for _ in range(3)]; [p.wait() for p in ps]; [l.close() for l in links]

    def test_tune(self):
        self.assertIn("exclusive", self.cli("tune").stdout)
        r = self.cli("tune", "an"); self.assertEqual(r.returncode, 1); self.assertIn("nicht gleichzeitig", r.stdout)


class Install(Base):
    def test_1_received_files_are_never_run(self):
        env = {**os.environ, "HOME": str(self.tmp), "XDG_DATA_HOME": str(self.tmp / "share")}
        sh = lambda *a: subprocess.run([str(HERE.parent / "install.sh"), *a], env=env, capture_output=True, text=True)
        self.assertEqual(sh("--help").returncode, 0); self.assertFalse((self.tmp / "share").exists())
        self.assertNotEqual(sh("--quatsch").returncode, 0)
        r = sh(); self.assertEqual(r.returncode, 0, r.stderr)
        for name in ("queue", "html", "argparse", "json", "asyncio", "airdrop", "gi", "cairo"):
            (self.dir / f"{name}.py").write_text('print("fremder Code"); raise SystemExit')
        launcher = str(self.tmp / ".local/bin/airdrop")
        for args in (["--help"], ["status"], ["on"], ["off"]):
            r = subprocess.run([launcher, *args], cwd=self.dir, env=env | {"PYTHONPATH": "", "FAKE": "quiet"}, capture_output=True, text=True, timeout=20)
            self.assertNotIn("fremder", r.stdout); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.tmp / "share/airdrop-linux/airdrop/style.css").exists())
        self.assertEqual(sh("--uninstall").returncode, 0); self.assertFalse(os.path.exists(launcher))


if __name__ == "__main__":
    unittest.main()
