"""Einbau in MacShell: nur zusätzliche Zeilen, wiederholbar, restlos entfernbar."""
import difflib, importlib.util, os, shutil, subprocess, sys, unittest
from pathlib import Path
from base import HERE, Base

SCRIPT = HERE.parent / "macshell/install.py"
spec = importlib.util.spec_from_file_location("macshell_install", SCRIPT)
installer = importlib.util.module_from_spec(spec); spec.loader.exec_module(installer)


class MacShell(Base):
    def setUp(self):
        super().setUp(); self.bar = self.tmp / "MacBar.qml"
        self.old = "".join(f"vorher {i}\n{where} rest\nnachher {i}\n" for i, (where, *_) in enumerate(installer.PATCHES))
        self.bar.write_text(self.old)

    def run_it(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), "--dir", str(self.tmp), *args], capture_output=True, text=True)

    def test_in_again_and_out(self):
        self.assertEqual(self.run_it().returncode, 0); new = self.bar.read_text()
        self.assertFalse([l for l in difflib.ndiff(self.old.splitlines(), new.splitlines()) if l.startswith("- ")])
        self.assertTrue((self.tmp / "AirDropLink.qml").exists())
        self.assertEqual(self.run_it().returncode, 0); self.assertEqual(self.bar.read_text(), new)
        self.assertEqual(self.run_it("--remove").returncode, 0); self.assertEqual(self.bar.read_text(), self.old)
        self.assertFalse((self.tmp / "AirDropLink.qml").exists())

    def test_unknown_version_is_left_alone(self):
        for text in (self.old.replace(installer.PATCHES[3][0], "umgebaut"), self.old * 2):
            self.bar.write_text(text); r = self.run_it()
            self.assertEqual(r.returncode, 1); self.assertIn("nichts geändert", r.stderr)
            self.assertEqual(self.bar.read_text(), text); self.assertFalse((self.tmp / "AirDropLink.qml").exists())

    def test_fits_installed_version(self):
        real = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "quickshell/MacShell/MacBar.qml"
        if not real.exists(): self.skipTest("MacShell ist nicht installiert")
        clean = installer.strip(real.read_text())
        self.assertEqual(installer.strip(installer.insert(clean)), clean)


if __name__ == "__main__":
    unittest.main()
