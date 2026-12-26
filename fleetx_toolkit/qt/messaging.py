"""Messaging: conversation list and thread.

The list is a model with a painted row, so a poll repaints rows and never
creates or destroys widgets, however many conversations there are.
"""
from PySide6.QtCore import QAbstractListModel, QModelIndex, QRect, QSize, Qt
from PySide6.QtGui import (QColor, QFont, QPainter, QTextBlockFormat, QTextCharFormat,
                           QTextCursor)
from PySide6.QtWidgets import (QListView, QSplitter, QStyledItemDelegate, QTextEdit,
                               QWidget)

from .. import device_status as DS
from .. import messaging as M
from ..config import MESSAGING_SIM_NAMES, sim_id_for_name
from ..dialogs import messagebox
from ..sms import normalize_number
from . import style as ST
from . import widgets as W


class Conversations(QAbstractListModel):
    """Rows are (phone, unread, open, time, preview)."""

    def __init__(self):
        super().__init__()
        self.rows = ()

    def rowCount(self, _=QModelIndex()):
        return len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        row = self.rows[index.row()]
        if role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            return f"{row[0]}{', unread' if row[1] else ''}, {row[3]}, {row[4]}"
        return row if role == Qt.UserRole else None

    def show(self, rows):
        same = [r[0] for r in rows] == [r[0] for r in self.rows]
        if same:
            changed = [i for i, r in enumerate(rows) if r != self.rows[i]]
            self.rows = rows
            for i in changed:
                self.dataChanged.emit(self.index(i), self.index(i))
        else:
            self.beginResetModel()
            self.rows = rows
            self.endResetModel()


class RowPainter(QStyledItemDelegate):

    def sizeHint(self, *_):
        return QSize(ST.px(200), ST.px(60))

    def paint(self, p, option, index):
        phone, unread, is_open, when, preview = index.data(Qt.UserRole)
        c, s, r = ST.pal(), ST.px, option.rect
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(r, QColor(c["sel"] if is_open else c["panel"]))
        p.fillRect(r.left(), r.bottom(), r.width(), 1, QColor(c["line"]))
        n = s(36)
        disc = QRect(r.left() + s(10), r.top() + (r.height() - n) // 2, n, n)
        shade = QColor(M.avatar_color(phone))
        p.setPen(Qt.NoPen)
        p.setBrush(shade)
        p.drawEllipse(disc)
        font = QFont(option.font)

        def write(rect, text, px, colour, bold=False, align=Qt.AlignLeft):
            font.setPixelSize(px)
            font.setBold(bold)
            p.setFont(font)
            p.setPen(QColor(colour))
            text = p.fontMetrics().elidedText(text, Qt.ElideRight, rect.width())
            p.drawText(rect, align | Qt.AlignVCenter, text)
        light = 0.299 * shade.red() + 0.587 * shade.green() + 0.114 * shade.blue() > 140
        write(disc, M.avatar_initials(phone), s(13), "#111111" if light else "#FFFFFF",
              True, Qt.AlignHCenter)
        x = disc.right() + s(10)
        right = r.right() - s(10)
        top, h = r.top() + s(9), s(20)
        clock = s(44)
        write(QRect(right - clock, top, clock, h), when, s(12), c["dim"], align=Qt.AlignRight)
        if unread:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["acc"]))
            p.drawEllipse(right - s(8), top + h + s(6), s(8), s(8))
        write(QRect(x, top, right - clock - x - s(4), h), phone, s(14), c["ink"], unread)
        write(QRect(x, top + h, right - x - s(14), h), preview, s(13), c["dim"])
        p.restore()


