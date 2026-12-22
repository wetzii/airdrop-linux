"""Liquid Glass für GTK: Flächen, die brechen, was hinter ihnen liegt.

Ab GTK 4.22 kann ein Widget das bisher Gezeichnete kopieren und versetzt
wieder einfügen. Am Rand geschieht das ringweise immer stärker, wie bei einer
gewölbten Glaskante; innen ist die Kopie weichgezeichnet. Mit älterem GTK
bleibt eine helle, halbdurchsichtige Fläche.
"""
import math

import cairo

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Graphene, Gsk, Gtk, Pango

REFRACTS = hasattr(Gtk.Snapshot, "push_copy") and hasattr(Gtk.Snapshot, "append_paste")
EDGE, RINGS, BEND = 11, 7, 10  # Breite der Kante, Stufen, stärkster Versatz in px
BLUE = (.04, .52, 1)


def rgba(r, g, b, a=1.0):
    c = Gdk.RGBA()
    c.red, c.green, c.blue, c.alpha = r, g, b, a
    return c


def rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


def point(x, y):
    return Graphene.Point().init(x, y)


def rounded(x, y, w, h, radius):
    r = Gsk.RoundedRect()
    r.init_from_rect(rect(x, y, w, h), max(0, min(radius, w / 2, h / 2)))
    return r


def stops(*pairs):
    out = []
    for offset, color in pairs:
        s = Gsk.ColorStop()
        s.offset, s.color = offset, color
        out.append(s)
    return out


def dark():
    return Adw.StyleManager.get_default().get_dark()


def arc(cx, cy, r, start, end):
    """Kreisbogen als Pfad, Winkel in Grad, 0 ist oben, im Uhrzeigersinn."""
    b = Gsk.PathBuilder.new()

    def at(deg):
        a = math.radians(deg - 90)
        return cx + r * math.cos(a), cy + r * math.sin(a)
    b.move_to(*at(start))
    middle = (start + end) / 2  # zwei Hälften, damit auch 360° gehen
    b.svg_arc_to(r, r, 0, False, True, *at(middle))
    b.svg_arc_to(r, r, 0, False, True, *at(end))
    return b.to_path()


def stroke(snap, path, width, color):
    s = Gsk.Stroke.new(width)
    s.set_line_cap(Gsk.LineCap.ROUND)
    s.set_line_join(Gsk.LineJoin.ROUND)
    snap.append_stroke(path, s, color)


def circle(snap, cx, cy, r, width, color):
    """Voller Kreis. Pfade rechnet GTK auf der CPU, Rahmen auf der GPU."""
    r += width / 2
    snap.append_border(rounded(cx - r, cy - r, 2 * r, 2 * r, r), [width] * 4, [color] * 4)


