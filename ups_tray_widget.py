#!/usr/bin/env python3
"""
-----
by bakkrz@github
2026 - version 1.1
------
ups_tray_widget.py - ikona UPS Qoltec w zasobniku systemowym (XFCE: Obszar powiadomień).

Wymaga pliku qoltec_ups.py w tym samym katalogu.

Instalacja zależności (Debian/Ubuntu/Xubuntu):
    sudo apt install python3-gi gir1.2-gtk-3.0 python3-gi-cairo python3-serial libnotify-bin

Uruchomienie:
    python3 ups_tray_widget.py                      # port /dev/ttyUSB0, odczyt co 5 s
    python3 ups_tray_widget.py --port /dev/ttyUSB1 --interval 10

Widget na pulpicie:
    python3 ups_tray_widget.py --widget             # ikona w zasobniku + widget
    python3 ups_tray_widget.py --widget --no-tray   # sam widget
    (przeciąganie: lewy przycisk myszy, menu: prawy; pozycja jest zapamiętywana)

Ikona:  poziom wypełnienia baterii = szacowany poziom naładowania (z napięcia),
        kropka w rogu = stan:  zielona - sieć OK,  pomarańczowa - praca z baterii,
        czerwona - niski stan baterii / awaria,  szara - brak komunikacji.
Klik lewym - okno szczegółów, prawym - menu (odśwież, test baterii, buzzer).
Tooltip (najechanie myszą) pokazuje bieżące wartości.
"""

import argparse
import json
import os
import shutil
import signal
import subprocess
import threading
import time
from datetime import datetime

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import qoltec_ups as ups  # noqa: E402

ICON_SIZE = 48

STATE_TEXT = {
    "ok": "zasilanie sieciowe",
    "battery": "PRACA Z BATERII",
    "low": "NISKI STAN BATERII",
    "fault": "AWARIA UPS",
    "offline": "brak komunikacji",
}
DOT_COLOR = {
    "ok": (0.18, 0.80, 0.44),
    "battery": (0.95, 0.61, 0.07),
    "low": (0.91, 0.30, 0.24),
    "fault": (0.91, 0.30, 0.24),
    "offline": (0.55, 0.55, 0.55),
}


# ---------------------------------------------------------------- logika (bez GUI)

def classify(state):
    live = state.get("live")
    if not state.get("online") or not live:
        return "offline"
    st = live["status"]
    if st.get("ups_failed"):
        return "fault"
    if st.get("battery_low"):
        return "low"
    if st.get("utility_fail"):
        return "battery"
    return "ok"


def estimate_pct(live, ratings):
    """Szacunek naładowania z napięcia baterii (UPS sam tego nie podaje)."""
    try:
        cells = ratings["rated_battery_voltage_V"] / 2
        lo, hi = 1.66 * cells, 2.25 * cells
        pct = (live["battery_voltage_V"] - lo) / (hi - lo) * 100
        return int(max(0, min(100, round(pct))))
    except Exception:
        return None


def draw_icon(pct, kind, size=ICON_SIZE):
    """Rysuje ikonę baterii z kropką stanu; zwraca cairo.ImageSurface."""
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    c = cairo.Context(surf)
    c.scale(size / 48.0, size / 48.0)

    def rounded(x, y, w, h, r):
        c.new_sub_path()
        c.arc(x + w - r, y + r, r, -1.5708, 0)
        c.arc(x + w - r, y + h - r, r, 0, 1.5708)
        c.arc(x + r, y + h - r, r, 1.5708, 3.1416)
        c.arc(x + r, y + r, r, 3.1416, 4.7124)
        c.close_path()

    outline = (0.55, 0.55, 0.55)

    # wypełnienie
    if pct is not None and kind != "offline":
        if pct > 50:
            col = (0.18, 0.80, 0.44)
        elif pct > 20:
            col = (0.95, 0.61, 0.07)
        else:
            col = (0.91, 0.30, 0.24)
        inner_w = 30 * pct / 100.0
        if inner_w > 0:
            c.set_source_rgb(*col)
            rounded(7, 17, inner_w, 18, 2)
            c.fill()

    # obrys baterii + wypustka
    c.set_source_rgb(*outline)
    c.set_line_width(3)
    rounded(5, 15, 34, 22, 4)
    c.stroke()
    rounded(40, 21, 5, 10, 2)
    c.fill()

    # znak dla stanów szczególnych
    sym = {"offline": "?", "fault": "!"}.get(kind)
    if sym:
        c.set_source_rgb(*outline)
        c.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        c.set_font_size(22)
        ext = c.text_extents(sym)
        c.move_to(22 - ext.width / 2 - ext.x_bearing, 26 + ext.height / 2)
        c.show_text(sym)

    # kropka stanu (z białą obwódką dla czytelności)
    c.arc(38, 38, 8, 0, 6.2832)
    c.set_source_rgb(1, 1, 1)
    c.fill_preserve()
    c.set_line_width(0)
    c.new_path()
    c.arc(38, 38, 6, 0, 6.2832)
    c.set_source_rgb(*DOT_COLOR[kind])
    c.fill()
    return surf


