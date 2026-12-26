"""A− / A+ zoom (v4.1.2).

Up to v4.1.1 each click multiplied the previous one, so A− could make the text
bigger, and headings, logs and table rows ignored zoom until a restart. These
tests fail if any of that comes back.
"""
import inspect
import re
import sys
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import ttk

import pytest

from fleetx_toolkit.ui import zoom as Z

PKG = Path(Z.__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    r.withdraw()
    yield r
    r.destroy()


@pytest.fixture
def zoom(root):
    z = Z.Zoom(root)
    yield z
    while z.level != 1.0:                 # leave the shared fonts at 100%
        z.step(1 if z.level < 1.0 else -1)


def sizes(z):
    return [abs(int(f.cget("size"))) for f, _ in z._fonts]


class TestClamp:
    @pytest.mark.parametrize("raw,want", [
        (1.0, 1.0), ("1.3", 1.3), (99, 1.8), (-3, 0.7), (None, 1.0),
        ("abc", 1.0), (float("nan"), 1.0)])
    def test_any_saved_value_is_usable(self, raw, want):
        assert Z.clamp(raw) == want


class TestStepping:
    def test_every_click_moves_text_the_right_way(self, zoom):
        zoom.font(9, "bold"); zoom.font(8); zoom.font(9, family="Consolas")
        before = sizes(zoom)
        while zoom.step(1):
            now = sizes(zoom)
            assert all(n > b for n, b in zip(now, before)), zoom.level
            before = now
        while zoom.step(-1):
            now = sizes(zoom)
            assert all(n < b for n, b in zip(now, before)), zoom.level
            before = now

    def test_same_percentage_is_always_the_same_size(self, zoom):
        zoom.font(10)
        seen = {zoom.level: sizes(zoom)}
        for direction in [1] * 9 + [-1] * 12 + [1] * 12 + [-1] * 9:
            zoom.step(direction)
            assert seen.setdefault(zoom.level, sizes(zoom)) == sizes(zoom)

    def test_zoom_never_changes_tk_scaling(self, zoom, root):
        """Tk's scaling feeds the DPI reading; changing it caused the runaway."""
        before = root.tk.call("tk", "scaling")
        zoom.step(1); zoom.step(1)
        assert root.tk.call("tk", "scaling") == before

    def test_stops_at_the_limits(self, zoom):
        while zoom.step(1):
            pass
        assert zoom.level == Z.MAX_ZOOM and zoom.step(1) is False


class TestLiveWidgets:
    def test_existing_heading_resizes_without_a_rebuild(self, zoom, root):
        # Some Linux builds of Tk only have a bitmap font with a single size, so
        # no text can grow there. Windows always has real fonts: never skip.
        small, large = (tkfont.Font(root=root, family="Segoe UI", size=-n)
                        .metrics("linespace") for n in (12, 17))
        if small == large and sys.platform != "win32":
            pytest.skip("this Tk has no scalable fonts")
        lbl = ttk.Label(root, text="Heading", font=zoom.font(9, "bold"))
        root.update_idletasks()
        before = lbl.winfo_reqheight()
        for _ in range(4):
            zoom.step(1)
        root.update_idletasks()
        assert lbl.winfo_reqheight() > before
        lbl.destroy()

    def test_table_rows_are_taller_than_their_text(self, zoom, root):
        while zoom.step(1):
            pass
        line = tkfont.nametofont("TkDefaultFont", root=root).metrics("linespace")
        assert int(ttk.Style(root).lookup("Treeview", "rowheight")) > line

    def test_pixel_sizes_follow_and_dead_widgets_are_dropped(self, zoom, root):
        f = tk.Frame(root); zoom.widget(f, width=300)
        start = int(f.cget("width"))
        zoom.step(1)
        assert int(f.cget("width")) == zoom.px(300) > start
        calls = []
        zoom.on_change(f, lambda: calls.append(1))
        f.destroy(); zoom.step(1)
        assert calls == [1] and not zoom._widgets


class TestNothingBypassesZoom:
    def test_no_fixed_fonts_in_the_ui(self):
        """font=("Segoe UI", 9) ignores zoom. Use self.zoom.font(9)."""
        bad = []
        for p in sorted(PKG.rglob("*.py")):
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"font\s*=\s*[(\"']", line):
                    bad.append(f"{p.name}:{n}")
        assert not bad, bad

    def test_only_zoom_py_touches_tk_scaling(self):
        users = [p.name for p in PKG.rglob("*.py")
                 if re.search(r"""["']scaling["']""", p.read_text(encoding="utf-8"))]
        assert users == ["zoom.py"]


def test_save_settings_keeps_zoom_and_theme(monkeypatch):
    """The Settings tab used to overwrite the file, losing zoom, theme and email."""
    from types import SimpleNamespace as NS
    from fleetx_toolkit.ui import app
    store = {"ui_scale": 1.3, "ui_theme": "dark", "last_email": "a@fleetx.io"}
    saved = {}
    monkeypatch.setattr(app, "load_settings", lambda: dict(store))
    monkeypatch.setattr(app, "save_settings", saved.update)
    fake = NS(delay_var=NS(get=lambda: "1500"), auto_retry_var=NS(get=lambda: True),
              settings_status=NS(config=lambda **k: None))
    app.FleetXToolkit._save_settings_ui(fake)
    assert saved == {**store, "delay_ms": 1500, "auto_retry": True}


def test_dpi_awareness_is_set_before_the_window_exists():
    from fleetx_toolkit.ui import app
    src = inspect.getsource(app.FleetXToolkit.__init__)
    assert src.index("enable_dpi_awareness()") < src.index("super().__init__()")
