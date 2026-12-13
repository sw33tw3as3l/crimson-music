#!/usr/bin/env python3
"""Crimson — Native GTK4 + WebKitGTK 6.0 frosted-glass music player (Hyprland extras optional)."""
import os
import sys
import threading
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("WebKit", "6.0")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit

from hypr_ctl import FULL_H, FULL_W, MINI_H, MINI_W, enter_mini_corner, exit_mini_corner
import appearance
from server import CrimsonBackend


GTK_CSS = b"""
window.crimson-window {
    background-color: transparent;
}
.crimson-root {
    background-color: rgba(16, 8, 7, 0.74);
    border: 1px solid rgba(255, 180, 168, 0.15);
    border-radius: 14px;
}
.crimson-titlebar {
    background-color: rgba(24, 11, 10, 0.45);
    border-bottom: 1px solid rgba(255, 180, 168, 0.08);
    padding: 0 10px 0 14px;
    min-height: 36px;
}
.crimson-titlebar.mini {
    min-height: 24px;
    padding: 0 6px 0 10px;
}
.crimson-dot {
    background-color: #ff3b30;
    border-radius: 999px;
    min-width: 7px;
    min-height: 7px;
}
.crimson-brand {
    color: rgba(247, 221, 217, 0.88);
    font-family: "JetBrains Mono", monospace;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 2.4px;
}
.crimson-titlebar.mini .crimson-brand {
    font-size: 9.5px;
    letter-spacing: 1.8px;
}
.crimson-tag {
    color: rgba(255, 180, 168, 0.48);
    font-family: "JetBrains Mono", monospace;
    font-size: 10px;
    letter-spacing: 1px;
}
button.win-btn {
    background: transparent;
    border: none;
    box-shadow: none;
    border-radius: 7px;
    color: rgba(247, 221, 217, 0.62);
    min-width: 26px;
    min-height: 24px;
    padding: 0;
    font-family: "Inter", sans-serif;
    font-size: 13px;
}
.crimson-titlebar.mini button.win-btn {
    min-width: 22px;
    min-height: 20px;
    font-size: 11.5px;
}
button.win-btn:hover {
    background-color: rgba(255, 180, 168, 0.11);
    color: #ffe3df;
}
button.win-btn.active {
    color: #ff3b30;
    background-color: rgba(255, 59, 48, 0.14);
}
button.win-btn.close:hover {
    background-color: rgba(255, 59, 48, 0.85);
    color: #ffffff;
}
"""


