"""Building blocks for the PySide6 interface.

The existing run code reads its inputs as Tk variables: thing.get(), and
box.get("1.0", "end"). Var and TextVar answer the same calls, so that code
runs unchanged. They hold a plain copy of the value, updated on the interface
thread, so a worker thread never touches a widget.
"""
from PySide6.QtCore import QObject, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox,
                               QDialog, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLayout, QLineEdit,
                               QPlainTextEdit, QPushButton, QSizePolicy,
                               QTableWidget, QVBoxLayout)

from . import style as ST


class Var(QObject):
    changed = Signal(object)

    def __init__(self, value=""):
        super().__init__()
        self._v = value

    def get(self, *_tk_range):
        return self._v

    def set(self, value):
        if value != self._v:
            self._v = value
            self.changed.emit(value)


class TextVar(Var):
    """Multi-line text. Tk always returns a trailing newline."""

    def get(self, *_tk_range):
        return self._v + "\n"

    def plain(self):
        return self._v


TONES = {"red": "badText", "bad": "badText", "#c62828": "badText",
         "green": "okText", "ok": "okText", "warn": "warnText",
         "blue": "infoText", "info": "infoText"}


class Status:
    """A label that accepts the .config(text=, foreground=) the run code uses."""

    def __init__(self, label, hide_empty=True):
        self.label = label
        self.hide_empty = hide_empty

    def config(self, text=None, foreground=None, fg=None, **_):
        tone = foreground or fg
        try:
            if tone is not None:
                self.label.setObjectName(TONES.get(tone, "dim"))
                self.label.style().unpolish(self.label)
                self.label.style().polish(self.label)
            if text is not None:
                self.label.setText(text.strip())
                self.label.setVisible(bool(text) or not self.hide_empty)
        except RuntimeError:
            pass                    # an answer that came after its page was closed


# ── sizes that a stylesheet cannot reach (layout spacing) follow the zoom ──

_scaled = []


def scaled(owner, apply):
    """Run apply() now and again after each zoom change, while owner lives."""
    entry = [apply, True]
    _scaled.append(entry)
    owner.destroyed.connect(lambda *_: entry.__setitem__(1, False))
    apply()


def rescale():
    _scaled[:] = [e for e in _scaled if e[1]]
    for e in list(_scaled):
        e[0]()


def box(vertical=True, gap=0, pad=(0, 0, 0, 0), parent=None):
    lay = (QVBoxLayout if vertical else QHBoxLayout)(parent)

    def apply():
        lay.setSpacing(ST.px(gap))
        lay.setContentsMargins(*[ST.px(n) for n in pad])
    scaled(lay, apply)
    return lay


def add(lay, *items):
    for it in items:
        if it is None:
            lay.addStretch(1)
        elif isinstance(it, QLayout):
            lay.addLayout(it)
        else:
            lay.addWidget(it)
    return lay


def label(text, name="", wrap=False):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    if name:
        w.setObjectName(name)
    if wrap:
        w.setWordWrap(True)
        w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
    return w


def button(text, on_click=None, kind="", tip=""):
    w = QPushButton(text)
    w.setProperty("kind", kind)
    w.setCursor(Qt.PointingHandCursor)
    if tip:
        w.setToolTip(tip)
        w.setAccessibleName(tip)
    if on_click:
        w.clicked.connect(lambda *_: on_click())
    return w


def card(title, *items):
    f = QFrame()
    f.setObjectName("card")
    lay = box(True, 12, (18, 16, 18, 16), f)
    if title:
        lay.addWidget(label(title, "h2"))
    add(lay, *items)
    return f


def line(var, placeholder="", secret=False, width=0):
    w = QLineEdit(str(var.get()))
    w.setPlaceholderText(placeholder)
    if secret:
        w.setEchoMode(QLineEdit.Password)
    w.textChanged.connect(var.set)
    var.changed.connect(lambda v: w.text() == v or w.setText(v))
    if width:
        scaled(w, lambda: w.setFixedWidth(ST.px(width)))
    return w


def text_area(var, rows, mono=False):
    w = QPlainTextEdit(var.plain())
    w.setProperty("mono", mono)
    w.setTabChangesFocus(True)
    w.textChanged.connect(lambda: var.set(w.toPlainText()))
    var.changed.connect(lambda v: w.toPlainText() == v or w.setPlainText(v))
    scaled(w, lambda: w.setFixedHeight(ST.px(20 * rows + 18)))
    return w


