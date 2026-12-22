"""Das Fenster. Zeigt nur den Zustand des Dienstes und schickt ihm Befehle."""
import json
import os
import signal
import socket
import threading
import time
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from . import core, service
from .cli import human
from .glass import BLUE, Avatar, Backdrop, Glass, Radar, dark

APP_ID = "io.github.wetzii.AirDrop"
HINT = "iPhone entsperren und AirDrop auf\n„Jeder für 10 Minuten“ stellen"
SENDING = ("waiting", "sending")


class Client:
    """Verbindung zum Dienst in einem Thread, damit das Fenster nie wartet."""

    def __init__(self, on_message):
        self.on_message, self.sock, self.queue, self.closed = on_message, None, [], False
        self.lock = threading.Lock()
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while not self.closed:
            try:
                sock = service.connect()
            except OSError as e:
                GLib.idle_add(self._give, {"error": f"Der AirDrop-Dienst startet nicht: {e}"})
                time.sleep(2)
                continue
            with self.lock:
                self.sock, queue, self.queue = sock, [b'{"cmd": "hello", "app": true}\n', *self.queue], []
            for line in queue:
                self._write(sock, line)
            try:
                for line in sock.makefile("rb"):
                    GLib.idle_add(self._give, core.parse(line))
            except OSError:
                pass
            with self.lock:
                self.sock = None
            time.sleep(.5)

    def _give(self, msg):
        if not self.closed:
            self.on_message(msg)
        return GLib.SOURCE_REMOVE

    @staticmethod
    def _write(sock, line):
        try:
            sock.sendall(line)
        except OSError:
            pass

    def send(self, cmd, **args):
        line = (json.dumps({"cmd": cmd, "seq": 0} | args) + "\n").encode()
        with self.lock:
            if self.sock is None:
                return self.queue.append(line)
        self._write(self.sock, line)

    def close(self):
        self.closed = True
        with self.lock:
            if self.sock:
                self.sock.shutdown(socket.SHUT_RDWR)


def label(text="", *classes, **kw):
    w = Gtk.Label(label=text, **kw)
    for c in classes:
        w.add_css_class(c)
    return w


def box(*children, vertical=True, spacing=0, **kw):
    w = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=spacing, **kw)
    for c in children:
        w.append(c)
    return w


def line():
    w = Gtk.Box()
    w.add_css_class("line")
    return w


def button(text, clicked, *classes, icon=None, tip=None, **kw):
    w = Gtk.Button(**({"icon_name": icon} if icon else {"label": text}), tooltip_text=tip, **kw)
    for c in classes:
        w.add_css_class(c)
    w.connect("clicked", lambda *_: clicked())
    if icon:
        w.update_property([Gtk.AccessibleProperty.LABEL], [tip or text])
    return w


def texts(name, value):
    return box(label(name, "name", xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE),
               label(value, "value", xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE), hexpand=True,
               valign=Gtk.Align.CENTER)


