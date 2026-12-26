"""User Access: which person sees which tool."""
import json
import threading

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QStyledItemDelegate,
                               QTableWidget, QTableWidgetItem, QWidget)

from ..access_control import fetch_remote_access
from ..config import ACCESS_FILE, ADMIN_EMAILS, CONTROLLABLE_TABS
from ..storage import load_gh_token
from . import style as ST
from . import widgets as W


class Tick(QStyledItemDelegate):
    """Draws the tick boxes, so a long list needs no widget per cell."""

    def __init__(self, matrix):
        super().__init__(matrix)
        self.matrix = matrix

    def paint(self, p, option, index):
        c, r = ST.pal(), option.rect
        p.save()
        p.fillRect(r.left(), r.bottom(), r.width(), 1, QColor(c["line"]))
        if index.column() == len(CONTROLLABLE_TABS):
            p.setPen(QColor(c["bad"]))
            p.drawText(r, Qt.AlignCenter, "Remove")
        else:
            var = self.matrix.var(index.row(), index.column())
            n = ST.px(17)
            box = QRect(r.center().x() - n // 2, r.center().y() - n // 2, n, n)
            W.draw_tick(p, box, bool(var and var.get()))
        if self.matrix.hasFocus() and index == self.matrix.currentIndex():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(c["acc"]), 1))
            p.drawRect(r.adjusted(1, 1, -2, -2))
        p.restore()


class Matrix(QTableWidget):

    def __init__(self, owner):
        super().__init__(0, len(CONTROLLABLE_TABS) + 1)
        self.owner, self.emails = owner, []
        self.setHorizontalHeaderLabels(CONTROLLABLE_TABS + [""])
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setShowGrid(False)
        self.setTabKeyNavigation(False)
        self.setAccessibleName("Access by person and tool")
        self.setItemDelegate(Tick(self))
        self.horizontalHeader().setDefaultAlignment(Qt.AlignCenter | Qt.TextWordWrap)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.verticalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.cellClicked.connect(self.act)
        W.scaled(self, self.size_cells)

    def size_cells(self):
        s = ST.px
        self.setMinimumHeight(s(190))
        self.horizontalHeader().setMinimumSectionSize(s(40))
        self.horizontalHeader().setFixedHeight(s(52))
        self.verticalHeader().setMinimumSectionSize(s(34))
        self.verticalHeader().setDefaultSectionSize(s(34))
        for c in range(self.columnCount()):
            self.setColumnWidth(c, s(92))
        for r in range(self.rowCount()):
            self.setRowHeight(r, s(34))

    def var(self, row, col):
        return self.owner.grid_checks.get((self.emails[row], CONTROLLABLE_TABS[col]))

    def fill(self, emails):
        self.emails = emails
        self.setRowCount(0)
        self.setRowCount(len(emails))
        self.setVerticalHeaderLabels(emails)
        for r, e in enumerate(emails):
            for c, tab in enumerate(CONTROLLABLE_TABS + ["Remove"]):
                it = QTableWidgetItem()
                it.setToolTip(f"{e}: {tab}")
                self.setItem(r, c, it)
                self.say(r, c)
        self.size_cells()

    def say(self, row, col):
        """What a screen reader hears for a cell."""
        if col < len(CONTROLLABLE_TABS):
            word = "on" if self.var(row, col).get() else "off"
            text = f"{CONTROLLABLE_TABS[col]} for {self.emails[row]}: {word}"
        else:
            text = f"Remove {self.emails[row]}"
        self.item(row, col).setData(Qt.AccessibleTextRole, text)

    def act(self, row, col):
        if col == len(CONTROLLABLE_TABS):
            self.owner._remove_access_user(self.emails[row])
            return
        v = self.var(row, col)
        v.set(not v.get())
        self.say(row, col)
        self.viewport().update()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and self.currentRow() >= 0:
            self.act(self.currentRow(), self.currentColumn())
        else:
            super().keyPressEvent(e)


class AccessPage:

    def _page_user_access(self):
        self.access_rules = {}
        self.grid_checks = {}
        self.gh_token_var = W.Var(load_gh_token())
        self.new_user_var = W.Var("")
        self.access_status = W.status()
        self._matrix = Matrix(self)
        new = W.line(self.new_user_var, "name@fleetx.io")
        W.scaled(new, lambda: new.setMaximumWidth(ST.px(280)))
        new.setAccessibleName("Email to add")
        new.returnPressed.connect(self._add_access_user)
        self._access_reload = W.button("Reload", self._reload_access_grid)
        self._access_edit = [
            new, W.button("Add user", self._add_access_user),
            W.button("Save all changes", self._save_access_to_gist, "main"), self._matrix]
        page = QWidget()
        page.setObjectName("pageBody")
        W.add(W.box(True, 14, (28, 20, 28, 20), page),
              W.add(W.box(True, 4), W.label("User Access", "h1"), W.label(
                  f"Tick a tool to give it to a person. Admin: "
                  f"{', '.join(sorted(ADMIN_EMAILS))} (every tool).", "dim", True)),
              self._access_bar(),
              self.access_status.label, self._matrix,
              W.card("GitHub token", W.row(
                  W.line(self.gh_token_var, "Token with gist scope", secret=True),
                  W.button("Save token", self._save_gh_token),
                  W.button("Open Gist in browser", self._open_gist_editor), gap=8)))
        page.layout().setStretchFactor(self._matrix, 1)
        self._reload_access_grid()
        return self._scroll(page)

    def _access_bar(self):
        new, add, save, _ = self._access_edit
        bar = W.row(new, add, None, self._access_reload, save, gap=8)
        bar.setStretchFactor(new, 5)
        return bar

    def _access_busy(self, on):
        """Nothing can be edited or saved while rules load or save, so a half
        loaded list can never replace the real one."""
        try:
            for w in self._access_edit + [self._access_reload]:
                w.setEnabled(not on)
        except RuntimeError:
            pass                            # signed out meanwhile

    def _reload_access_grid(self):
        self._access_busy(True)
        self.access_status.config(text="Loading...", foreground="black")
        matrix = self._matrix

        def worker():
            rules, rules_known = fetch_remote_access(), True
            if rules is not None:
                note = (f"Loaded {len(rules)} user(s) from Gist.", "green")
            else:
                try:
                    with open(ACCESS_FILE) as f:
                        rules = json.load(f)
                    note = ("Offline. Showing the last saved rules.", "red")
                except Exception:
                    rules, rules_known = {}, False
                    note = ("Could not load the rules. Reload when you are online.", "red")

            def finish():
                if self._matrix is not matrix:
                    return                  # signed out and in again meanwhile
                self.access_rules = {k.strip().lower(): list(v) for k, v in rules.items()}
                try:
                    self._build_grid()
                except RuntimeError:
                    return
                self.access_status.config(text=note[0], foreground=note[1])
                self._access_busy(False)
                # with nothing loaded, saving would wipe everyone's access
                self._access_edit[2].setEnabled(rules_known)
            self.after(0, finish)
        threading.Thread(target=worker, daemon=True).start()

    def _build_grid(self):
        emails = sorted(self.access_rules)
        self.grid_checks = {(e, t): W.Var(t in set(self.access_rules.get(e, [])))
                            for e in emails for t in CONTROLLABLE_TABS}
        self._matrix.fill(emails)