def fmt(v, unit="", nd=1):
    if v is None:
        return "-"
    return f"{v:.{nd}f}{unit}" if isinstance(v, float) else f"{v}{unit}"


def summary_text(state, kind, pct):
    lines = [f"UPS Qoltec - {STATE_TEXT[kind]}"]
    live = state.get("live")
    if live and kind != "offline":
        if pct is not None:
            lines.append(f"Naładowanie (szac.): {pct}%")
        lines.append(f"Wejście: {fmt(live['input_voltage_V'], ' V')}   "
                     f"Wyjście: {fmt(live['output_voltage_V'], ' V')}")
        lines.append(f"Obciążenie: {fmt(live['load_percent'], '%')}   "
                     f"Częstotliwość: {fmt(live['input_frequency_Hz'], ' Hz')}")
        lines.append(f"Bateria: {fmt(live['battery_voltage_V'], ' V')}")
    elif state.get("error"):
        lines.append(state["error"])
    if state.get("ts"):
        lines.append(f"Aktualizacja: {state['ts']:%H:%M:%S}")
    return "\n".join(lines)


def details_text(state, kind, pct):
    out = [f"Stan: {STATE_TEXT[kind]}", ""]
    live, rat = state.get("live"), state.get("ratings")
    if live:
        out += [
            "== Odczyt bieżący ==",
            f"Napięcie wejściowe:       {fmt(live['input_voltage_V'], ' V')}",
            f"Napięcie przy awarii:     {fmt(live['input_fault_voltage_V'], ' V')}",
            f"Napięcie wyjściowe:       {fmt(live['output_voltage_V'], ' V')}",
            f"Obciążenie:               {fmt(live['load_percent'], ' %')}",
            f"Częstotliwość:            {fmt(live['input_frequency_Hz'], ' Hz')}",
            f"Napięcie baterii:         {fmt(live['battery_voltage_V'], ' V')}",
            f"Naładowanie (szacunek):   {fmt(pct, ' %')}",
            f"Temperatura:              {fmt(live['temperature_C'], ' °C') if live['temperature_C'] is not None else 'brak czujnika'}",
            "",
            "== Status ==",
        ]
        for key, desc in ups.STATUS_BITS:
            out.append(f"[{'x' if live['status'].get(key) else ' '}] {desc}")
    if rat:
        out += [
            "",
            "== Parametry znamionowe ==",
            f"Napięcie:   {fmt(rat['rated_voltage_V'], ' V')}",
            f"Bateria:    {fmt(rat['rated_battery_voltage_V'], ' V')}",
            f"Częstotl.:  {fmt(rat['rated_frequency_Hz'], ' Hz')}",
        ]
    if state.get("error"):
        out += ["", f"Błąd: {state['error']}"]
    if state.get("ts"):
        out += ["", f"Aktualizacja: {state['ts']:%Y-%m-%d %H:%M:%S}"]
    return "\n".join(out)


def notify(title, text, icon="battery"):
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-i", icon, title, text])


# --------------------------------------------------------------------------- GUI

def _rr(c, x, y, w, h, r):
    """Ścieżka prostokąta z zaokrąglonymi rogami."""
    c.new_sub_path()
    c.arc(x + w - r, y + r, r, -1.5708, 0)
    c.arc(x + w - r, y + h - r, r, 0, 1.5708)
    c.arc(x + r, y + h - r, r, 1.5708, 3.1416)
    c.arc(x + r, y + r, r, 3.1416, 4.7124)
    c.close_path()


def pct_color(pct):
    if pct is None:
        return (0.55, 0.55, 0.55)
    if pct > 50:
        return (0.18, 0.80, 0.44)
    if pct > 20:
        return (0.95, 0.61, 0.07)
    return (0.91, 0.30, 0.24)


def load_color(load):
    if load is None:
        return (0.55, 0.55, 0.55)
    if load < 70:
        return (0.18, 0.80, 0.44)
    if load < 90:
        return (0.95, 0.61, 0.07)
    return (0.91, 0.30, 0.24)