def field(text, widget, hint=""):
    lay = box(True, 6)
    lab = label(text, "lab")
    lab.setBuddy(widget)
    widget.setAccessibleName(text)
    # a fixed-width box must not make the whole field, and its hint, that narrow
    add(lay, lab, row(widget, None) if widget.maximumWidth() < 5000 else widget)
    if hint:
        lay.addWidget(label(hint, "dim", True))
    return lay


def row(*items, gap=10):
    return add(box(False, gap), *items)


def status(name="dim"):
    """An empty message line that appears when something is written to it."""
    w = label("", name, True)
    w.setVisible(False)
    return Status(w)


def fields(*cells, columns=2):
    """Fields in equal columns, read left to right. cells: field() layouts."""
    g = QGridLayout()
    scaled(g, lambda: (g.setHorizontalSpacing(ST.px(14)), g.setVerticalSpacing(ST.px(12)),
                       g.setContentsMargins(0, 0, 0, 0)))
    for i, c in enumerate(cells):
        g.addLayout(c, i // columns, i % columns)
    for n in range(columns):
        g.setColumnStretch(n, 1)
    return g


class Combo(QComboBox):
    """Drop-down that the run code can also use as a Tk one: current(), and
    config(values=...). The wheel only turns it once it has the focus, so
    scrolling the page never changes a choice."""
    opened = Signal()

    def __init__(self, var=None, values=(), editable=False, name=""):
        super().__init__()
        self.setEditable(editable)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(8)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName(name)
        self._index = -1
        self.currentIndexChanged.connect(lambda i: setattr(self, "_index", i))
        self.addItems(list(values))
        self.setCurrentIndex(-1)
        if var is not None:
            if editable:
                self.setInsertPolicy(QComboBox.NoInsert)
                self.completer().setCaseSensitivity(Qt.CaseSensitive)
                self.setEditText(str(var.get()))
            else:
                self.setCurrentIndex(self.findText(str(var.get())))
            self.currentTextChanged.connect(var.set)
            var.changed.connect(self._show_value)

    def _show_value(self, v):
        if v != self.currentText():
            if self.isEditable():
                self.setEditText(v)
            else:
                self.setCurrentIndex(self.findText(v))

    def current(self, index=None):
        if index is None:
            return self._index          # a plain number, safe from a run's thread
        self.setCurrentIndex(index)

    def config(self, values=None, **_):
        """Replace the choices and keep what is selected or typed."""
        if values is None:
            return
        values, text, was = list(values), self.currentText(), self._index
        self.blockSignals(True)
        if len(values) == self.count():
            for i, v in enumerate(values):      # in place: the list may be open
                self.setItemText(i, v)
        else:
            self.clear()
            self.addItems(values)
            same = was if 0 <= was < len(values) and values[was] == text \
                else self.findText(text)
            self.setCurrentIndex(same)
            if self.isEditable():
                self.setEditText(text)
        self._index = self.currentIndex()
        self.blockSignals(False)
        self.update()

    def showPopup(self):
        self.opened.emit()
        super().showPopup()

    def wheelEvent(self, e):
        super().wheelEvent(e) if self.hasFocus() else e.ignore()

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = ST.pal()
        p.setPen(QPen(QColor(c["dim"] if self.isEnabled() else c["off"]),
                      max(1.4, ST.px(16) / 10), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        x, y, n = self.width() - ST.px(17), self.height() / 2, ST.px(4)
        p.drawPolyline([_pt(x - n, y - n / 2), _pt(x, y + n / 2), _pt(x + n, y - n / 2)])


def table(heads, widths, rows=0, stretch=None, name=""):
    """Read-only table. widths are sizes at 100% zoom; rows, a height in rows."""
    t = QTableWidget(0, len(heads))
    t.setHorizontalHeaderLabels(heads)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    t.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    t.setShowGrid(False)
    t.setWordWrap(False)
    t.setTabKeyNavigation(False)
    t.setAccessibleName(name)
    t.verticalHeader().hide()
    t.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
    h = t.horizontalHeader()
    h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    h.setHighlightSections(False)
    h.setMinimumSectionSize(20)

    def size():
        for i, w in enumerate(widths):
            t.setColumnWidth(i, ST.px(w))
        v = t.verticalHeader()
        v.setMinimumSectionSize(ST.px(30))
        v.setDefaultSectionSize(ST.px(30))
        for r in range(t.rowCount()):
            t.setRowHeight(r, ST.px(30))
        if rows:
            t.setFixedHeight(ST.px(30 * rows + 36))
    scaled(t, size)
    if stretch is not None:
        h.setSectionResizeMode(stretch, QHeaderView.Stretch)
    return t


class Check(QCheckBox):
    """Check box drawn to match the design at any zoom, without image files."""

    def __init__(self, text, var):
        super().__init__(text)
        self.setChecked(bool(var.get()))
        self.toggled.connect(var.set)
        var.changed.connect(lambda v: self.setChecked(bool(v)))
        self.setCursor(Qt.PointingHandCursor)

    def sizeHint(self):
        fm = self.fontMetrics()
        s = super().sizeHint()
        s.setWidth(fm.horizontalAdvance(self.text()) + ST.px(28))
        s.setHeight(max(fm.height(), ST.px(20)))
        return s

    minimumSizeHint = sizeHint

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, _):
        p, c = QPainter(self), ST.pal()
        p.setRenderHint(QPainter.Antialiasing)
        n = ST.px(16)
        r = QRect(1, (self.height() - n) // 2, n, n)
        draw_tick(p, r, self.isChecked(), self.hasFocus())
        p.setPen(QColor(c["ink"] if self.isEnabled() else c["off"]))
        p.drawText(self.rect().adjusted(n + ST.px(9), 0, 0, 0),
                   Qt.AlignVCenter | Qt.AlignLeft, self.text())


def draw_tick(p, r, on, focus=False):
    c, n = ST.pal(), r.width()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(c["acc"] if on or focus else c["fline"]), 1.4))
    p.setBrush(QColor(c["acc"] if on else c["field"]))
    p.drawRoundedRect(r, ST.px(3), ST.px(3))
    if on:
        p.setPen(QPen(QColor(c["acc_ink"]), max(1.6, n / 8), Qt.SolidLine,
                      Qt.RoundCap, Qt.RoundJoin))
        x, y = r.x(), r.y()
        p.drawPolyline([_pt(x + n * .25, y + n * .52), _pt(x + n * .43, y + n * .70),
                        _pt(x + n * .76, y + n * .32)])


def _pt(x, y):
    from PySide6.QtCore import QPointF
    return QPointF(x, y)


def segments(var, options):
    """A two- or three-way switch. options: [(value, text), ...]"""
    f = QFrame()
    f.setObjectName("seg")
    f.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    lay = box(False, 3, (3, 3, 3, 3), f)
    group = QButtonGroup(f)
    buttons = {}
    for value, text in options:
        b = button(text, kind="seg")
        b.setCheckable(True)
        b.setChecked(var.get() == value)
        b.toggled.connect(lambda on, v=value: on and var.set(v))
        group.addButton(b)
        lay.addWidget(b)
        buttons[value] = b
    var.changed.connect(lambda v: v in buttons and buttons[v].setChecked(True))
    return f


class Dialog(QDialog):
    """Themed dialog: a title, then whatever is added to .body."""

    def __init__(self, parent, title, width=420):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.body = box(True, 14, (22, 20, 22, 18), self)
        scaled(self, lambda: self.setMinimumWidth(ST.px(width)))

    def buttons(self, *items):
        self.body.addLayout(row(None, *items, gap=8))


class Ask(QDialog):
    """Themed message box: a title, the text, and one or two buttons."""

    def __init__(self, parent, title, text, yes="OK", no=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        lay = box(True, 14, (22, 20, 22, 18), self)
        body = label(str(text), wrap=False)
        body.setWordWrap(True)
        scaled(body, lambda: body.setMinimumWidth(ST.px(380)))
        b = box(False, 8)
        b.addStretch(1)
        if no:
            b.addWidget(button(no, self.reject))
        ok = button(yes, self.accept, "main")
        ok.setDefault(True)
        b.addWidget(ok)
        add(lay, label(title, "h2"), body, b)
