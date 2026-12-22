"""Das Fenster, gesteuert über drive_gui.py. Braucht einen Bildschirm; Bilder mit SHOTS=ordner."""
import os, subprocess, sys, time, unittest
from base import HERE, Base

SCREEN = os.environ.get("WAYLAND_DISPLAY", "")
if SCREEN and "/" not in SCREEN: SCREEN = f"{os.environ['XDG_RUNTIME_DIR']}/{SCREEN}"
X11 = os.environ.get("DISPLAY", "")


@unittest.skipUnless(SCREEN or X11, "kein Bildschirm")
class Gui(Base):
    def drive(self, how, **env):
        self.env(**env)
        r = subprocess.run([sys.executable, "-P", str(HERE / "drive_gui.py"), how, str(self.dir), os.environ.get("SHOTS", "")],
                           env=os.environ | {"WAYLAND_DISPLAY": SCREEN, "DISPLAY": X11}, capture_output=True, text=True, timeout=50)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for bad in ("Traceback", "CRITICAL"): self.assertNotIn(bad, r.stderr)

    def gone(self):
        self.wait_for("stop radio", 15); time.sleep(.2)
        self.assertEqual(self.logged().count("start radio"), self.logged().count("stop radio"), self.logged())

    def test_receive_and_send(self): self.drive("full"); self.gone()
    def test_receive_and_send_text(self): self.drive("full", FAKE_OLD="1"); self.gone()
    def test_escape_declines(self): self.drive("decline"); self.assertIn('"accept": false', self.logged()); self.gone()
    def test_errors(self): self.drive("errors", FAKE="nocard")
    def test_service_dies(self): self.drive("service_dies", FAKE="quiet"); self.gone()

    def test_11_close_while_receiving(self):
        self.drive("close_while_receiving", FAKE="slow", FAKE_TICKS="25")
        self.assertNotIn("stop receive", self.logged()); self.gone()
        self.assertTrue(any(f.is_file() for f in self.dir.iterdir()), "Datei muss fertig werden")


if __name__ == "__main__":
    unittest.main()