class DesktopWidget:
    """Okno-widget na pulpicie: bez ramki, półprzezroczyste, pod innymi oknami."""

    W, H = 264, 190
    CONF = os.path.expanduser("~/.config/ups-widget.json")

    def __init__(self, app):
        self.app = app
        self.data = ({}, "offline", None)  # (state, kind, pct)
        self.save_id = None

        w = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        w.set_title("UPS Qoltec (widget)")
        w.set_decorated(False)
        w.set_resizable(False)
        w.set_default_size(self.W, self.H)
        w.set_skip_taskbar_hint(True)
        w.set_skip_pager_hint(True)
        w.set_keep_below(True)
        w.set_accept_focus(False)
        w.stick()  # na wszystkich pulpitach wirtualnych
        w.set_app_paintable(True)
        visual = w.get_screen().get_rgba_visual()
        if visual is not None:
            w.set_visual(visual)  # przezroczystość (wymaga włączonego kompozytora)
        w.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        w.connect("button-press-event", self.on_press)
        w.connect("configure-event", self.on_configure)
        w.connect("delete-event", lambda *_: (w.hide(), True)[1])

        area = Gtk.DrawingArea()
        area.set_size_request(self.W, self.H)
        area.connect("draw", self.on_draw)
        w.add(area)
        self.win, self.area = w, area

        x, y = self.load_pos()
        w.move(x, y)
        w.show_all()

    # ---------- pozycja okna
    def load_pos(self):
        try:
            with open(self.CONF, encoding="utf-8") as f:
                d = json.load(f)
            return int(d["x"]), int(d["y"])
        except Exception:  # noqa: BLE001
            pass
        display = Gdk.Display.get_default()
        mon = display.get_primary_monitor() or display.get_monitor(0)
        g = mon.get_geometry()
        return g.x + g.width - self.W - 30, g.y + 60

    def on_configure(self, *_):
        if self.save_id:
            GLib.source_remove(self.save_id)
        self.save_id = GLib.timeout_add(600, self.save_pos)  # zapis po przestaniu przeciągania
        return False

    def save_pos(self):
        self.save_id = None
        x, y = self.win.get_position()
        try:
            os.makedirs(os.path.dirname(self.CONF), exist_ok=True)
            with open(self.CONF, "w", encoding="utf-8") as f:
                json.dump({"x": x, "y": y}, f)
        except OSError:
            pass
        return False

    # ---------- zdarzenia
    def on_press(self, _widget, event):
        if event.button == 1:
            self.win.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
        elif event.button == 3:
            self.app.menu.popup_at_pointer(event)
        return True

    def toggle(self):
        if self.win.get_visible():
            self.win.hide()
        else:
            self.win.show_all()

    def update(self, state, kind, pct):
        self.data = (state, kind, pct)
        self.area.queue_draw()

    # ---------- rysowanie
    @staticmethod
    def _text(cr, s, x, y, size, rgba, bold=False, right=False):
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL,
                            cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(size)
        cr.set_source_rgba(*rgba)
        if right:
            x -= cr.text_extents(s).x_advance
        cr.move_to(x, y)
        cr.show_text(s)

    def _bar(self, cr, y, label, value, text, rgb):
        x, w = 16, self.W - 32
        self._text(cr, label, x, y + 10, 9.5, (0.70, 0.72, 0.76, 1))
        self._text(cr, text, x + w, y + 10, 10.5, (0.93, 0.94, 0.96, 1), True, True)
        _rr(cr, x, y + 16, w, 14, 7)
        cr.set_source_rgba(1, 1, 1, 0.10)
        cr.fill()
        if value:
            fw = max(14.0, w * min(value, 100) / 100.0)
            _rr(cr, x, y + 16, fw, 14, 7)
            cr.set_source_rgb(*rgb)
            cr.fill()

    def on_draw(self, _area, cr):
        state, kind, pct = self.data
        W, H = self.W, self.H
        gray = (0.70, 0.72, 0.76, 1)
        white = (0.93, 0.94, 0.96, 1)

        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        alpha = 0.80 if self.win.get_screen().is_composited() else 1.0
        _rr(cr, 0.5, 0.5, W - 1, H - 1, 14)
        cr.set_source_rgba(0.09, 0.10, 0.13, alpha)
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.12)
        cr.set_line_width(1)
        cr.stroke()

        dot = DOT_COLOR[kind]
        self._text(cr, "UPS Qoltec 53770", 16, 28, 14, white, True)
        cr.arc(W - 22, 22, 6, 0, 6.2832)
        cr.set_source_rgb(*dot)
        cr.fill()
        self._text(cr, STATE_TEXT[kind], 16, 48, 11, (*dot, 1))

        live = state.get("live") if kind != "offline" else None
        if live:
            self._bar(cr, 62, "Naładowanie (szac.)", pct,
                      f"{pct}%" if pct is not None else "-", pct_color(pct))
            load = live["load_percent"]
            self._bar(cr, 100, "Obciążenie", load,
                      f"{load}%" if load is not None else "-", load_color(load))
            self._text(cr, f"Wejście {fmt(live['input_voltage_V'], ' V')}   "
                           f"Wyjście {fmt(live['output_voltage_V'], ' V')}", 16, 152, 10.5, white)
            self._text(cr, f"{fmt(live['input_frequency_Hz'], ' Hz')}   "
                           f"Bateria {fmt(live['battery_voltage_V'], ' V')}", 16, 168, 10.5, white)
        else:
            err = state.get("error") or ""
            self._text(cr, err[:40], 16, 90, 10, gray)

        if state.get("ts"):
            self._text(cr, f"{state['ts']:%H:%M:%S}", W - 16, H - 8, 9, gray, False, True)
        return False


