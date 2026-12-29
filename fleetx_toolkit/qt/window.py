"""Main window: sign in, sidebar, live log, zoom, and running one tool at a time.

What a tool does is in fleetx_toolkit/runs. What it looks like is in the page
modules next to this file. The rules here: network and file work never runs on
the interface thread, and widgets are only touched on it (see after()).
"""
import re
import sys
import threading

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QApplication, QFrame, QMainWindow, QPlainTextEdit,
                               QProgressBar, QScrollArea, QSplitter, QStackedWidget,
                               QWidget)

from .. import access_control, state
from ..access_control import allowed_tabs_for, get_remote_meta, load_access
from ..config import APP_VERSION, DELAY_MS, load_settings, save_settings
from ..dialogs import messagebox
from ..runs.access import AccessRuns
from ..runs.asset_assign import AssetAssignRuns
from ..runs.base import RunBase
from ..runs.bulk_onboard import BulkOnboardRuns
from ..runs.commands import CommandRuns
from ..runs.devices import DeviceRuns
from ..runs.messaging import MessagingRuns
from ..runs.misc import MiscRuns
from ..runs.sms import SmsRuns
from ..runs.sms_users import SmsUserRuns
from ..runs.ticket_comments import TicketCommentRuns
from ..storage import (clear_credentials, load_bearer_token, load_commands,
                       load_credentials)
from ..updater import check_update
from . import style as ST
from . import widgets as W
from .access import AccessPage
from .bulk import BulkPage
from .messaging import MessagingPage
from .sms import SmsPages
from .tools import ToolPages

GROUPS = [
    ("Devices", ["Device Add", "Vehicle-Device Map", "SensorType", "Bulk Onboard"]),
    ("SIMs", ["SIM Inventory", "SIM Update"]),
    ("Commands", ["Send Command", "Sequential 2-Phase"]),
    ("Assets", ["Assets", "Asset Assign/Attach"]),
    ("Tickets", ["Tickets", "Ticket Comments"]),
    ("Messaging", ["SMS Command", "Messaging"]),
    ("Admin", ["User Access", "SMS Users"]),
]
SMS_TOOLS = ("SMS Command", "Messaging", "SMS Users")    # behind the SMS sign in
NO_LOG = ("Messaging", "SMS Users", "User Access", "SMS sign in")
STACK_BELOW = 1100                   # log goes under the form below this width


class LogPanel(QFrame):
    """Live log with STOP, progress and counts."""
    MAX_LINES = 2000
    STEP = re.compile(r"^\s*\[(\d+)/(\d+)\]")
    RETRY = re.compile(r"^\s*\[retry (\d+)/(\d+)\]")

    def __init__(self, on_stop):
        super().__init__()
        self.setObjectName("log")
        self.title = W.label("Live log", "h2")
        self.state = W.label("Nothing has run yet", "dim")
        self.stop = W.button("STOP", on_stop, "stop", "Stop the current run")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.counts = W.label("", "dim")
        self.counts.setTextFormat(Qt.RichText)
        self.box = QPlainTextEdit()
        self.box.setObjectName("logBox")
        self.box.setReadOnly(True)
        self.box.setMaximumBlockCount(self.MAX_LINES)
        self.box.setAccessibleName("Live log")
        self.lines = []                      # (text, tag), kept for recolouring
        lay = W.box(True, 10, (20, 18, 20, 12), self)
        head = W.add(W.box(True, 2), self.title, self.state)
        W.add(lay, W.row(head, None, self.stop), self.bar, self.counts, self.box)
        lay.setStretchFactor(self.box, 1)
        self.reset()
        self.set_running(False)

    def reset(self, title="Live log"):
        self.title.setText(title)
        self.done = self.failed = self.total = 0
        self.given = False                   # True: the tool reports its own counts
        self._draw_counts()

    def set_running(self, on, word=None):
        self.stop.setEnabled(on)
        if word:
            self.state.setText(word)

    def _draw_counts(self):
        p = ST.pal()
        self.bar.setVisible(self.total > 0)
        self.counts.setVisible(self.total > 0)
        self.bar.setRange(0, max(1, self.total))
        self.bar.setValue(self.done + self.failed)
        left = max(0, self.total - self.done - self.failed)
        self.counts.setText(
            f"<b style='color:{p['ok']}'>{self.done}</b> done &nbsp;&nbsp; "
            f"<b style='color:{p['bad']}'>{self.failed}</b> failed &nbsp;&nbsp; "
            f"<b style='color:{p['ink']}'>{left}</b> left")

    def set_counts(self, done, failed, total):
        self.given = True
        self.done, self.failed, self.total = done, failed, total
        self._draw_counts()

    def _count(self, msg, tag):
        """Progress is read from the numbered result lines the run code logs."""
        if self.given:
            return
        m = self.RETRY.match(msg)
        if m:
            if tag == "ok" and self.failed:
                self.failed -= 1
                self.done += 1
        else:
            m = self.STEP.match(msg)
            if not m:
                return
            if m.group(1) == "1":
                self.done = self.failed = 0
            self.total = int(m.group(2))
            if tag == "err":
                self.failed += 1
            else:
                self.done += 1
        self._draw_counts()

    def write(self, msg, tag=None):
        msg = str(msg)
        self._count(msg, tag)
        self.lines.append((msg, tag))
        del self.lines[:-self.MAX_LINES]
        self._append(msg, tag)

    def _append(self, msg, tag):
        sb = self.box.verticalScrollBar()
        at_end = sb.value() >= sb.maximum() - 4
        fmt = QTextCharFormat()
        p = ST.pal()
        # A finished line is ordinary text; colour is kept for what matters.
        name = {"ok": "ok" if "Done" in msg or "complete" in msg else "ink",
                "err": "bad", "info": "info"}.get(tag, "ink")
        fmt.setForeground(QColor(p[name]))
        cur = QTextCursor(self.box.document())
        cur.movePosition(QTextCursor.End)
        if not self.box.document().isEmpty():
            cur.insertBlock()
        cur.insertText(msg, fmt)
        if at_end:                           # do not pull the view while reading
            sb.setValue(sb.maximum())

    def recolour(self):
        self.box.clear()
        for msg, tag in self.lines:
            self._append(msg, tag)
        self._draw_counts()


