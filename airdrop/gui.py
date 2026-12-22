"""GTK4/libadwaita-Oberfläche."""
import os
import signal
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import core

APP_ID = "io.github.wetzii.AirDrop"
IDLE_SECONDS = 600
CSS = """
.orb { border-radius: 999px; padding: 34px; background: alpha(currentColor, .07);
       color: alpha(currentColor, .55); transition: all 300ms; }
.orb.on { background: #0a84ff; color: white; animation: pulse 2s ease-out infinite; }
@keyframes pulse { from { box-shadow: 0 0 0 0 alpha(#0a84ff, .45); }
                   to { box-shadow: 0 0 0 34px alpha(#0a84ff, 0); } }
.dropping { background: alpha(#0a84ff, .12); }
"""


def ui(fn):
    """fn aus einem Hintergrund-Thread heraus im GTK-Thread ausführen."""
    def call(*args):
        def once():
            fn(*args)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(once)
    return call


class RadioHub:
    """Ein Funk für Senden und Empfangen: an, solange ihn jemand braucht."""

    def __init__(self, changed):
        self.changed, self.state, self.radio = changed, "off", None
        self.users, self.waiting = {}, {}
        self.json = False

    def acquire(self, user, ok, fail):
        self.waiting[user] = (ok, fail)
        self._pump()

    def release(self, user):
        self.users.pop(user, None)
        self.waiting.pop(user, None)
        if not self.users and not self.waiting and self.state in ("starting", "on"):
            self._set("stopping")
            self.radio.stop()

    def _set(self, state):
        self.state = state
        self.changed()

    def _pump(self):
        if self.state == "off" and self.waiting:
            self.json = core.supports_json()
            self.radio = core.Radio(ui(self._event), self.json)
            self._set("starting")
        elif self.state == "on":
            ready, self.waiting = self.waiting, {}
            self.users.update({u: fail for u, (_, fail) in ready.items()})
            for ok, _ in ready.values():
                ok()

    def _event(self, ev):
        if ev["event"] == "radio-ready":
            if self.state == "starting":
                self._set("on")
                self._pump()
            return
        planned = self.state == "stopping"
        failed = [] if planned else [*self.users.values(), *(f for _, f in self.waiting.values())]
        self.users = {}
        if not planned:
            self.waiting = {}
        self._set("off")
        for fail in failed:
            fail(ev["reason"] or "Der AirDrop-Funk ist ausgefallen.")
        self._pump()