def left_over(done, total, rate):
    """„4,1 MB von 12 MB · 900 KB/s · noch 9 s“, soweit bekannt."""
    parts = [f"{human(done)} von {human(total)}" if total else human(done)]
    if rate:
        parts.append(f"{human(rate)}/s")
        if total > done:
            s = int((total - done) / rate) + 1
            parts.append(f"noch {s} s" if s < 60 else f"noch {s // 60}:{s % 60:02d} min")
    return " · ".join(parts)


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="AirDrop", default_width=420, default_height=740,
                         width_request=360, height_request=480)
        self.add_css_class("airdrop")
        self.state, self.note, self.asked, self.shown, self.done = None, None, None, None, None
        self.quiet, self.beat = False, 0

        # Hyprland zeichnet das Fenster dahinter weich, sonst wäre Durchsicht nur unleserlich.
        self.backdrop = Backdrop("HYPRLAND_INSTANCE_SIGNATURE" in os.environ)
        self.radar = Radar()
        self.radar.moved = self.glow
        self.headline = label("AirDrop", "headline", wrap=True, justify=Gtk.Justification.CENTER)
        self.detail = label("", "detail", "numeric", wrap=True, justify=Gtk.Justification.CENTER, margin_top=5)

        self.switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.switch.connect("notify::active", self.on_switch)
        self.wifi = texts("Empfangen", "")
        self.where = texts("Zielordner", "")
        folder = button("", self.pick_folder, "row")
        folder.set_child(box(self.where, Gtk.Image(icon_name="go-next-symbolic", opacity=.5), vertical=False, spacing=12))
        folder.update_property([Gtk.AccessibleProperty.LABEL], ["Zielordner ändern"])
        self.folder = folder
        row = box(self.wifi, self.switch, vertical=False, spacing=12)
        row.add_css_class("row")
        self.settings = Glass(box(row, line(), folder), margin_top=18)

        self.main = Glass(button("Dateien senden …", self.on_main, "pill", "main",
                                 tip="Oder Dateien ins Fenster ziehen"), radius=21, tint=BLUE)
        self.other = Glass(button("Schließen", lambda: self.client.send("cancel"), "pill"), radius=21, visible=False)
        buttons = box(self.other, self.main, vertical=False, spacing=10, halign=Gtk.Align.CENTER, margin_top=16)

        self.problem = label("", wrap=True, xalign=0, hexpand=True)
        self.problem.add_css_class("notice")
        self.fix = button("", self.on_fix, "pill")
        self.notice = Glass(box(self.problem, self.fix), radius=20, visible=False, margin_top=14)

        self.recent = box()
        self.recent_box = box(
            box(label("Zuletzt empfangen", "section", xalign=0, hexpand=True),
                button("", lambda: self.client.send("clear"), "small", icon="edit-clear-all-symbolic", tip="Liste leeren"),
                vertical=False, margin_start=14, margin_end=6),
            Glass(self.recent), margin_top=16, spacing=7, visible=False)

        body = box(self.radar, self.headline, self.detail, self.notice, self.settings, buttons, self.recent_box,
                   margin_start=20, margin_end=20, margin_top=36, margin_bottom=24)
        scroll = Gtk.ScrolledWindow(child=Adw.Clamp(child=body, maximum_size=440), vexpand=True,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER)
        content = Gtk.Overlay(child=scroll)  # die Wellen laufen unter der Titelleiste durch
        content.add_overlay(self.title_bar())

        self.sheet = self.request_sheet()
        overlay = Gtk.Overlay(child=self.backdrop)
        for w in (content, self.sheet):
            overlay.add_overlay(w)
        self.toasts = Adw.ToastOverlay(child=overlay)
        self.set_content(self.toasts)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("enter", lambda *_: (content.add_css_class("drop"), Gdk.DragAction.COPY)[1])
        drop.connect("leave", lambda *_: content.remove_css_class("drop"))
        drop.connect("drop", lambda _, value, *__: (self.send([f.get_path() for f in value.get_files()]), True)[1])
        self.add_controller(drop)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)
        self.connect("notify::is-active", lambda *_: (self.add_css_class if self.is_active() else
                                                      self.remove_css_class)("focused"))
        self.connect("close-request", self.on_close)
        Adw.StyleManager.get_default().connect("notify::dark", self.on_theme)
        self.on_theme()
        self.client = Client(self.on_message)
        self.timer = GLib.timeout_add(250, self.on_beat)

    def on_theme(self, *_):
        (self.add_css_class if dark() else self.remove_css_class)("night")
        for w in (self.backdrop, self.radar, self.settings, self.main, self.other, self.notice):
            w.queue_draw()

    def title_bar(self):
        def light(kind, clicked, tip):
            return button("", clicked, kind, icon=f"window-{kind}-symbolic", tip=tip, valign=Gtk.Align.CENTER,
                          focus_on_click=False)
        lights = box(light("close", self.close, "Schließen"), light("minimize", self.minimize, "Minimieren"),
                     light("maximize", lambda: self.unmaximize() if self.is_maximized() else self.maximize(), "Vergrößern"),
                     vertical=False, spacing=8, margin_start=16)
        lights.add_css_class("lights")
        bar = Gtk.CenterBox(start_widget=lights, center_widget=label("AirDrop", "bar-title"), height_request=44)
        return Gtk.WindowHandle(child=bar, valign=Gtk.Align.START)

    def request_sheet(self):
        self.who = Gtk.Box(halign=Gtk.Align.CENTER)
        self.question = label("", "question", wrap=True, justify=Gtk.Justification.CENTER)
        self.files = label("", "files", wrap=True, justify=Gtk.Justification.CENTER)
        self.full = label("Dafür ist nicht genug Platz frei.", "warning", visible=False)
        self.no = button("Ablehnen", lambda: self.answer(False), "pill", hexpand=True)
        yes = button("Annehmen", lambda: self.answer(True), "pill", "main", hexpand=True)
        inner = box(self.who, self.question, self.files, self.full,
                    box(Glass(self.no, radius=21), Glass(yes, radius=21, tint=BLUE), vertical=False, spacing=10,
                        homogeneous=True, margin_top=12), spacing=8)
        inner.add_css_class("sheet")
        card = Glass(inner, radius=34, veil=.62, margin_start=18, margin_end=18, margin_bottom=18)
        slide = Gtk.Revealer(child=Adw.Clamp(child=card, maximum_size=420), valign=Gtk.Align.END, vexpand=True,
                             transition_type=Gtk.RevealerTransitionType.SLIDE_UP, transition_duration=320)
        slide.set_overflow(Gtk.Overflow.VISIBLE)
        scrim = box(slide)
        scrim.add_css_class("scrim")
        fade = Gtk.Revealer(child=scrim, transition_type=Gtk.RevealerTransitionType.CROSSFADE, transition_duration=220,
                            can_target=False)
        self.slide = slide
        return fade

    # --- Zustand -> Bild ---------------------------------------------------
    def on_message(self, msg):
        if "state" in msg:
            first, self.state = self.state is None, msg["state"]
            note = self.state["note"]
            if first:
                self.note = note["n"] if note else 0
            elif note and note["n"] > self.note:
                self.note = note["n"]
                self.toast(note["text"])
            self.render()
        elif msg.get("error"):
            self.toast(msg["error"])
            if self.state:
                self.render()  # z. B. Schalter zurück

    def on_beat(self):
        """Viermal je Sekunde: Countdowns, auch ohne Nachricht vom Dienst."""
        self.beat += 1
        if self.state and self.get_mapped() and (self.state["requests"] or self.beat % 4 == 0 and
                                                 (self.state["receive"]["until"] or self.done)):
            self.render()
        return GLib.SOURCE_CONTINUE

    def glow(self, level):
        self.backdrop.glow = level
        self.backdrop.queue_draw()

    def render(self):
        s, rec, out = self.state, self.state["receive"], self.state["send"]
        running = s["running"][0] if s["running"] else None
        keeps = s["keeps_wifi"]
        ok = not s["problem"]
        self.quiet = True
        self.switch.set_active(rec["on"] and not rec["draining"])
        self.quiet = False
        self.switch.set_sensitive(ok)
        self.folder.set_sensitive(not (s["running"] or s["requests"]))
        self.wifi.get_last_child().set_label("Endet nach der Übertragung" if rec["draining"] else
                                             "Das WLAN bleibt verbunden" if keeps else "Trennt das WLAN, solange es an ist")
        home = os.path.expanduser("~")
        self.where.get_last_child().set_label(rec["folder"].replace(home, "~", 1) if rec["folder"].startswith(home)
                                              else rec["folder"])
        self.notice.set_visible(not ok)
        self.problem.set_label(s["problem"])
        self.fix.set_label("Details" if s["risk"] else "Befehl kopieren")

        people, title, text = {}, "AirDrop", "Fotos und Dateien direkt vom iPhone"
        main, other = "Dateien senden …", None
        if out:
            title, text, main, other = self.render_send(out, people)
        elif running:
            title, text = "Wird empfangen", left_over(running["bytes"], running["size"], running["rate"])
            people["in"] = (running["sender"], None)
        elif rec["ready"]:
            left = max(0, int(rec["until"] - time.time())) if rec["until"] else None
            title = "Bereit"
            text = f"Sichtbar als „{os.uname().nodename}“\n" + (
                f"Endet ohne Aktivität in {left // 60}:{left % 60:02d}" if left is not None else HINT.replace("\n", " "))
        elif rec["on"] or s["radio"] == "starting":
            title, text = "Startet …", "Gleich ist dieser Computer sichtbar" if keeps else "Das WLAN wird getrennt"
        elif s["radio"] == "stopping":
            title, text = "Wird beendet …", "Einen Moment" if keeps else "Das WLAN verbindet sich wieder"
        self.headline.set_label(title)
        self.detail.set_label(text)
        self.main.get_child().set_label(main)
        self.main.set_sensitive(ok)
        blue = ok and main != "Abbrechen"
        self.main.tint = BLUE if blue else None
        (self.main.get_child().add_css_class if blue else self.main.get_child().remove_css_class)("main")
        self.main.queue_draw()
        self.other.set_visible(bool(other))
        if other:
            self.other.get_child().set_label(other)

        self.radar.show(people, rec["ready"] or bool(running) or bool(out and out["phase"] in service.BUSY))
        if running and "in" in self.radar.avatars:
            self.ring(self.radar.avatars["in"], running["bytes"], running["size"])
        if out and out["target"] and (a := self.radar.avatars.get("out")):
            a.done = out["phase"] == "done"
            if out["phase"] == "sending":
                self.ring(a, out["bytes"], out["total"])
            else:
                a.progress, a.spin = None, (a.spin or 0) if out["phase"] == "waiting" else None
            a.queue_draw()
        self.radar.start()
        self.render_request(s["requests"][0] if s["requests"] else None)
        self.render_recent(s["recent"][:12])

    @staticmethod
    def ring(avatar, done, total):
        avatar.progress = done / total if total and done else None
        avatar.spin = None if avatar.progress else avatar.spin or 0
        avatar.queue_draw()

    def render_send(self, out, people):
        """Gibt (Titel, Text, großer Knopf, zweiter Knopf) zurück."""
        n, phase = len(out["files"]), out["phase"]
        what = (out["names"][0] if n == 1 else f"{n} Dateien") + f" · {human(out['size'])}"
        if phase != "done":
            self.done = None
        if phase in (*SENDING, "done") or phase == "failed" and out["target"]:
            people["out"] = (out["target"], None)
        elif phase == "searching":
            for d in out["devices"]:
                people[d["id"]] = (d["name"], lambda i=d["id"]: self.client.send("pick", device=i))
        if phase == "starting":
            return "Startet …", what, "Abbrechen", None
        if phase == "searching":
            if out["devices"]:
                return "An wen senden?", what, "Abbrechen", None
            return "Suche Geräte", HINT, "Abbrechen", None
        if phase == "waiting":
            return f"Warte auf {out['target']}", f"Dort annehmen: {what}", "Abbrechen", None
        if phase == "sending":
            return "Wird gesendet", left_over(out["bytes"], out["total"], out["rate"]), "Abbrechen", None
        if phase == "done":
            self.done = self.done or time.monotonic()
            if time.monotonic() - self.done > 4:
                self.done = None
                self.client.send("cancel")
            return "Gesendet", f"{what}\nan {out['target']}", "Dateien senden …", None
        return "Hat nicht geklappt", out["reason"], "Erneut suchen", "Schließen"

    def render_request(self, ask):
        if ask and ask["id"] != self.asked:
            self.asked = ask["id"]
            if old := self.who.get_first_child():
                self.who.remove(old)
            self.who.append(Avatar(ask["sender"]))
            n, names = len(ask["items"]), ask["items"]
            links = all(i.startswith(("http://", "https://")) for i in names)
            thing = ("einen Link" if links else "eine Datei") if n == 1 else f"{n} {'Links' if links else 'Dateien'}"
            self.question.set_label(f"möchte {thing} senden")
            self.files.set_label("\n".join(names[:4]) + (f"\n… und {n - 4} weitere" if n > 4 else "")
                                 + (f"\n{human(ask['size'])}" if ask["size"] else ""))
            self.full.set_visible(ask["full"])
            if not self.is_active():
                core.notify(f"{ask['sender']} möchte {thing} senden", "\n".join(names[:4]))
                self.present()
            self.no.grab_focus()
        if ask:
            self.no.set_label(f"Ablehnen ({max(0, int(ask['until'] - time.time()))})")
        elif not self.state["requests"]:
            self.asked = None
        self.sheet.set_reveal_child(bool(ask))
        self.sheet.set_can_target(bool(ask))
        self.slide.set_reveal_child(bool(ask))

    def render_recent(self, items):
        key = [r["n"] for r in items]
        if key == self.shown:
            return
        self.shown = key
        while child := self.recent.get_first_child():
            self.recent.remove(child)
        for r in items:
            if self.recent.get_first_child():
                self.recent.append(line())
            value, web = r["value"], r["value"].startswith(("https://", "http://"))
            if r["kind"] == "file":
                kind, _ = Gio.content_type_guess(r["name"], None)
                icon = Gtk.Image(gicon=Gio.content_type_get_icon(kind), pixel_size=30)
                what = [button("", lambda v=value: self.reveal(v), "small", icon="folder-symbolic", tip="Im Ordner zeigen"),
                        button("", lambda v=value: self.open(v), "small", icon="view-reveal-symbolic", tip="Öffnen")]
            else:
                icon = Gtk.Image(icon_name="web-browser-symbolic", pixel_size=20, width_request=30)
                what = [button("", lambda v=value: self.copy(v), "small", icon="edit-copy-symbolic", tip="Kopieren")]
                if web:  # nie automatisch öffnen
                    what.append(button("", lambda v=value: Gtk.UriLauncher.new(v).launch(self, None, None), "small",
                                       icon="view-reveal-symbolic", tip="Öffnen"))
            when = time.strftime("%H:%M", time.localtime(r["time"]))
            row = box(icon, texts(r["name"], f"von {r['sender']} · {when}" if r["sender"] else when), *what,
                      vertical=False, spacing=10)
            row.add_css_class("row")
            self.recent.append(row)
        self.recent_box.set_visible(bool(items))

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, use_markup=False, timeout=5))

    # --- Bedienung -------------------------------------------------------
    def on_switch(self, *_):
        if not self.quiet:
            self.client.send("receive", on=self.switch.get_active(), hold=True)

    def on_main(self):
        phase = (self.state or {}).get("send") and self.state["send"]["phase"]
        if phase in service.BUSY:
            self.client.send("cancel")
        elif phase == "failed":
            self.client.send("search")
        else:
            self.pick_files()

    def on_fix(self):
        if self.state["risk"]:
            Gtk.UriLauncher.new("https://github.com/t4t5/owly/issues/123").launch(self, None, None)
        else:
            self.copy(core.INSTALL)

    def on_key(self, _, key, *__):
        if key == Gdk.KEY_Escape and self.asked is not None:
            self.answer(False)
            return True
        return False

    def answer(self, ok):
        if self.asked is not None:
            self.client.send("answer", id=self.asked, ok=ok)

    def copy(self, text):
        self.get_clipboard().set(text)
        self.toast("Kopiert")

    def reveal(self, path):
        Gtk.FileLauncher.new(Gio.File.new_for_path(path)).open_containing_folder(self, None, None)

    def open(self, path):
        Gtk.FileLauncher.new(Gio.File.new_for_path(path)).launch(self, None, None)

    def pick_folder(self):
        def done(dialog, res):
            try:
                path = dialog.select_folder_finish(res).get_path()
            except GLib.Error:
                return
            if path:
                self.client.send("folder", path=path)
        Gtk.FileDialog(title="Zielordner").select_folder(self, None, done)

    def pick_files(self):
        def done(dialog, res):
            try:
                self.send([f.get_path() for f in dialog.open_multiple_finish(res)])
            except GLib.Error:
                pass
        Gtk.FileDialog(title="Dateien senden").open_multiple(self, None, done)

    def send(self, paths):
        files = [p for p in paths if p and os.path.isfile(p)]
        if len(files) < len(paths):
            self.toast("Ordner lassen sich nicht senden")
        if files:
            self.client.send("send", files=files)

    def on_close(self, *_):
        # Der Dienst beendet, was nur für dieses Fenster lief, und holt eine
        # laufende Übertragung vorher noch fertig.
        GLib.source_remove(self.timer)
        self.client.close()
        return False


class App(Adw.Application):
    def __init__(self, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE):
        super().__init__(application_id=APP_ID, flags=flags)
        self.window = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_path(str(Path(__file__).with_name("style.css")))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self.on_signal)

    def do_activate(self):
        if not self.window:
            self.window = Window(self)
            self.window.connect("close-request", lambda *_: setattr(self, "window", None))
        self.window.present()

    def do_command_line(self, line):
        args = line.get_arguments()[1:]
        self.activate()
        if "--send" in args:
            self.window.pick_files()
        elif args:
            self.window.send(args)
        return 0

    def on_signal(self):
        if self.window:
            self.window.close()
        return GLib.SOURCE_CONTINUE


def run(files=(), pick=False):
    return App().run(["airdrop", *(["--send"] if pick else [os.path.abspath(f) for f in files])])