class Window(ToolPages, BulkPage, SmsPages, MessagingPage, AccessPage,
             RunBase, DeviceRuns, CommandRuns, MiscRuns, AssetAssignRuns,
             BulkOnboardRuns, TicketCommentRuns, SmsRuns, SmsUserRuns,
             MessagingRuns, AccessRuns, QMainWindow):
    _call = Signal(object, int)              # (function, delay) to the main thread

    def __init__(self):
        super().__init__()
        self._call.connect(self._later)
        messagebox.window = self
        self.commands = load_commands()
        self.token = None
        self.stop_flag = False
        self.is_admin_user = False
        self._busy = False
        self._logging_in = False
        self._clear_session()
        s = load_settings()
        self._theme = str(s.get("ui_theme", "dark")).lower()
        ST.set_theme(self._theme)
        ST.set_zoom(s.get("ui_scale", 1.0))
        self.setWindowTitle("FleetX Toolkit")
        self.setMinimumSize(820, 560)
        room = self.screen().availableGeometry().size()
        self.resize(QSize(1440, 900).boundedTo(room * 0.94))
        self._restyle()
        self._show_sms_front()

    def _clear_session(self):
        """Forget the pages of whoever was signed in."""
        self._msg_polling = False
        self._sms_authed = self._sms_is_admin = False
        self._sms_user = self._sms_store = None
        self._sms_standalone = False
        self.log_panel = self.split = self.stack = self.zoom_lbl = None
        self.nav, self._tool = {}, None
        self._groups, self._open_group = {}, None
        self.dry_run_var = self.auto_retry_var = None      # not used for SMS alone
        for name in ("cmd_pick", "p1_pick", "p2_pick", "_msg_sim_cb", "_sms_sim_cb",
                     "sms_token", "sms_table", "_msg_view", "_bo_rows", "dev_supplier",
                     "delay_var", "_matrix"):
            self.__dict__.pop(name, None)

    # ── thread hand-over: after() is what the run code calls ──

    def after(self, ms, fn=None):
        """Run fn on the interface thread, never inside this call. On that
        thread the timer comes back, for after_cancel()."""
        if threading.current_thread() is threading.main_thread():
            return self._timer(fn, int(ms))
        self._call.emit(fn, int(ms))

    def _later(self, fn, ms):
        if fn and ms <= 0:
            fn()                             # already on the interface thread, in order
        else:
            self._timer(fn, ms)

    def _timer(self, fn, ms):
        t = QTimer(self)
        t.setSingleShot(True)
        t.timeout.connect(lambda: (t.deleteLater(), fn and fn()))
        t.start(max(0, ms))
        return t

    @staticmethod
    def after_cancel(timer):
        try:
            timer.stop()
            timer.deleteLater()
        except RuntimeError:
            pass                             # it already ran

    # ── look ──

    def _restyle(self):
        QApplication.instance().setStyleSheet(ST.sheet())
        W.rescale()
        self._arrange()
        if hasattr(self, "_msg_view"):
            self._msg_render_thread()

    def _remember(self, **kw):
        try:
            s = load_settings()
            s.update(kw)
            save_settings(s)
        except Exception:
            pass

    def set_theme(self, name):
        self._theme = "dark" if name == "dark" else "classic"
        ST.set_theme(self._theme)
        self._restyle()
        if self.log_panel:
            self.log_panel.recolour()
        self._bo_recolour()
        self._sms_recolour()
        self._remember(ui_theme=self._theme)

    def _zoom_by(self, step):
        self._zoom_to(ST.zoom() + step)

    def _zoom_to(self, value):
        before = ST.zoom()
        if ST.set_zoom(value) != before:
            self._restyle()
            self._remember(ui_scale=ST.zoom())
        self._zoom_state()

    def _zoom_state(self):
        if self.zoom_lbl:
            z = ST.zoom()
            self.zoom_lbl.setText(f"{round(z * 100)}%")
            self.zoom_out.setEnabled(z > ST.ZOOM_MIN)
            self.zoom_in.setEnabled(z < ST.ZOOM_MAX)

    # ── the two sign in screens ──

    def _show_sms_front(self):
        """The app opens here. SMS has its own accounts and needs no FleetX token."""
        self._clear_session()
        self._sms_standalone = True
        self._front(self._sms_gate_card(), W.button("FleetX Tools", self._show_login))

    def _show_login(self, auto=True):
        self._clear_session()
        email, password = load_credentials()
        if not email:
            email = str(load_settings().get("last_email", "") or "")
        self.email_var = W.Var(email)
        self.pass_var = W.Var(password or "")
        self.remember_var = W.Var(bool(email))
        self.token_var = W.Var(load_bearer_token(email) if email else "")
        self.login_status = W.status()
        pw = W.line(self.pass_var, secret=True)
        pw.returnPressed.connect(self.do_login)
        c = W.card("", W.label("FleetX Tools", "h1"),
                   W.field("Email", W.line(self.email_var)), W.field("Password", pw),
                   W.Check("Remember me on this computer", self.remember_var),
                   W.button("Login", self.do_login, "main"),
                   W.button("Sign in with Google", self.do_google_login),
                   self.login_status.label,
                   W.field("Or paste a Bearer token", W.line(self.token_var, secret=True)),
                   W.button("Use Token", self.use_manual_token))
        W.scaled(c, lambda: c.setFixedWidth(ST.px(400)))
        self._front(c, W.button("Back to SMS / Messaging", self._show_sms_front))
        if auto and email and password:
            QTimer.singleShot(400, c, lambda: self.token is None and self.do_login())

    def _front(self, card, other):
        body = QWidget()
        body.setObjectName("pageBody")
        ver = W.label(f"FleetX Toolkit v{APP_VERSION}", "small")
        ver.setAlignment(Qt.AlignCenter)
        W.add(W.box(True, 14, (20, 20, 20, 20), body), None, W.row(None, card, None),
              W.row(None, other, None), ver, None)
        self._set_central(self._scroll(body))

    def _login_status_safe(self, text, fg="red"):
        self.after(0, lambda: self.login_status.config(text=text, foreground=fg))

    def _set_central(self, w):
        old = self.takeCentralWidget()
        self.setCentralWidget(w)
        if old:
            old.deleteLater()

    @staticmethod
    def _scroll(body, name="page"):
        a = QScrollArea()
        a.setObjectName(name)
        a.setWidgetResizable(True)
        a.setWidget(body)
        return a

    def _free_to_leave(self, title):
        if self._busy:
            messagebox.showwarning(title, "Finish or STOP the current run first.")
        return not self._busy

    def _logout(self):
        if not self._free_to_leave("Logout"):
            return
        if load_credentials()[0] and messagebox.askyesno(
                "Logout", "Also forget saved credentials on this computer?"):
            clear_credentials()
        self.token = None
        self._show_login(auto=False)         # logging out must not log straight back in

    # ── main window ──

    def _enter_main(self):
        """Signed in to FleetX. The access list was fetched during sign in."""
        self._clear_session()
        s = load_settings()
        self.delay_var = W.Var(str(s.get("delay_ms", DELAY_MS)))
        self.dry_run_var = W.Var(False)              # always starts off
        self.auto_retry_var = W.Var(bool(s.get("auto_retry", True)))
        allowed = allowed_tabs_for(state.user_email) if state.user_email else []
        self._build_shell(allowed, state.user_email or "manual token",
                          "Admin" if self.is_admin_user else "User",
                          W.button("Logout", self._logout, "link"))
        first = next((t for _, tools in GROUPS for t in tools
                      if t in allowed and t not in SMS_TOOLS), "No access")
        self._open(first)
        self._sms_try_auto_auth()

    def _sms_enter(self):
        """Signed in to SMS, from its own screen or from inside the toolkit."""
        if self._sms_standalone:
            self._build_shell([], self._sms_user, "SMS admin" if self._sms_is_admin else
                              "SMS user", W.button("Sign out", self._sms_signout, "link"))
        elif not self.stack:                 # left for another screen meanwhile
            self._sms_authed = False
            return
        self.nav["SMS Users"].setVisible(self._sms_is_admin)
        self._show_groups()
        if self._sms_standalone:
            self._open("SMS Command")
        elif self._tool in SMS_TOOLS:
            self._open(self._tool)
        self._sim_refresh_status()

    def _sms_ensure_token(self):
        if self._sms_authed:
            super()._sms_ensure_token()

    def _sms_signout(self):
        if not self._free_to_leave("Sign out"):
            return
        if self._sms_standalone:
            self._show_sms_front()
            return
        self._msg_polling = False
        self._sms_authed = self._sms_is_admin = False
        self._sms_user = None
        for i in reversed(range(self.stack.count())):
            page = self.stack.widget(i)
            if page.property("tool") in SMS_TOOLS + ("SMS sign in",):
                self.stack.removeWidget(page)
                page.deleteLater()
        for name in ("_msg_sim_cb", "_sms_sim_cb", "sms_token", "sms_table", "_msg_view"):
            self.__dict__.pop(name, None)
        self.nav["SMS Users"].hide()
        self._show_groups()
        self._open("SMS Command")

    def _build_shell(self, allowed, who, role, leave):
        self.log_panel = LogPanel(self._stop)
        self.stack = QStackedWidget()
        root = QWidget()
        lay = W.box(False, 0, parent=root)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.stack)
        self.split.addWidget(self.log_panel)
        self.split.setStretchFactor(0, 1)
        self.split.splitterMoved.connect(self._divider_moved)
        self._log_size = {True: 390, False: 230}     # at 100% zoom
        self.stack.setMinimumWidth(320)
        W.add(lay, self._sidebar(allowed, who, role, leave), self.split)
        lay.setStretchFactor(self.split, 1)
        self._set_central(root)
        self._sized = None
        self._zoom_state()
        self._arrange()
        QTimer.singleShot(0, self._arrange)
        self._find_update()

    def _nav_button(self, name):
        b = W.button(name, lambda: self._open(name), "nav")
        b.setCheckable(True)
        self.nav[name] = b
        return b

    def _sidebar(self, allowed, who, role, leave):
        side = QFrame()
        side.setObjectName("side")
        W.scaled(side, lambda: side.setFixedWidth(ST.px(232)))
        body = QWidget()
        body.setObjectName("sideBody")
        lay = W.box(True, 5, (12, 14, 12, 10), body)
        lay.addLayout(W.row(W.label("  FleetX Toolkit", "brand"),
                            W.label(f"v{APP_VERSION}", "small"), None, gap=8))
        for group, tools in GROUPS:
            # SMS has its own sign in, so everyone sees it, whatever the access list says
            show = [t for t in tools if (t in allowed and t not in SMS_TOOLS)
                    or t in SMS_TOOLS or (t == "User Access" and self.is_admin_user
                                          and not self._sms_standalone)]
            if not show:
                continue
            head = W.button("", lambda g=group: self._toggle_group(g), "group")
            tools_box = QWidget()
            W.add(W.box(True, 1, (12, 2, 0, 4), tools_box), *map(self._nav_button, show))
            self._groups[group] = (head, tools_box, show)
            W.add(lay, head, tools_box)
        self.nav["SMS Users"].hide()         # until an SMS admin signs in
        self._show_groups()
        lay.addStretch(1)

        foot = QFrame()
        foot.setObjectName("sideFoot")
        fl = W.box(True, 4, (12, 8, 12, 10), foot)
        self.update_btn = W.button("", self._update_clicked, "main")
        self.update_btn.hide()
        self.stop_btn = W.button("STOP current run", self._stop, "stop")
        self.stop_btn.hide()                 # shown when a run's log is not on screen
        W.add(fl, self.update_btn, self.stop_btn)
        self.zoom_out = W.button("A−", lambda: self._zoom_by(-ST.ZOOM_STEP), "mini", "Smaller text")
        self.zoom_in = W.button("A+", lambda: self._zoom_by(ST.ZOOM_STEP), "mini", "Larger text")
        self.zoom_lbl = level = W.label("100%", "small")
        level.setAlignment(Qt.AlignCenter)
        W.scaled(level, lambda: level.setFixedWidth(ST.px(38)))
        first = []
        if not self._sms_standalone:
            gear = self._nav_button("Settings")
            W.scaled(gear, lambda: gear.setMinimumWidth(ST.px(88)))   # room for bold
            first = [gear]
        fl.addLayout(W.row(*first, None, self.zoom_out, self.zoom_lbl, self.zoom_in, gap=4))
        name = W.label(who, "small", True)
        name.setToolTip(who)
        fl.addWidget(name)
        fl.addLayout(W.row(W.label(role, "small"), None, leave))
        sl = W.add(W.box(True, 0, parent=side), self._scroll(body), foot)
        sl.setStretch(0, 1)
        return side

    def _toggle_group(self, group):
        """A heading opens its own list and closes the others. The screen stays."""
        self._open_group = None if group == self._open_group else group
        self._show_groups()

    def _show_groups(self):
        for group, (head, tools_box, tools) in self._groups.items():
            is_open = group == self._open_group
            head.setText(f"{'▾' if is_open else '▸'}  {group}")
            head.setAccessibleName(f"{group}, {'open' if is_open else 'closed'}")
            head.setProperty("here", self._tool in tools)
            head.style().unpolish(head)
            head.style().polish(head)
            head.setVisible(any(not self.nav[t].isHidden() for t in tools))
            tools_box.setVisible(is_open)

    # ── pages: made when first opened, then kept ──

    def _make_page(self, name):
        return {
            "Device Add": self._page_device_add,
            "Vehicle-Device Map": self._page_vehicle_map,
            "SensorType": self._page_sensor_type,
            "Bulk Onboard": self._page_bulk_onboard,
            "SIM Inventory": self._page_sim_inventory,
            "SIM Update": self._page_sim_update,
            "Send Command": self._page_send_command,
            "Sequential 2-Phase": self._page_sequential,
            "Assets": self._page_assets,
            "Asset Assign/Attach": self._page_asset_assign,
            "Tickets": self._page_tickets,
            "Ticket Comments": self._page_ticket_comments,
            "SMS Command": self._page_sms,
            "Messaging": self._page_messaging,
            "SMS Users": self._page_sms_users,
            "User Access": self._page_user_access,
            "Settings": self._page_settings,
            "SMS sign in": self._page_sms_gate,
            "No access": self._page_no_access,
        }[name]()

    def _open(self, name):
        self._tool = name
        gate = name in SMS_TOOLS and not self._sms_authed
        page_name = "SMS sign in" if gate else name
        page = next((self.stack.widget(i) for i in range(self.stack.count())
                     if self.stack.widget(i).property("tool") == page_name), None)
        if page is None:
            page = self._make_page(page_name)
            page.setProperty("tool", page_name)
            self.stack.addWidget(page)
            if page_name in SMS_TOOLS:
                self._sim_apply_status()
        self.stack.setCurrentWidget(page)
        self.log_panel.setVisible(page_name not in NO_LOG)
        self._show_stop()
        for n, b in self.nav.items():
            b.setChecked(n == name)
        self._open_group = next((g for g, (_, _, tools) in self._groups.items()
                                 if name in tools), self._open_group)
        self._show_groups()

    def _page(self, title, text, *items):
        body = QWidget()
        body.setObjectName("pageBody")
        lay = W.box(True, 16, (28, 20, 28, 24), body)
        W.add(lay, W.add(W.box(True, 4), W.label(title, "h1"), W.label(text, "dim", True)),
              *items, None)
        return self._scroll(body)

    def _page_sms_gate(self):
        body = QWidget()
        body.setObjectName("pageBody")
        W.add(W.box(True, 14, (20, 20, 20, 20), body), None,
              W.row(None, self._sms_gate_card(), None), None)
        return self._scroll(body)

    def _page_no_access(self):
        return self._page("No tools yet", "You don't have access to any FleetX tools. Ask the "
                          "admin (saket.verma@fleetx.io) to grant you access.")

    # ── log panel: beside the form when both fit, under it when not ──

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._arrange()

    def _arrange(self):
        if not self.split:
            return
        wide = self.width() >= STACK_BELOW * ST.zoom()
        self.split.setHandleWidth(ST.px(5))
        self.log_panel.setMinimumSize(ST.px(280) if wide else 0,
                                      0 if wide else min(ST.px(150), 190))
        if self._sized == (wide, ST.zoom()):
            return                      # keep where the user dragged the divider
        self._sized = (wide, ST.zoom())
        self.split.setOrientation(Qt.Horizontal if wide else Qt.Vertical)
        log = ST.px(self._log_size[wide])
        room = (self.width() - ST.px(232)) if wide else self.height()
        self.split.setSizes([max(100, room - log), log])

    def _divider_moved(self, *_):
        """Remember the dragged size at 100%, so zoom scales it and back."""
        self._log_size[self._sized[0]] = self.split.sizes()[1] / ST.zoom()

    # ── update ──

    def _find_update(self):
        """Show the Update button when a newer version is published. SMS-only
        users never fetched the version note, so fetch it for them."""
        button = self.update_btn

        def show(found):
            try:
                self._update = found
                button.setText(f"Update to v{found[0]}")
                button.show()
            except RuntimeError:
                pass                         # signed out meanwhile

        def worker():
            try:
                if not get_remote_meta():
                    access_control.set_snapshot(load_access())
                found = check_update()
            except Exception:
                return
            if found:
                self.after(0, lambda: show(found))
        threading.Thread(target=worker, daemon=True).start()

    def _update_clicked(self):
        self._do_self_update(*self._update)
        if not self._busy or not getattr(sys, "frozen", False):
            return
        button, text = self.update_btn, self.update_btn.text()
        button.setText("Downloading update...")
        button.setEnabled(False)

        def check():                         # it only gets here again if it failed
            if self._busy:
                self.after(500, check)
            else:
                button.setText(text)
                button.setEnabled(True)
        self.after(500, check)

    # ── running ──

    def log(self, msg, tag=None):
        if threading.current_thread() is not threading.main_thread():
            self.after(0, lambda: self.log(msg, tag))
        elif self.log_panel:
            self.log_panel.write(msg, tag)

    def _show_stop(self):
        self.stop_btn.setVisible(self.log_panel.stop.isEnabled() and self.log_panel.isHidden())

    def _stop(self):
        if self._busy:
            self.stop_flag = True
            self.log_panel.set_running(True, "Stopping...")
            self.log("  ⏹ Stop requested — finishing current request...", "err")

    def _run_thread(self, fn, title="Run"):
        """One run at a time. RunBase does the locking and catches errors."""
        if self._busy:
            super()._run_thread(fn)          # shows the "Busy" message
            return
        panel = self.log_panel
        panel.reset(title)
        panel.set_running(True, "Running")

        def finish():
            panel.set_running(False, "Stopped" if self.stop_flag else "Finished")
            self._show_stop()

        def body():
            try:
                fn()
            except Exception as e:
                self.log(f"  ✗ Run aborted — unexpected error: {e!r}", "err")
            finally:
                self._busy = False
                self.after(0, finish)
        super()._run_thread(body)

    def closeEvent(self, e):
        if self._busy and not messagebox.askyesno(
                "Close", "A run is still going. Close the app and stop it?"):
            e.ignore()
            return
        self.stop_flag = True
        self._msg_polling = False
        e.accept()


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    w = Window()
    w.show()
    if "--self-test" in sys.argv:            # used by the release build on the finished exe
        QTimer.singleShot(1500, app.quit)
    return app.exec()