class CrimsonApp(Gtk.Application):
    def __init__(self):
        super().__init__(
            application_id="dev.kiarez.Crimson",
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )
        self.backend: CrimsonBackend | None = None
        self.win: Gtk.ApplicationWindow | None = None
        self.webview: WebKit.WebView | None = None
        self.titlebar: Gtk.Box | None = None
        self.tag_lbl: Gtk.Label | None = None
        self.btn_mini: Gtk.Button | None = None
        self.btn_min: Gtk.Button | None = None
        self.btn_max: Gtk.Button | None = None
        self.is_mini: bool = False

    def do_startup(self):
        Gtk.Application.do_startup(self)
        provider = Gtk.CssProvider()
        provider.load_from_data(GTK_CSS)
        display = Gdk.Display.get_default()
        if display:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        self.backend = CrimsonBackend()
        self._look_provider = Gtk.CssProvider()
        if display:
            Gtk.StyleContext.add_provider_for_display(
                display, self._look_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
            )
        self.backend.on_appearance = lambda: GLib.idle_add(self._apply_look)
        self._apply_look()
        self.backend.on_window_action = self._on_window_action_threadsafe
        self.backend.start()

    def _apply_look(self):
        """Apply accent + glass from the appearance settings to the native window frame."""
        a = self.backend.appearance if self.backend else appearance.DEFAULTS
        self._look_provider.load_from_data(appearance.gtk_css(a["accent"], a["glass"]).encode("utf-8"))
        return False

    def do_shutdown(self):
        if self.backend:
            self.backend.stop()
            self.backend = None
        Gtk.Application.do_shutdown(self)

    def _on_window_action_threadsafe(self, cmd: str):
        GLib.idle_add(self._handle_window_action, cmd)

    def _handle_window_action(self, cmd: str):
        if cmd == "mini_toggle":
            self.set_mini_mode(not self.is_mini)
        elif cmd == "mini_on":
            self.set_mini_mode(True)
        elif cmd == "mini_off":
            self.set_mini_mode(False)
        elif cmd == "close" and self.win:
            self.win.close()
        return False

    def set_mini_mode(self, enabled: bool):
        if self.is_mini == enabled or not self.win:
            return
        self.is_mini = enabled
        if self.backend:
            self.backend.mini_mode = enabled
            self.backend.broadcast_state()

        if self.titlebar:
            if enabled:
                self.titlebar.add_css_class("mini")
            else:
                self.titlebar.remove_css_class("mini")
        if self.tag_lbl:
            self.tag_lbl.set_visible(not enabled)
        if self.btn_min:
            self.btn_min.set_visible(not enabled)
        if self.btn_max:
            self.btn_max.set_visible(not enabled)
        if self.btn_mini:
            self.btn_mini.set_label("⤢" if enabled else "◲")
            self.btn_mini.set_tooltip_text("Expand Deck (C)" if enabled else "Mini Corner Mode (C)")
            if enabled:
                self.btn_mini.add_css_class("active")
            else:
                self.btn_mini.remove_css_class("active")

        if enabled:
            self.win.set_size_request(MINI_W, MINI_H)
            self.win.set_default_size(MINI_W, MINI_H)
        else:
            self.win.set_size_request(620, 440)
            self.win.set_default_size(FULL_W, FULL_H)

        # Let Hyprland snap/pin or restore/center off the GTK main thread
        def _hypr_apply():
            if enabled:
                enter_mini_corner()
            else:
                exit_mini_corner()

        threading.Thread(target=_hypr_apply, daemon=True).start()

    def do_activate(self):
        if self.win is not None:
            self.win.present()
            return

        win = Gtk.ApplicationWindow(application=self)
        win.set_title("Crimson")
        win.set_default_size(FULL_W, FULL_H)
        win.set_decorated(False)
        win.add_css_class("crimson-window")
        self.win = win

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.add_css_class("crimson-root")
        root.set_overflow(Gtk.Overflow.HIDDEN)

        # Native Wayland-draggable minimal titlebar
        handle = Gtk.WindowHandle()
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bar.add_css_class("crimson-titlebar")
        self.titlebar = bar

        dot = Gtk.Box()
        dot.add_css_class("crimson-dot")
        dot.set_valign(Gtk.Align.CENTER)
        bar.append(dot)

        brand = Gtk.Label(label="CRIMSON")
        brand.add_css_class("crimson-brand")
        bar.append(brand)

        tag = Gtk.Label(label="// DECK")
        tag.add_css_class("crimson-tag")
        bar.append(tag)
        self.tag_lbl = tag

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        bar.append(spacer)

        btn_mini = Gtk.Button(label="◲")
        btn_mini.add_css_class("win-btn")
        btn_mini.set_tooltip_text("Mini Corner Mode (C)")
        btn_mini.set_valign(Gtk.Align.CENTER)
        btn_mini.connect("clicked", lambda *_: self.set_mini_mode(not self.is_mini))
        bar.append(btn_mini)
        self.btn_mini = btn_mini

        btn_min = Gtk.Button(label="─")
        btn_min.add_css_class("win-btn")
        btn_min.set_valign(Gtk.Align.CENTER)
        btn_min.connect("clicked", lambda *_: win.minimize())
        bar.append(btn_min)
        self.btn_min = btn_min

        btn_max = Gtk.Button(label="□")
        btn_max.add_css_class("win-btn")
        btn_max.set_valign(Gtk.Align.CENTER)
        btn_max.connect("clicked", lambda *_: win.unmaximize() if win.is_maximized() else win.maximize())
        bar.append(btn_max)
        self.btn_max = btn_max

        btn_close = Gtk.Button(label="✕")
        btn_close.add_css_class("win-btn")
        btn_close.add_css_class("close")
        btn_close.set_valign(Gtk.Align.CENTER)
        btn_close.connect("clicked", lambda *_: win.close())
        bar.append(btn_close)

        handle.set_child(bar)
        root.append(handle)

        # Transparent WebKitGTK 6.0 surface
        wv = WebKit.WebView()
        wv.set_vexpand(True)
        wv.set_hexpand(True)
        rgba = Gdk.RGBA()
        rgba.red = 0.0
        rgba.green = 0.0
        rgba.blue = 0.0
        rgba.alpha = 0.0
        wv.set_background_color(rgba)

        settings = wv.get_settings()
        settings.set_enable_smooth_scrolling(True)
        settings.set_enable_developer_extras(False)
        settings.set_enable_back_forward_navigation_gestures(False)
        wv.connect("context-menu", lambda *_: True)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_file_drop)
        win.add_controller(drop)

        assert self.backend is not None
        wv.load_uri(f"http://127.0.0.1:{self.backend.port}/")
        self.webview = wv
        root.append(wv)

        win.set_child(root)
        win.present()

    def do_open(self, files, n_files, hint):
        self.do_activate()
        self._enqueue_gio_files(files)

    def _on_file_drop(self, target, value, x, y):
        try:
            files = value.get_files()
            self._enqueue_gio_files(files)
            return True
        except Exception:
            return False

    def _enqueue_gio_files(self, files):
        if not self.backend or not files:
            return
        first = True
        for f in files:
            path = f.get_path()
            if not path or not os.path.isfile(path):
                continue
            try:
                uri = f"file://{path}"
                if first:
                    self.backend.handle_action({"action": "play_uri", "uri": uri})
                    first = False
                else:
                    self.backend.handle_action({"action": "add_uri", "uri": uri})
            except Exception:
                pass


def main():
    app = CrimsonApp()
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