class MessagingPage:

    def _page_messaging(self):
        self._msg_threads = {}
        self._msg_last_id = 0
        self._msg_active_phone = None
        self._msg_polling = False
        self._msg_device_id = sim_id_for_name(MESSAGING_SIM_NAMES[0])
        self._msg_pending_status = {}
        self._msg_unread = set()
        self._msg_query = ""
        self._msg_shown = None

        self.msg_sim = W.Var(MESSAGING_SIM_NAMES[0])
        self._msg_sim_cb = self._sim_combo(self.msg_sim, MESSAGING_SIM_NAMES)
        self._msg_sim_cb.activated.connect(lambda _: self._msg_pick_sim())
        self.msg_sim_state = W.Status(W.label("", "badText"))
        self.msg_sim_state.label.setVisible(False)
        start = W.button("▶ Start", self._msg_toggle)
        self.msg_toggle_btn = W.Status(start)
        self.msg_status = W.Status(W.label("Stopped", "dim", True), hide_empty=False)
        self.msg_search = W.Var("")
        self.msg_search.changed.connect(lambda _: self._msg_apply_filter())
        search = W.line(self.msg_search, "Search conversations")
        search.setAccessibleName("Search conversations")
        sims = self._msg_sim_cb
        W.scaled(sims, lambda: sims.setMaximumWidth(ST.px(320)))

        self._msg_model = Conversations()
        self._msg_view = v = QListView()
        v.setModel(self._msg_model)
        v.setItemDelegate(RowPainter(v))
        v.setUniformItemSizes(True)
        v.setVerticalScrollMode(QListView.ScrollPerPixel)
        v.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        v.setAccessibleName("Conversations")
        v.clicked.connect(self._msg_open_index)
        v.activated.connect(self._msg_open_index)       # Enter
        W.scaled(v, lambda: (v.setMinimumHeight(ST.px(140)), v.doItemsLayout()))
        left, right = QWidget(), QWidget()
        W.add(W.box(True, 10, (0, 0, 8, 0), left),
              W.button("New message", self._msg_new_message, "main"), search, v)

        self.msg_thread_lbl = W.Status(W.label("Select a conversation", "h2"))
        self.msg_thread_box = t = QTextEdit()
        t.setObjectName("thread")
        t.setReadOnly(True)
        t.setUndoRedoEnabled(False)
        t.setAccessibleName("Conversation")
        self.msg_reply = W.Var("")
        reply = W.line(self.msg_reply, "Write a reply")
        reply.setAccessibleName("Reply")
        reply.returnPressed.connect(self._msg_send_reply)
        W.add(W.box(True, 10, (8, 0, 0, 0), right), self.msg_thread_lbl.label, t,
              W.row(reply, W.button("Send", self._msg_send_reply, "main"), gap=8))
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(1, 1)

        def widths():
            room = max(300, self.width() - ST.px(232 + 56))
            side = min(ST.px(310), room * 2 // 5)       # the thread keeps the larger part
            split.setHandleWidth(ST.px(5))
            split.setSizes([side, room - side])
        W.scaled(split, widths)

        page = QWidget()
        page.setObjectName("pageBody")
        W.add(W.box(True, 10, (28, 20, 28, 20), page),
              W.row(W.label("Messaging", "h1"), None, *self._sms_who()),
              W.row(self._msg_sim_cb, self.msg_sim_state.label, start, None),
              self.msg_status.label, split)
        page.layout().setStretchFactor(split, 1)
        return self._scroll(page)

    # ── list ──

    def _msg_pick_sim(self):
        self._sim_apply_status()
        self._msg_switch_sim()

    def _msg_force_redraw(self):
        """The list compares rows itself, so there is nothing to force."""

    def _msg_refresh_conv_list(self):
        phones = M.filter_threads(self._msg_threads, self._msg_query, None)
        bar = self._msg_view.verticalScrollBar()
        at = bar.value()
        self._msg_model.show(tuple(
            (p, p in self._msg_unread, p == self._msg_active_phone,
             M.last_time(self._msg_threads, p), M.preview_text(self._msg_threads, p, 80))
            for p in phones))
        bar.setValue(at)

    def _msg_open_index(self, index):
        self._msg_open_phone(index.data(Qt.UserRole)[0])

    def _msg_open_phone(self, phone):
        self._msg_mark_activity()
        self._msg_active_phone = phone
        self._msg_unread.discard(phone)
        self._msg_render_thread()
        self._msg_refresh_conv_list()

    # ── thread ──

    def _msg_render_thread(self):
        phone = self._msg_active_phone
        title = (f"{phone}   ({DS.label_to_name(self.msg_sim.get())})" if phone
                 else "Select a conversation")
        lines = []
        for m in M.conversation(self._msg_threads, phone) if phone else []:
            when = self._msg_short_time(m.get("date", ""))
            badge = "" if m["dir"] == "in" else \
                M.STATUS_LABEL.get(m.get("status", M.SENT_PENDING), "")
            lines.append((m["dir"], str(m["msg"]), "   ".join(x for x in (when, badge) if x)))
        shown = (phone, title, lines, ST.zoom(), ST.pal()["bg"])
        if shown == self._msg_shown:
            return
        same_thread = bool(self._msg_shown) and self._msg_shown[0] == phone
        self._msg_shown = shown
        self.msg_thread_lbl.config(text=title)
        box, c, s = self.msg_thread_box, ST.pal(), ST.px
        bar = box.verticalScrollBar()
        at, at_end = bar.value(), bar.value() >= bar.maximum() - 4
        box.setUpdatesEnabled(False)
        box.clear()
        cur = QTextCursor(box.document())
        gap = max(s(40), box.viewport().width() // 4)

        def block(mine, colour, size, top, bottom):
            b = QTextBlockFormat()
            b.setAlignment(Qt.AlignRight if mine else Qt.AlignLeft)
            b.setLeftMargin(gap if mine else s(6))
            b.setRightMargin(s(6) if mine else gap)
            b.setTopMargin(top)
            b.setBottomMargin(bottom)
            f = QTextCharFormat()
            f.setForeground(QColor(colour))
            f.setProperty(QTextCharFormat.FontPixelSize, size)
            if box.document().isEmpty() and cur.position() == 0:
                cur.setBlockFormat(b)
            else:
                cur.insertBlock(b)
            cur.setCharFormat(f)
            return f
        for way, text, meta in lines:
            mine = way != "in"
            f = block(mine, c["acc"] if mine else c["ink"], s(14), s(8), 0)
            cur.insertText(("→ " if mine else "← ") + text.replace("\n", "\u2028"), f)
            if meta:
                f = block(mine, c["dim"], s(12), s(1), s(4))
                cur.insertText(meta, f)
        box.setUpdatesEnabled(True)
        bar.setValue(at if same_thread and not at_end else bar.maximum())

    # ── a message to any number ──

    def _msg_new_message(self):
        d = W.Dialog(self, "New message", 460)
        to, text = W.Var(""), W.TextVar("")
        help_text = f"Separate numbers with commas, up to {M.MAX_RECIPIENTS}."
        who, size = W.Status(W.label(help_text, "dim")), W.label("0 chars, 0 SMS", "dim")

        def recipients(_=None):
            nums, err = M.parse_recipients(to.get(), normalize_number)
            if err and to.get().strip():
                who.config(text=err, fg="bad")
            elif nums:
                who.config(text=f"{len(nums)} recipient" + ("" if len(nums) == 1 else "s"),
                           fg="ok")
            else:
                who.config(text=help_text, fg="gray")

        def count(_=None):
            n, seg = M.sms_segments(text.plain())
            size.setText(f"{n} chars, {seg} SMS")
        to.changed.connect(recipients)
        text.changed.connect(count)

        def send():
            numbers, err = M.parse_recipients(to.get(), normalize_number)
            body = text.plain().strip()
            if err:
                messagebox.showerror("New message", err)
                return
            if not body:
                messagebox.showerror("New message", "Enter a message.")
                return
            if not self._current_sms_token():
                messagebox.showerror("New message", "No SemySMS token. Save it in the "
                                     "SMS Command tab first.")
                return
            d.accept()
            for num in numbers:             # each number gets its own conversation
                self._msg_threads.setdefault(num, [])
                self._msg_active_phone = num
                self.msg_reply.set(body)
                self._msg_send_reply()
            self._msg_refresh_conv_list()
            self._msg_render_thread()
        entry = W.line(to)
        ok = W.button("Send", send, "main")
        W.add(d.body, W.label("New message", "h1"),
              W.label(f"Send from {DS.label_to_name(self.msg_sim.get())}", "dim"),
              W.field("To", entry), who.label,
              W.field("Message", W.text_area(text, 4)), size)
        cancel = W.button("Cancel", d.reject)
        d.buttons(cancel, ok)
        for b in (ok, cancel):
            b.setAutoDefault(False)         # Enter in the number box must not send
        entry.setFocus()
        d.exec()
        d.deleteLater()