class TrayApp:
    def __init__(self, args):
        self.args = args
        self.lock = threading.Lock()   # dostęp do portu szeregowego
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.ser = None
        self.ratings = None
        self.state = {"online": False, "live": None, "ratings": None,
                      "ts": None, "error": "łączenie z UPS..."}
        self.prev_kind = None

        self.icon = Gtk.StatusIcon()
        self.icon.set_title("UPS Qoltec")
        self.icon.connect("activate", self.on_activate)
        self.icon.connect("popup-menu", self.on_popup)
        self.icon.set_visible(not args.no_tray)

        self.win = None
        self.label = None
        self.widget = DesktopWidget(self) if args.widget else None
        self.build_menu()
        self.update_ui()
        threading.Thread(target=self.worker, daemon=True).start()

    # ---------- menu / okno
    def build_menu(self):
        self.menu = Gtk.Menu()

        def add(label, cb):
            item = Gtk.MenuItem(label=label)
            item.connect("activate", lambda *_: cb())
            self.menu.append(item)

        add("Szczegóły", self.toggle_window)
        if self.widget is not None:
            add("Pokaż/ukryj widget", self.widget.toggle)
        add("Odśwież teraz", self.wake.set)
        self.menu.append(Gtk.SeparatorMenuItem())
        add("Test baterii (10 s)", lambda: self.command("T", "Uruchomiono test baterii (10 s)"))
        add("Anuluj test", lambda: self.command("CT", "Anulowano test baterii"))
        add("Przełącz buzzer", lambda: self.command("Q", "Przełączono buzzer"))
        self.menu.append(Gtk.SeparatorMenuItem())
        add("Zakończ", self.quit)
        self.menu.show_all()

    def on_popup(self, icon, button, time_):
        self.menu.popup(None, None, Gtk.StatusIcon.position_menu, icon, button, time_)

    def on_activate(self, _icon):
        self.toggle_window()

    def toggle_window(self):
        if self.win is None:
            self.win = Gtk.Window(title="UPS Qoltec 53770")
            self.win.set_default_size(420, 520)
            self.win.set_position(Gtk.WindowPosition.CENTER)
            self.win.connect("delete-event", lambda w, e: (w.hide(), True)[1])
            self.label = Gtk.Label()
            self.label.set_xalign(0)
            self.label.set_yalign(0)
            self.label.set_selectable(True)
            self.label.set_margin_start(14)
            self.label.set_margin_end(14)
            self.label.set_margin_top(12)
            self.label.set_margin_bottom(12)
            self.win.add(self.label)
        if self.win.get_visible():
            self.win.hide()
        else:
            self.update_ui()
            self.win.show_all()
            self.win.present()

    def quit(self):
        self.stop.set()
        self.wake.set()
        Gtk.main_quit()

    # ---------- aktualizacja interfejsu (wątek GTK)
    def apply_state(self, state):
        self.state = state
        kind = classify(state)
        self.notify_transition(kind)
        self.prev_kind = kind
        self.update_ui()
        return False  # dla GLib.idle_add

    def update_ui(self):
        kind = classify(self.state)
        pct = None
        if self.state.get("live") and self.state.get("ratings"):
            pct = estimate_pct(self.state["live"], self.state["ratings"])
        surf = draw_icon(pct, kind)
        pixbuf = Gdk.pixbuf_get_from_surface(surf, 0, 0, ICON_SIZE, ICON_SIZE)
        self.icon.set_from_pixbuf(pixbuf)
        self.icon.set_tooltip_text(summary_text(self.state, kind, pct))
        if self.win is not None and self.win.get_visible() and self.label is not None:
            text = GLib.markup_escape_text(details_text(self.state, kind, pct))
            self.label.set_markup(f"<tt>{text}</tt>")
        if self.widget is not None:
            self.widget.update(self.state, kind, pct)

    def notify_transition(self, kind):
        prev = self.prev_kind
        if kind == prev:
            return
        if kind == "battery":
            notify("UPS", "Zanik zasilania sieciowego - UPS pracuje z baterii.", "battery-caution")
        elif kind == "low":
            notify("UPS", "Niski stan baterii UPS!", "battery-empty")
        elif kind == "fault":
            notify("UPS", "Awaria UPS!", "dialog-error")
        elif kind == "ok" and prev in ("battery", "low", "fault"):
            notify("UPS", "Zasilanie sieciowe wróciło.", "battery-full-charged")
        elif kind == "offline" and prev is not None:
            notify("UPS", "Utracono komunikację z UPS.", "dialog-warning")
        elif kind == "ok" and prev == "offline":
            notify("UPS", "Komunikacja z UPS przywrócona.", "battery-good")

    # ---------- komendy sterujące (osobny wątek, żeby nie blokować GUI)
    def command(self, cmd, msg):
        def run():
            with self.lock:
                if self.ser is None:
                    GLib.idle_add(notify, "UPS", "Brak połączenia z UPS.", "dialog-warning")
                    return
                try:
                    ups.send(self.ser, cmd, expect_reply=False)
                except Exception as e:  # noqa: BLE001
                    GLib.idle_add(notify, "UPS", f"Błąd komendy: {e}", "dialog-error")
                    return
            GLib.idle_add(notify, "UPS", msg, "battery")
            time.sleep(1.5)
            self.wake.set()
        threading.Thread(target=run, daemon=True).start()

    # ---------- wątek odpytujący UPS
    def worker(self):
        fails = 0
        polls = 0
        while not self.stop.is_set():
            state = None
            with self.lock:
                try:
                    if self.ser is None:
                        self.ser = ups.open_port(self.args.port, self.args.baud)
                        time.sleep(1.0)  # CH340 / wybudzenie UPS-a
                    if self.ratings is None and polls % 12 == 0:
                        _l, f, _t = ups.query(self.ser, "F", ups.parse_f, tries=3, wait=2.0)
                        if f:
                            self.ratings = f
                    _l, q1, _t = ups.query(self.ser, "Q1", ups.parse_q1, tries=3, wait=2.0)
                    polls += 1
                    if q1:
                        fails = 0
                        state = {"online": True, "live": q1, "ratings": self.ratings,
                                 "ts": datetime.now(), "error": None}
                    else:
                        fails += 1
                        if fails >= 3:
                            state = {"online": False, "live": None, "ratings": self.ratings,
                                     "ts": datetime.now(), "error": "UPS nie odpowiada na Q1"}
                except Exception as e:  # noqa: BLE001  (SerialException, OSError...)
                    fails += 1
                    self.close_port()
                    state = {"online": False, "live": None, "ratings": self.ratings,
                             "ts": datetime.now(), "error": f"Port {self.args.port}: {e}"}
                if fails >= 3 and self.ser is not None:
                    self.close_port()  # wymuś ponowne otwarcie portu
                    fails = 0
            if state is not None:
                GLib.idle_add(self.apply_state, state)
            self.wake.wait(self.args.interval)
            self.wake.clear()
        with self.lock:
            self.close_port()

    def close_port(self):
        try:
            if self.ser is not None:
                self.ser.close()
        except Exception:  # noqa: BLE001
            pass
        self.ser = None


def main():
    ap = argparse.ArgumentParser(description="Ikona UPS Qoltec w zasobniku systemowym (XFCE)")
    ap.add_argument("--port", default="/dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=2400)
    ap.add_argument("--interval", type=float, default=5.0, help="odstęp odczytów [s]")
    ap.add_argument("--widget", action="store_true", help="pokaż widget na pulpicie")
    ap.add_argument("--no-tray", action="store_true", help="ukryj ikonę w zasobniku (włącza --widget)")
    args = ap.parse_args()
    if args.no_tray:
        args.widget = True

    signal.signal(signal.SIGINT, signal.SIG_DFL)
    TrayApp(args)
    Gtk.main()


if __name__ == "__main__":
    main()