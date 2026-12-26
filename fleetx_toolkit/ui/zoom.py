"""The A− / A+ zoom (v4.1.2). The ONLY place text and pixel sizes are scaled.

    size on screen = design size × display DPI × zoom

The rule that keeps this stable: the DPI is measured ONCE, before anything is
scaled, and every size is computed from its original design size — never from
the size currently on screen. Up to v4.1.1 each click re-read the DPI from Tk
after zoom had already changed it, so every click multiplied the last one and
A− could make the text bigger.

For the tabs:
  • fonts:   self.zoom.font(9, "bold")   never a ("Segoe UI", 9) tuple. Tk
             resolves a tuple once and it then ignores zoom until a restart.
  • pixels:  self.zoom.widget(w, width=300) follows zoom for w's lifetime;
             self.zoom.px(460) is a one-off, for short-lived dialogs.
"""
import sys
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

MIN_ZOOM, MAX_ZOOM, STEP = 0.7, 1.8, 0.1

NAMED_FONTS = ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont",
               "TkFixedFont", "TkTooltipFont", "TkCaptionFont",
               "TkSmallCaptionFont", "TkIconFont")


def clamp(value):
    """Any saved or typed value -> a valid zoom level (100% if unreadable)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 1.0
    if v != v:                          # NaN
        return 1.0
    return min(MAX_ZOOM, max(MIN_ZOOM, round(v, 1)))


def enable_dpi_awareness():
    """Tell Windows we handle display scaling ourselves, so text is crisp at
    125%/150% instead of bitmap-stretched. Must run BEFORE the Tk window
    exists, or Tk has already sized its fonts for the wrong DPI."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # system DPI aware
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()        # older Windows
    except Exception:
        pass


class Zoom:
    def __init__(self, root, level=1.0):
        self.root = root
        self.level = clamp(level)
        self.dpi = self._measure_dpi()
        # Fixed for the life of the app. Zoom must never touch it again.
        root.tk.call("tk", "scaling", self.dpi / 72.0)
        self._fonts = []                # (font, design size in px at 100%)
        self._cache = {}
        self._widgets = []              # (widget, {option: design px})
        self._listeners = []            # (owner widget, callback)
        for name in NAMED_FONTS:
            try:
                f = tkfont.nametofont(name, root=root)
                size = int(f.cget("size")) or 9
            except Exception:
                continue
            # Tk: positive = points, negative = pixels
            self._fonts.append((f, size * self.dpi / 72.0 if size > 0 else -size))
        # Notebook tabs get their own font so a full tab strip can hold back
        # (see fit_tabs) without affecting other text.
        self._tab_px = 9 * self.dpi / 72.0
        self.tab_font = tkfont.Font(
            root=root, family=tkfont.nametofont("TkDefaultFont", root=root).cget("family"),
            size=-round(self._tab_px))
        self._tab_nb = None
        self.apply()

    def _measure_dpi(self):
        if sys.platform == "win32":
            try:
                import ctypes
                dpi = int(ctypes.windll.user32.GetDpiForSystem())
                if dpi >= 96:
                    return float(dpi)
            except Exception:
                pass                    # before Windows 10 1607
        try:
            return max(96.0, float(self.root.winfo_fpixels("1i")))
        except Exception:
            return 96.0

    # ── what the tabs use ──

    def px(self, n):
        """Design pixels (at 100%, 96 dpi) -> screen pixels right now."""
        return max(1, int(round(n * self.dpi / 96.0 * self.level)))

    def font(self, size, weight="normal", family="Segoe UI"):
        """A shared font that follows zoom. Size is in points at 100%."""
        key = (family, size, weight)
        if key not in self._cache:
            base = size * self.dpi / 72.0
            f = tkfont.Font(root=self.root, family=family, weight=weight,
                            size=self._font_px(base))
            self._cache[key] = f
            self._fonts.append((f, base))
        return self._cache[key]

    def widget(self, w, **options):
        """Keep pixel options (width, height, wraplength) in step with zoom."""
        self._widgets.append((w, options))
        w.configure(**{k: self.px(v) for k, v in options.items()})

    def on_change(self, owner, callback):
        """Run callback after each zoom change, and once now, while owner lives."""
        self._listeners.append((owner, callback))
        callback()

    # ── changing the level ──

    def step(self, direction):
        """+1 or -1. Returns True if the level changed."""
        new = clamp(self.level + STEP * direction)
        if new == self.level:
            return False
        self.level = new
        self.apply()
        return True

    def _font_px(self, base):
        # Whole pixels (negative = pixels to Tk), not points: rounding to whole
        # points makes some 10% steps change nothing.
        return -max(7, int(round(base * self.level)))

    @staticmethod
    def _set_size(font, size):
        if int(font.cget("size")) != size:      # each change re-lays-out the app
            font.configure(size=size)

    @staticmethod
    def _alive(w):
        try:
            return bool(w.winfo_exists())
        except tk.TclError:
            return False

    def apply(self):
        for f, base in self._fonts:
            self._set_size(f, self._font_px(base))
        self.apply_styles()
        self._widgets = [e for e in self._widgets if self._alive(e[0])]
        for w, options in self._widgets:
            w.configure(**{k: self.px(v) for k, v in options.items()})
        self._listeners = [e for e in self._listeners if self._alive(e[0])]
        for _, callback in self._listeners:
            callback()
        self.fit_tabs()

    def apply_styles(self):
        """ttk sizes that are plain pixels. Call again after a theme change,
        which resets them."""
        style = ttk.Style(self.root)
        line = tkfont.nametofont("TkDefaultFont", root=self.root).metrics("linespace")
        style.configure("Treeview", rowheight=max(self.px(23), line + 4))
        style.configure("TNotebook.Tab", font=self.tab_font)
        for name in ("TCheckbutton", "TRadiobutton"):
            style.configure(name, indicatorsize=self.px(10))

    # ── the main tab strip ──

    def track_tabs(self, nb):
        self._tab_nb = nb
        nb.bind("<Configure>", lambda e: self.fit_tabs(), add="+")
        self.fit_tabs()

    def fit_tabs(self):
        """Tabs grow with zoom until the strip is full, then stay at the
        largest size that fits, never below 100%. Otherwise ttk squeezes the
        tabs and cuts the ends off their names."""
        want = -self._font_px(self._tab_px)
        nb = self._tab_nb
        if nb is not None and self._alive(nb) and nb.winfo_width() > 1:
            floor = min(want, int(round(self._tab_px)))
            names = [nb.tab(t, "text") for t in nb.tabs()]
            room = nb.winfo_width() - 32 * len(names)    # padding and borders
            probe = tkfont.Font(root=self.root, font=self.tab_font)
            while want > floor:
                probe.configure(size=-want)
                if sum(probe.measure(n) for n in names) <= room:
                    break
                want -= 1
        self._set_size(self.tab_font, -want)