class SendDialog(Adw.Dialog):
    def __init__(self, win, files):
        super().__init__(title="Senden", content_width=380, content_height=420)
        self.win, self.files, self.proc, self.closed = win, files, None, False
        self.found = set()
        self.status = Adw.StatusPage(icon_name="network-wireless-symbolic", title="Suche Geräte",
                                     description="iPhone entsperren und AirDrop auf\n„Jeder für 10 Minuten“ stellen")
        self.status.add_css_class("compact")
        self.bar = Gtk.ProgressBar(visible=False, margin_start=24, margin_end=24)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, visible=False,
                                margin_start=18, margin_end=18)
        self.list.add_css_class("boxed-list")
        self.again = Gtk.Button(label="Erneut suchen", halign=Gtk.Align.CENTER, visible=False)
        self.again.add_css_class("pill")
        self.again.connect("clicked", lambda *_: self.browse())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_bottom=24)
        for w in (self.status, self.bar, self.list, self.again):
            box.append(w)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=box, vexpand=True))
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)
        self.connect("closed", self.on_closed)
        win.hub.acquire("send", self.browse, self.fail)

    def show(self, title, text="", icon="network-wireless-symbolic"):
        self.status.set_title(title)
        self.status.set_description(GLib.markup_escape_text(text))
        self.status.set_icon_name(icon)

    def browse(self):
        self.found.clear()
        self.list.remove_all()
        self.list.set_visible(False)
        self.again.set_visible(False)
        self.show("Suche Geräte", "iPhone entsperren und AirDrop auf\n„Jeder für 10 Minuten“ stellen")
        self.run(lambda emit: core.Browser(emit, self.win.hub.json))

    def run(self, make):
        """Startet einen Prozess; Ereignisse abgelöster Prozesse verfallen."""
        if self.proc:
            self.proc.stop()
        token = self.token = object()
        self.proc = make(ui(lambda ev: self.event(ev) if token is self.token and not self.closed else None))

    def event(self, ev):
        kind = ev["event"]
        if kind == "device" and ev["id"] not in self.found:
            self.found.add(ev["id"])
            row = Adw.ActionRow(use_markup=False, title=ev["name"], activatable=True)
            row.add_prefix(Gtk.Image(icon_name="phone-symbolic"))
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda _, i=ev["id"], n=ev["name"]: self.send(i, n))
            self.list.append(row)
            self.list.set_visible(True)
            self.show("Gerät auswählen", f"{len(self.files)} Datei(en) bereit")
        elif kind == "browse-done":
            self.again.set_visible(True)
            if not self.found:
                self.show("Kein Gerät gefunden", "Ist das iPhone entsperrt und AirDrop auf „Jeder“?")
        elif kind == "accepted":
            self.show("Wird gesendet", self.target)
        elif kind == "progress":
            self.bar.set_fraction(ev["value"])
        elif kind == "sent":
            if ev["ok"]:
                self.bar.set_visible(False)
                self.show("Gesendet", self.target, "object-select-symbolic")
                self.win.hub.release("send")
            else:
                self.fail(ev["reason"])

    def send(self, device, name):
        self.target = name
        self.list.set_visible(False)
        self.again.set_visible(False)
        self.bar.set_fraction(0)
        self.bar.set_visible(True)
        self.show("Warte auf Bestätigung", name)
        self.run(lambda emit: core.Sender(self.files, device, emit))

    def fail(self, reason):
        if self.closed:
            return
        self.bar.set_visible(False)
        self.list.set_visible(False)
        self.again.set_visible(self.win.hub.state == "on")
        self.show("Hat nicht geklappt", reason, "dialog-warning-symbolic")

    def on_closed(self, *_):
        self.closed = True
        if self.proc:
            self.proc.stop()
        self.win.hub.release("send")


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="AirDrop", default_width=420, default_height=680)
        self.hub = RadioHub(self.refresh)
        self.receiver, self.requests, self.quitting = None, {}, False
        self.folder, self.last = core.downloads(), 0.0

        self.icon = Gtk.Image(icon_name="network-wireless-symbolic", pixel_size=72)
        self.orb = Gtk.Box(halign=Gtk.Align.CENTER, margin_top=36, margin_bottom=20)
        self.orb.add_css_class("orb")
        self.orb.append(self.icon)
        self.title = Gtk.Label()
        self.title.add_css_class("title-1")
        self.sub = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.sub.add_css_class("dim-label")

        self.switch = Adw.SwitchRow(title="Empfangen", subtitle="Trennt das WLAN, solange es an ist")
        self.switch.connect("notify::active", self.on_switch)
        self.dir_row = Adw.ActionRow(use_markup=False, title="Zielordner", subtitle=self.folder, activatable=True)
        self.dir_row.add_suffix(Gtk.Image(icon_name="folder-open-symbolic"))
        self.dir_row.connect("activated", self.pick_folder)
        settings = Adw.PreferencesGroup()
        settings.add(self.switch)
        settings.add(self.dir_row)

        self.send_btn = Gtk.Button(label="Dateien senden …", halign=Gtk.Align.CENTER,
                                   tooltip_text="Oder Dateien ins Fenster ziehen")
        for c in ("pill", "suggested-action"):
            self.send_btn.add_css_class(c)
        self.send_btn.connect("clicked", self.pick_files)

        self.recent = Adw.PreferencesGroup(title="Zuletzt empfangen", visible=False)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_start=18,
                      margin_end=18, margin_bottom=24)
        for w in (self.orb, self.title, self.sub, settings, self.send_btn, self.recent):
            box.append(w)
        settings.set_margin_top(20)
        self.send_btn.set_margin_top(12)
        self.recent.set_margin_top(16)

        self.risk = core.risk()
        self.banner = Adw.Banner(title=self.risk or f"owly fehlt: {core.INSTALL}", use_markup=False,
                                 button_label="Details" if self.risk else "Kopieren")
        self.banner.connect("button-clicked", self.on_banner)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=Adw.Clamp(child=box, maximum_size=480)))
        view.add_top_bar(Adw.HeaderBar(show_title=False))
        view.add_top_bar(self.banner)
        self.toasts = Adw.ToastOverlay(child=view)
        self.set_content(self.toasts)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("enter", lambda *_: (view.add_css_class("dropping"), Gdk.DragAction.COPY)[1])
        drop.connect("leave", lambda *_: view.remove_css_class("dropping"))
        drop.connect("drop", self.on_drop)
        self.add_controller(drop)
        self.connect("close-request", self.on_close)
        self.connect("notify::is-active", lambda *_: self.refresh())
        GLib.timeout_add_seconds(1, self.tick)
        self.refresh()

    # --- Anzeige ---------------------------------------------------------
    def on_banner(self, *_):
        if self.risk:
            Gtk.UriLauncher.new("https://github.com/t4t5/owly/issues/123").launch(self, None, None)
        else:
            self.copy(core.INSTALL)

    def refresh(self):
        ok = core.installed() and not self.risk
        self.banner.set_revealed(not ok)
        self.switch.set_sensitive(ok)
        self.send_btn.set_sensitive(ok)
        ready = self.receiver is not None and self.hub.state == "on"
        (self.orb.add_css_class if ready else self.orb.remove_css_class)("on")
        if ready:
            left = max(0, IDLE_SECONDS - (time.monotonic() - self.last))
            text = "Bereit", ("iPhone: AirDrop auf „Jeder für 10 Minuten“ stellen\n"
                              f"Endet ohne Aktivität in {int(left // 60)}:{int(left % 60):02d}")
        else:
            text = {"starting": ("Startet …", "Das WLAN wird getrennt"),
                    "stopping": ("Wird beendet …", "Das WLAN verbindet sich wieder"),
                    "on": ("Sendet", "Das WLAN ist solange getrennt"),
                    }.get(self.hub.state, ("AirDrop", "Fotos und Dateien direkt vom iPhone"))
        self.title.set_label(text[0])
        self.sub.set_label(text[1])

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, use_markup=False, timeout=5))

    def copy(self, text):
        self.get_clipboard().set(text)
        self.toast("Kopiert")

    def tick(self):
        if self.receiver:
            if not self.requests and time.monotonic() - self.last > IDLE_SECONDS:
                self.switch.set_active(False)
                core.notify("AirDrop beendet", "Längere Zeit nichts empfangen")
            self.refresh()
        return GLib.SOURCE_CONTINUE

    # --- Empfangen -------------------------------------------------------
    def on_switch(self, *_):
        if self.switch.get_active():
            self.hub.acquire("receive", self.start_receiver, self.receive_failed)
        else:
            self.stop_receiver()
            self.hub.release("receive")
        self.refresh()

    def start_receiver(self):
        self.last = time.monotonic()
        os.makedirs(self.folder, exist_ok=True)
        cell = []
        self.receiver = core.Receiver(
            self.folder, ui(lambda ev: self.on_event(ev) if cell[0] is self.receiver else None), self.hub.json)
        cell.append(self.receiver)
        self.refresh()

    def stop_receiver(self):
        rec, self.receiver = self.receiver, None
        for tid in list(self.requests):
            self.close_request(tid)
        if rec:
            rec.stop()

    def receive_failed(self, reason):
        self.stop_receiver()
        self.switch.set_active(False)
        dlg = Adw.AlertDialog(heading="AirDrop konnte nicht laufen",
                              body=f"{reason}\n\nMehr dazu im Terminal: airdrop doctor")
        dlg.add_response("ok", "OK")
        dlg.present(self)

    def on_event(self, ev):
        self.last, kind, tid = time.monotonic(), ev["event"], ev.get("id")
        if kind == "request":
            self.ask(ev)
        elif kind == "receiver-down":
            self.receive_failed(ev["reason"] or "Der Empfänger wurde beendet.")
        elif kind in ("received", "urls", "failed", "withdrawn"):
            self.close_request(tid)
            if kind == "received":
                for path in map(str, ev.get("paths", [])):
                    self.add_file(path)
                core.notify("Empfangen", "\n".join(os.path.basename(str(p)) for p in ev.get("paths", [])))
            elif kind == "urls":
                for url in map(str, ev.get("urls", [])):
                    self.add_url(url)
            elif kind == "failed":
                self.toast(f"Übertragung fehlgeschlagen: {ev.get('reason', '')}")

    def ask(self, ev):
        tid, rec = ev["id"], self.receiver
        items = [str(i) for i in ev.get("items", [])]
        names = "\n".join(items[:6]) + (f"\n… und {len(items) - 6} weitere" if len(items) > 6 else "")
        end = time.monotonic() + min(core.ANSWER_SECONDS, ev.get("timeout", 15) - 1)
        dlg = Adw.AlertDialog(heading=f"{ev.get('sender', '?')} möchte senden", body=names)
        dlg.add_response("no", "Ablehnen")
        dlg.add_response("yes", "Annehmen")
        dlg.set_response_appearance("yes", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_close_response("no")

        def answered(_, response):
            timer = self.requests.pop(tid, (None, None))[1]
            if timer is None:
                return  # abgelaufen oder zurückgezogen
            GLib.source_remove(timer)
            if not rec.answer(tid, response == "yes"):
                self.toast("Zu spät, die Anfrage ist abgelaufen")
            elif response == "yes":
                self.toast("Wird empfangen …")

        def count():
            left = int(end - time.monotonic())
            if left < 0:
                # Nicht antworten: owly lehnt gleich selbst ab.
                self.requests[tid] = (dlg, None)
                self.close_request(tid)
                self.toast("Anfrage abgelaufen")
                return GLib.SOURCE_REMOVE
            dlg.set_response_label("no", f"Ablehnen ({left})")
            return GLib.SOURCE_CONTINUE
        dlg.connect("response", answered)
        self.requests[tid] = (dlg, GLib.timeout_add(500, count))
        dlg.present(self)
        if not self.is_active():
            core.notify(f"{ev.get('sender', '?')} möchte senden", names)
            self.present()

    def close_request(self, tid):
        dlg, timer = self.requests.pop(tid, (None, None))
        if timer:
            GLib.source_remove(timer)
        if dlg:
            dlg.force_close()

    def add_row(self, title, subtitle, icon, *buttons):
        row = Adw.ActionRow(use_markup=False, title=title, subtitle=subtitle, title_lines=1)
        row.add_prefix(Gtk.Image(icon_name=icon))
        for name, tip, fn in buttons:
            b = Gtk.Button(icon_name=name, tooltip_text=tip, valign=Gtk.Align.CENTER)
            b.add_css_class("flat")
            b.connect("clicked", lambda _, fn=fn: fn())
            row.add_suffix(b)
        self.recent.add(row)
        self.recent.set_visible(True)

    def add_file(self, path):
        launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(path))
        self.add_row(os.path.basename(path), os.path.dirname(path), "document-save-symbolic",
                     ("folder-open-symbolic", "Im Ordner zeigen",
                      lambda: launcher.open_containing_folder(self, None, None)),
                     ("document-open-symbolic", "Öffnen", lambda: launcher.launch(self, None, None)))

    def add_url(self, url):
        buttons = [("edit-copy-symbolic", "Kopieren", lambda: self.copy(url))]
        if url.startswith(("https://", "http://")):  # nie automatisch öffnen
            buttons.append(("web-browser-symbolic", "Öffnen",
                            lambda: Gtk.UriLauncher.new(url).launch(self, None, None)))
        self.add_row(url, "Link", "insert-link-symbolic", *buttons)

    # --- Ordner und Senden -----------------------------------------------
    def pick_folder(self, *_):
        def done(dialog, res):
            try:
                path = dialog.select_folder_finish(res).get_path()
            except GLib.Error:
                return
            if path:
                self.folder = path
                self.dir_row.set_subtitle(path)
                if self.receiver:
                    self.stop_receiver()
                    self.start_receiver()
        Gtk.FileDialog(title="Zielordner").select_folder(self, None, done)

    def pick_files(self, *_):
        def done(dialog, res):
            try:
                self.send([f.get_path() for f in dialog.open_multiple_finish(res)])
            except GLib.Error:
                pass
        Gtk.FileDialog(title="Dateien senden").open_multiple(self, None, done)

    def on_drop(self, _, value, *__):
        self.send([f.get_path() for f in value.get_files()])
        return True

    def send(self, paths):
        files = [p for p in paths if p and os.path.isfile(p)]
        if len(files) < len(paths):
            self.toast("Ordner lassen sich nicht senden")
        if files and core.installed() and not self.risk:
            SendDialog(self, files).present(self)

    # --- Ende ------------------------------------------------------------
    def on_close(self, *_):
        if self.hub.state == "off":
            return False
        if not self.quitting:
            # Erst das WLAN zurückgeben, dann beenden.
            self.quitting = True
            self.set_visible(False)
            self.stop_receiver()
            self.hub.changed = lambda: self.hub.state == "off" and self.get_application().quit()
            for user in ("send", "receive"):
                self.hub.release(user)
        return True


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)
        self.window = None

    def do_activate(self):
        if not self.window:
            css = Gtk.CssProvider()
            css.load_from_string(CSS)
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            self.window = Window(self)
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self.on_signal)
        self.window.present()

    def on_signal(self):
        self.window.close()
        return GLib.SOURCE_CONTINUE


def run():
    return App().run([])
