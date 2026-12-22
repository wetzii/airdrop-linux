"""Bedient die GUI gegen das nachgespielte owly; optional Bilder nach argv[2]."""
import os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from airdrop import gui
from airdrop.gui import Gio, GLib, Gtk

tmp, shots = sys.argv[1], sys.argv[2] if not os.environ.get("FAKE_OLD") else ""
app = gui.App(); app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
state = {"ok": False}

def shot(win, name):
    if not shots: return
    w, h = win.get_width(), win.get_height()
    snap = Gtk.Snapshot(); Gtk.WidgetPaintable.new(win).snapshot(snap, w, h)
    if node := snap.to_node():
        win.get_native().get_renderer().render_texture(node, None).save_to_png(f"{shots}/{name}.png")

def until(what, cond):
    end = time.monotonic() + 12
    while not cond():
        if time.monotonic() > end: raise TimeoutError(what)
        yield
    for _ in range(8): yield

def script():
    yield from until("window", lambda: app.window and app.window.get_width())
    w = app.window; w.folder = tmp; w.dir_row.set_subtitle("~/Downloads"); shot(w, "start")
    w.switch.set_active(True)
    yield from until("request", lambda: w.requests); shot(w, "anfrage")
    dlg = next(iter(w.requests.values()))[0]
    dlg.emit("response", "yes"); dlg.force_close()
    yield from until("received", lambda: w.recent.get_visible()); shot(w, "empfangen")
    w.send([os.path.join(tmp, "a.jpg")]); d = w.get_visible_dialog()
    yield from until("device", lambda: d.found); shot(w, "senden")
    d.send("abc", "iPhone")
    yield from until("sent", lambda: d.status.get_title() == "Gesendet")
    assert w.hub.state == "on", "Empfangen muss weiterlaufen"
    d.force_close()
    state["ok"] = True
    w.close()  # muss den Funk freigeben und beenden

steps = script()
def step():
    try: next(steps)
    except StopIteration: return False
    except Exception as e:
        print("FEHLER", repr(e)); app.quit(); return False
    return True
GLib.timeout_add(50, step)
app.run([])
sys.exit(0 if state["ok"] else 1)