def symbol(size):
    """Das Funk-Zeichen als weiße Textur: drei Bögen über einem Keil."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    c, u = cairo.Context(surface), size / 25
    c.scale(u, u)
    c.translate(12.5, 12.5)
    c.set_source_rgb(1, 1, 1)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    c.set_line_width(1.75)
    for r in (3.6, 7.2, 10.8):
        c.new_sub_path()
        c.arc(0, 1, r, math.radians(-128 - 90), math.radians(128 - 90))
        c.stroke()
    c.move_to(0, 2.2)
    c.line_to(4.6, 10.4)
    c.line_to(-4.6, 10.4)
    c.close_path()
    c.fill_preserve()
    c.set_line_width(1.5)
    c.stroke()
    surface.flush()
    return Gdk.MemoryTexture.new(size, size, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                 GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride())


def paint(snap, w, h, radius, tint=None, veil=0.0):
    """Zeichnet eine Glasfläche von 0,0 bis w,h. veil: Deckkraft fürs Lesen über Inhalt."""
    night, shape = dark(), rounded(0, 0, w, h, radius)
    snap.append_outset_shadow(shape, rgba(0, 0, 0, .30 if night else .13), 0, 8, 0, 26)
    if REFRACTS:
        snap.push_copy()
        for i in range(RINGS):
            inset = EDGE * i / RINGS
            bend = BEND * (1 - i / RINGS) ** 2
            snap.push_rounded_clip(rounded(inset, inset, w - 2 * inset, h - 2 * inset, radius - inset))
            snap.push_blur(1.5 + i)
            snap.save()
            # Verkleinert um die Mitte: am Rand erscheint, was außerhalb liegt.
            snap.translate(point(w / 2, h / 2))
            snap.scale(1 - 2 * bend / max(w, 60), 1 - 2 * bend / max(h, 60))
            snap.translate(point(-w / 2, -h / 2))
            snap.append_paste(rect(-40, -40, w + 80, h + 80), 0)
            snap.restore()
            snap.pop()
            snap.pop()
        snap.push_rounded_clip(rounded(EDGE, EDGE, w - 2 * EDGE, h - 2 * EDGE, radius - EDGE))
        snap.push_blur(30 if veil else 16)
        snap.append_paste(rect(-40, -40, w + 80, h + 80), 0)
        snap.pop()
        snap.pop()
        snap.pop()
    snap.push_rounded_clip(shape)
    if tint:
        top, bottom = rgba(*(min(1, c + .16) for c in tint), .94), rgba(*tint, .90)
    elif night:
        top, bottom = rgba(1, 1, 1, .125), rgba(1, 1, 1, .055)
    else:
        top, bottom = rgba(1, 1, 1, .62), rgba(1, 1, 1, .40)
    if veil:
        snap.append_color(rgba(.10, .105, .14, veil) if night else rgba(.97, .975, .99, veil), rect(0, 0, w, h))
    snap.append_linear_gradient(rect(0, 0, w, h), point(0, 0), point(0, h), stops((0, top), (1, bottom)))
    # Licht von oben sammelt sich in der Kante und tritt unten wieder aus.
    snap.append_inset_shadow(shape, rgba(1, 1, 1, .20 if night else .55), 0, 1.5, 0, 9)
    snap.append_inset_shadow(shape, rgba(1, 1, 1, .07 if night else .30), 0, -2, 0, 10)
    snap.pop()
    snap.push_mask(Gsk.MaskMode.ALPHA)
    snap.append_border(shape, [1.2] * 4, [rgba(1, 1, 1)] * 4)
    snap.pop()
    k = .95 if night else 1.0
    snap.append_conic_gradient(rect(0, 0, w, h), point(w / 2, h / 2), -36, stops(
        (0, rgba(1, 1, 1, .72 * k)), (.16, rgba(1, 1, 1, .20 * k)), (.34, rgba(1, 1, 1, .07 * k)),
        (.5, rgba(1, 1, 1, .50 * k)), (.66, rgba(1, 1, 1, .16 * k)), (.84, rgba(1, 1, 1, .07 * k)),
        (1, rgba(1, 1, 1, .72 * k))))
    snap.pop()


class Glass(Adw.Bin):
    """Ein Rahmen aus Glas um ein beliebiges Widget."""
    __gtype_name__ = "AirDropGlass"

    def __init__(self, child=None, radius=24, tint=None, veil=0.0, **kw):
        super().__init__(child=child, **kw)
        self.radius, self.tint, self.veil = radius, tint, veil

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        if w > 2 and h > 2:
            paint(snap, w, h, self.radius, self.tint if self.is_sensitive() else None, self.veil)
        Adw.Bin.do_snapshot(self, snap)


class Backdrop(Gtk.Widget):
    """Fensterhintergrund: getönter Schleier mit weichem Licht."""
    __gtype_name__ = "AirDropBackdrop"

    def __init__(self, see_through):
        super().__init__(hexpand=True, vexpand=True)
        self.see_through, self.glow = see_through, 0.0

    def do_snapshot(self, snap):
        w, h, night = self.get_width(), self.get_height(), dark()
        area = rect(0, 0, w, h)
        alpha = (.50 if night else .58) if self.see_through else 1
        snap.append_color(rgba(.075, .078, .11, alpha) if night else rgba(.93, .945, .97, alpha), area)
        for x, y, r, color, a in ((.5, .30, .85, BLUE, .16 + .20 * self.glow), (.05, .92, .75, (.36, .30, .95), .20),
                                  (1, .70, .65, (.10, .75, .85), .15)):
            radius = r * max(w * .8, 380)
            snap.append_radial_gradient(area, point(x * w, y * h), radius, radius, 0, 1,
                                        stops((0, rgba(*color, a if night else a * .9)), (1, rgba(*color, 0))))


class Avatar(Gtk.Widget):
    """Runder Kopf mit Buchstabe (oder Zeichen), Name darunter, Ring außen."""
    __gtype_name__ = "AirDropAvatar"
    SIZE = 74

    def __init__(self, name, clicked=None):
        super().__init__(focusable=bool(clicked), accessible_role=Gtk.AccessibleRole.BUTTON)
        self.name, self.progress, self.done, self.spin, self.clicked = name, None, False, None, clicked
        self.update_property([Gtk.AccessibleProperty.LABEL], [name])
        self.letter = self.create_pango_layout(next((c for c in name if c.isalnum()), "?").upper())
        self.label = self.create_pango_layout(name)
        self.add_css_class("avatar")
        if clicked:
            self.set_cursor(Gdk.Cursor.new_from_name("pointer"))
            click = Gtk.GestureClick()
            click.connect("released", lambda *_: clicked())
            self.add_controller(click)
            keys = Gtk.EventControllerKey()
            keys.connect("key-pressed", lambda _, key, *__: key in (
                Gdk.KEY_Return, Gdk.KEY_space, Gdk.KEY_KP_Enter) and (clicked(), True)[1])
            self.add_controller(keys)

    def do_measure(self, orientation, _):
        n = 116 if orientation == Gtk.Orientation.HORIZONTAL else self.SIZE + 26
        return n, n, -1, -1

    def do_snapshot(self, snap):
        w, d, ink = self.get_width(), self.SIZE, self.get_color()
        x, cx, cy = (w - d) / 2, w / 2, d / 2
        disc = rounded(x, 0, d, d, d / 2)
        snap.append_outset_shadow(disc, rgba(0, 0, 0, .32), 0, 5, 0, 16)
        snap.push_rounded_clip(disc)
        a, b = ((.30, .84, .45), (.12, .62, .30)) if self.done else ((.68, .71, .80), (.43, .46, .56))
        snap.append_linear_gradient(rect(x, 0, d, d), point(0, 0), point(0, d), stops((0, rgba(*a)), (1, rgba(*b))))
        snap.append_inset_shadow(disc, rgba(1, 1, 1, .55), 0, 1.5, 0, 5)
        snap.pop()
        if self.done:
            b = Gsk.PathBuilder.new()
            b.move_to(cx - 13, cy + 1)
            b.line_to(cx - 4, cy + 10)
            b.line_to(cx + 14, cy - 10)
            stroke(snap, b.to_path(), 5, rgba(1, 1, 1))
        else:
            self.text(snap, self.letter, Pango.FontDescription.from_string("Inter Semi-Bold 25"), cx, cy, rgba(1, 1, 1))
        if self.spin is not None or self.progress is not None:
            circle(snap, cx, cy, d / 2 + 5, 4, rgba(ink.red, ink.green, ink.blue, .14))
            if self.progress is None:
                stroke(snap, arc(cx, cy, d / 2 + 5, self.spin, self.spin + 80), 4, rgba(*BLUE))
            elif self.progress > 0:
                stroke(snap, arc(cx, cy, d / 2 + 5, 0, max(2, 360 * min(1, self.progress))), 4, rgba(*BLUE))
        if self.has_visible_focus():
            circle(snap, cx, cy, d / 2 + 4, 3, rgba(*BLUE, .8))
        self.label.set_width(w * Pango.SCALE)
        self.label.set_ellipsize(Pango.EllipsizeMode.END)
        self.label.set_alignment(Pango.Alignment.CENTER)
        snap.save()
        snap.translate(point(0, d + 9))
        snap.append_layout(self.label, ink)
        snap.restore()

    @staticmethod
    def text(snap, layout, font, cx, cy, color):
        layout.set_font_description(font)
        _, logical = layout.get_pixel_extents()
        snap.save()
        snap.translate(point(cx - logical.width / 2 - logical.x, cy - logical.height / 2 - logical.y))
        snap.append_layout(layout, color)
        snap.restore()


class Radar(Gtk.Widget):
    """Wellen um die Kugel in der Mitte, Geräte auf dem Kreis darum."""
    __gtype_name__ = "AirDropRadar"
    ORB = 104

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True, overflow=Gtk.Overflow.VISIBLE)
        self.level, self.want, self.phase, self.last, self.tick = 0.0, 0.0, 0.0, None, 0
        self.avatars, self.moved, self.symbol = {}, None, None
        self.connect("unmap", lambda *_: self.stop())
        self.connect("map", lambda *_: self.start())

    def do_measure(self, orientation, _):
        return (340, 380, -1, -1) if orientation == Gtk.Orientation.HORIZONTAL else (264, 300, -1, -1)

    def do_size_allocate(self, w, h, _):
        n, cx, cy = len(self.avatars), w / 2, h / 2
        first = 90 if n == 2 else 0
        for i, a in enumerate(self.avatars.values()):
            aw, ah = 116, Avatar.SIZE + 26
            angle = math.radians(first + 360 * i / n - 90)
            rx, ry = min(cx - aw / 2, 150), min(cy - Avatar.SIZE / 2 - 22, 170)
            x, y = cx + rx * math.cos(angle) - aw / 2, cy + ry * math.sin(angle) - Avatar.SIZE / 2
            box = Gdk.Rectangle()
            box.x, box.y, box.width, box.height = int(x), int(max(22, min(y, h - ah))), aw, ah
            a.size_allocate(box, -1)

    def show(self, people, active):
        """people: {id: (name, clicked)}, in Reihenfolge."""
        for key in [k for k in self.avatars if k not in people]:
            self.avatars.pop(key).unparent()
        for key, (name, clicked) in people.items():
            if key not in self.avatars:
                self.avatars[key] = Avatar(name, clicked)
                self.avatars[key].set_parent(self)
        self.want = 1.0 if active else 0.0
        self.queue_allocate()
        self.start()

    def start(self):
        if self.tick or not self.get_mapped():
            return
        if not self.get_settings().props.gtk_enable_animations:
            self.level = self.want
            if self.moved:
                self.moved(self.level)
            return self.queue_draw()
        if self.level != self.want or self.want or any(a.spin is not None for a in self.avatars.values()):
            self.last, self.tick = None, self.add_tick_callback(self.step)

    def stop(self):
        if self.tick:
            self.remove_tick_callback(self.tick)
            self.tick = 0

    def step(self, _, clock):
        now = clock.get_frame_time() / 1e6
        # 30 Bilder je Sekunde genügen und halbieren die Last.
        if self.last is not None and now - self.last < .03:
            return True
        dt, self.last = min(.1, now - (self.last or now)), now
        self.phase = (self.phase + dt / 4.2) % 1
        if self.level != self.want:
            move = dt / .45
            self.level = min(self.want, self.level + move) if self.want else max(0, self.level - move)
            if self.moved:
                self.moved(self.level)
        for a in self.avatars.values():
            if a.spin is not None:
                a.spin = (a.spin + dt * 300) % 360
                a.queue_draw()
        self.queue_draw()
        if self.level == self.want == 0 and all(a.spin is None for a in self.avatars.values()):
            self.tick = 0
            return False
        return True

    def do_snapshot(self, snap):
        w, h, ink = self.get_width(), self.get_height(), self.get_color()
        cx, cy, orb = w / 2, h / 2, self.ORB / 2
        reach = max(w, 380) * .62
        calm = 1 - self.level
        for i in range(4):
            r = orb + (reach - orb) * (i + 1) / 4.2
            circle(snap, cx, cy, r, 1.1, rgba(ink.red, ink.green, ink.blue, (.13 - .025 * i) * (.45 + .55 * calm)))
        if self.level > 0:
            for i in range(4):
                p = (self.phase + i / 4) % 1
                fade = (1 - p) ** 1.6 * min(1, p * 8) * self.level
                circle(snap, cx, cy, orb + (reach - orb) * p, 1.2 + 1.6 * (1 - p), rgba(.35, .72, 1, .75 * fade))
        snap.save()
        snap.translate(point(cx - orb, cy - orb))
        d = self.ORB
        if self.level > 0:
            snap.append_outset_shadow(rounded(0, 0, d, d, orb), rgba(*BLUE, .55 * self.level), 0, 6, 2, 38)
        paint(snap, d, d, orb)
        if self.level > 0:  # Glas füllt sich mit Blau
            snap.push_opacity(self.level)
            snap.push_rounded_clip(rounded(1.2, 1.2, d - 2.4, d - 2.4, orb))
            snap.append_linear_gradient(rect(0, 0, d, d), point(0, 0), point(0, d),
                                        stops((0, rgba(.38, .76, 1, .96)), (.55, rgba(*BLUE, .94)), (1, rgba(0, .38, .92, .94))))
            snap.append_radial_gradient(rect(0, 0, d, d), point(d / 2, -d * .08), d * .62, d * .46, 0, 1,
                                        stops((0, rgba(1, 1, 1, .62)), (1, rgba(1, 1, 1, 0))))
            snap.append_inset_shadow(rounded(0, 0, d, d, orb), rgba(1, 1, 1, .55), 0, -3, 0, 12)
            snap.pop()
            snap.pop()
        k = self.level
        size = 52
        self.symbol = self.symbol or symbol(size * max(1, math.ceil(self.get_scale_factor())) * 2)
        at = rect(orb - size / 2, orb - size / 2, size, size)
        snap.push_mask(Gsk.MaskMode.ALPHA)
        snap.append_texture(self.symbol, at)
        snap.pop()
        snap.append_color(rgba(ink.red + (1 - ink.red) * k, ink.green + (1 - ink.green) * k,
                               ink.blue + (1 - ink.blue) * k, .62 + .38 * k), at)
        snap.pop()
        snap.restore()
        for a in self.avatars.values():
            self.snapshot_child(a, snap)
