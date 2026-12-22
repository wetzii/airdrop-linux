"""Bedient das echte Fenster gegen das nachgespielte owly: drive_gui.py ABLAUF ORDNER [BILDER]"""
import os, signal, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from airdrop import gui
from airdrop.gui import Gdk, Gio, GLib, Gtk

how, tmp, shots = sys.argv[1], sys.argv[2], (sys.argv[3:] or [""])[0]
app = gui.App(Gio.ApplicationFlags.NON_UNIQUE)
state = {"ok": False}

def shot(name):
    if not shots: return
    win = app.window; w, h = win.get_width(), win.get_height()
    snap = Gtk.Snapshot(); Gtk.WidgetPaintable.new(win).snapshot(snap, w, h)
    if node := snap.to_node():
        win.get_native().get_renderer().render_texture(node, None).save_to_png(f"{shots}/{how}-{name}.png")

def until(what, cond, seconds=12):
    end = time.monotonic() + seconds
    while not cond():
        if time.monotonic() > end: raise TimeoutError(f"{what}: {app.window and app.window.headline.get_label()!r}")
        yield
    for _ in range(8): yield

def find(w, text):
    """Der sichtbare Knopf mit diesem Text, so wie ein Mensch ihn sucht."""
    if isinstance(w, Gtk.Button) and (w.get_label() or w.get_tooltip_text() or "").startswith(text) and w.get_mapped(): return w
    c = w.get_first_child()
    while c:
        if hit := find(c, text): return hit
        c = c.get_next_sibling()

def click(text):
    b = find(app.window, text); assert b and b.is_sensitive(), f"kein Knopf {text!r}"; b.emit("clicked")

def titled(text): return lambda: app.window.headline.get_label() == text

def ready():
    yield from until("Fenster", lambda: app.window and app.window.get_width() and app.window.state)
    w = app.window; assert titled("AirDrop")() and not w.switch.get_active()
    w.client.send("folder", path=tmp); w.switch.set_active(True)
    yield from until("Start", titled("Startet …"))
    yield w

def full():
    w = None
    for w in ready():
        if w is None: yield
    yield from until("Anfrage", w.sheet.get_reveal_child); yield from until("Ablehnen", lambda: find(w, "Ablehnen (")); shot("anfrage")
    assert w.get_focus() is w.no, "Eingabetaste darf nie aus Versehen annehmen"
    click("Annehmen")
    yield from until("empfangen", w.recent_box.get_visible); shot("empfangen")
    assert not w.sheet.get_reveal_child() and find(w, "Öffnen") and find(w, "Im Ordner zeigen")
    w.send([os.path.join(tmp, "b.jpg")])
    yield from until("Gerät", lambda: "abc" in w.radar.avatars); shot("senden")
    w.radar.avatars["abc"].clicked()
    yield from until("gesendet", titled("Gesendet")); shot("gesendet")
    assert w.switch.get_active() and w.state["receive"]["ready"], "Empfangen muss weiterlaufen"
    yield from until("zurück", titled("Bereit"))

def decline():
    for w in ready():
        if w is None: yield
    yield from until("Anfrage", w.sheet.get_reveal_child)
    assert w.on_key(None, Gdk.KEY_Escape)
    yield from until("weg", lambda: not w.sheet.get_reveal_child() and w.asked is None)
    assert not w.recent_box.get_visible()

def close_while_receiving():
    for w in ready():
        if w is None: yield
    yield from until("Anfrage", w.sheet.get_reveal_child); click("Annehmen")
    yield from until("läuft", titled("Wird empfangen")); shot("laeuft")
    assert not w.folder.is_sensitive()

def service_dies():
    for w in ready():
        if w is None: yield
    yield from until("bereit", titled("Bereit"))
    pid = int(Path(f"{gui.service.socket_path()}.lock").read_text())
    os.kill(pid, signal.SIGKILL)
    yield from until("neuer Dienst", titled("AirDrop"))
    assert not w.switch.get_active()
    w.switch.set_active(True); yield from until("wieder bereit", titled("Bereit"))

def errors():
    for w in ready():
        if w is None: yield
    yield from until("aus", lambda: titled("AirDrop")() and not w.switch.get_active())
    assert "no usable card" in w.state["note"]["text"]
    w.send([tmp]); assert not w.state["send"]

steps = globals()[how]()
def step():
    try: next(steps)
    except StopIteration: state["ok"] = True; app.window.close(); return False
    except Exception as e:
        print("FEHLER", repr(e)); app.quit(); return False
    return True
GLib.timeout_add(40, step)
app.run([])
sys.exit(0 if state["ok"] else 1)
