"""Alle Tests gleichzeitig: python3 tests [Teil des Namens]"""
import os, subprocess, sys, time, unittest
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))


def ids(suite):
    for t in suite:
        yield from ids(t) if isinstance(t, unittest.TestSuite) else [t.id()]


def one(name):
    start = time.monotonic()
    r = subprocess.run([sys.executable, "-m", "unittest", name], cwd=HERE, capture_output=True, text=True)
    return name, r, time.monotonic() - start


names = [n for n in ids(unittest.defaultTestLoader.discover(str(HERE))) if not sys.argv[1:] or sys.argv[1] in n]
bad, skipped = 0, 0
with ThreadPoolExecutor(min(8, os.cpu_count() or 2)) as pool:
    for f in as_completed([pool.submit(one, n) for n in names]):
        name, r, took = f.result()
        skipped += "skipped" in r.stderr
        bad += r.returncode != 0
        print(f"{'FEHLER' if r.returncode else 'ok':6} {took:5.1f} s  {name}" + (f"\n{r.stdout}{r.stderr}" if r.returncode else ""))
print(f"{len(names)} Tests, {bad} Fehler, {skipped} übersprungen")
sys.exit(bool(bad))
