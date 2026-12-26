"""SMS sign in, SMS Command and SMS Users."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QApplication, QListWidget, QListWidgetItem,
                               QTableWidgetItem, QWidget)

from .. import device_status as DS
from .. import messaging as M
from .. import sms_auth as A
from ..config import (MESSAGING_SIM_NAMES, MESSAGING_SIMS, SEMYSMS_SIM_NAMES,
                      SEMYSMS_SIMS, sim_id_for_name, sim_name_for_id)
from ..storage import (load_gh_token, load_sms_login, load_sms_token, save_gh_token,
                       save_sms_token)
from . import style as ST
from . import widgets as W

HEADS = ["#", "Mobile", "SIM", "Sent", "Delivery status", "Updated"]


class SmsPages:

    # ── sign in ──

    def _sms_gate_card(self):
        email, password = load_sms_login()
        self._sms_email = W.Var(email)
        self._sms_pass = W.Var(password)
        self._sms_remember = W.Var(bool(email))
        self._sms_login_status = W.status()
        pw = W.line(self._sms_pass, secret=True)
        pw.returnPressed.connect(self._sms_do_login)
        c = W.card("", W.label("SMS / Messaging", "h1"),
                   W.field("Email", W.line(self._sms_email)), W.field("Password", pw),
                   W.Check("Remember me on this PC", self._sms_remember),
                   W.button("Login", self._sms_do_login, "main"),
                   self._sms_login_status.label,
                   W.label("Access is managed by the admin. Contact saket.verma@fleetx.io.",
                           "dim", True))
        W.scaled(c, lambda: c.setFixedWidth(ST.px(400)))
        return c

    def _sms_ensure_token(self):
        """Ask once for the SemySMS token when this PC has none."""
        if load_sms_token():
            return
        d = W.Dialog(self, "SemySMS token")
        token, msg = W.Var(""), W.status("badText")
        entry = W.line(token, secret=True)

        def save():
            t = token.get().strip()
            if not t:
                msg.config(text="Enter a token.")
            elif save_sms_token(t):
                if getattr(self, "sms_token", None):
                    self.sms_token.set(t)
                d.accept()
            else:
                msg.config(text="Could not store securely (keyring unavailable).")
        W.add(d.body, W.label("Enter your SemySMS API token", "h2"), entry,
              W.label("It is stored securely on this PC only, and asked for once.", "dim"),
              msg.label)
        ok = W.button("Save", save, "main")
        ok.setDefault(True)
        d.buttons(W.button("Later", d.reject), ok)
        entry.setFocus()
        d.exec()
        d.deleteLater()

    def _sms_who(self):
        """Who is signed in to SMS, and the way out. In the toolkit only: the
        SMS-only window already shows it in the sidebar."""
        if self._sms_standalone:
            return []
        who = W.label(f"SMS signed in as {self._sms_user}"
                      + (" (admin)" if self._sms_is_admin else ""), "dim")
        return [W.row(who, W.button("Sign out", self._sms_signout, "link"), None)]

    # ── SIM drop-downs: battery and online state, refreshed when opened ──

    def _sim_combo(self, var, names):
        c = W.Combo(var, names, name="SIM to send from")
        c.opened.connect(self._sim_refresh_status)
        return c

    def _sim_apply_status(self):
        for combo, var, mark, names, ids in (
                ("_msg_sim_cb", "msg_sim", "msg_sim_state", MESSAGING_SIM_NAMES, MESSAGING_SIMS),
                ("_sms_sim_cb", "sms_sim", "sms_sim_state", SEMYSMS_SIM_NAMES, SEMYSMS_SIMS)):
            box = getattr(self, combo, None)
            if box is None:
                continue
            by_name = {v: k for k, v in ids.items()}
            now = DS.label_to_name(getattr(self, var).get())
            box.config(values=[DS.format_sim_label(n, DS.device_status.get(by_name.get(n)))
                               for n in names])
            st = DS.device_status.get(sim_id_for_name(now))
            getattr(self, var).set(DS.format_sim_label(now, st))
            text = ""
            if st and st.get("online") is False:
                text = "● OFFLINE"
            elif st and st.get("for_sending") is False:
                text = "● SENDING OFF"
            getattr(self, mark).config(text=text, fg="bad")

    # ── SMS Command ──

    def _page_sms(self):
        self.sms_token = W.Var(self._current_sms_token())
        self.sms_token_status = W.status()
        self.sms_sim = W.Var(SEMYSMS_SIM_NAMES[0])
        self._sms_sim_cb = self._sim_combo(self.sms_sim, SEMYSMS_SIM_NAMES)
        self._sms_sim_cb.activated.connect(lambda _: self._sim_apply_status())
        self.sms_sim_state = W.status("badText")
        self.sms_mode = W.Var("paste")
        self.sms_numbers = W.TextVar("")
        self.sms_msg = W.TextVar("")
        self.sms_path = W.Var("")
        self.sms_cc = W.Var("")
        self.sms_delay = W.Var("5")
        self.sms_track = W.Var(True)
        self.sms_track_timeout = W.Var("2")
        self.sms_track_poll = W.Var("10")

        people, chars = W.label("0 recipients", "dim"), W.label("0 chars, 0 SMS", "dim")

        def count(_=None):
            n = len([x for x in self.sms_numbers.plain().splitlines() if x.strip()])
            people.setText(f"{n} recipient" + ("" if n == 1 else "s"))
            c, seg = M.sms_segments(self.sms_msg.plain())
            chars.setText(f"{c} chars, {seg} SMS")
        self.sms_numbers.changed.connect(count)
        self.sms_msg.changed.connect(count)
        numbers = W.text_area(self.sms_numbers, 6, mono=True)
        numbers.setAccessibleName("Numbers")
        message = W.text_area(self.sms_msg, 4)
        message.setAccessibleName("Message")
        paste = W.card("", W.add(W.box(True, 6), W.row(W.label("Numbers, one per line", "lab"),
                                                       None, people), numbers),
                       W.add(W.box(True, 6), W.row(W.label("Message", "lab"), None, chars),
                             message))
        excel = W.card("", W.label("Excel file", "lab"),
                       self._file_row(self.sms_path, W.button(
                           "Sample Excel", lambda: self._download_sample(
                               "sms", "sms_sample.xlsx"))),
                       W.label("Columns: Mobile, Message, SIM Name. A blank SIM Name uses the "
                               "SIM chosen above.", "dim", True))

        def mode(v):
            paste.setVisible(v == "paste")
            excel.setVisible(v == "excel")
        self.sms_mode.changed.connect(mode)
        excel.hide()

        self.sms_table = W.table(HEADS, [48, 140, 130, 60, 160, 90], rows=8, stretch=4,
                                 name="Delivery status")
        self._sms_table_rows = {}
        self.sms_summary = W.status()
        report = W.card("Delivery status", self.sms_table, self.sms_summary.label)
        self.sms_track.changed.connect(report.setVisible)
        timing = QWidget()
        W.add(W.box(True, 0, parent=timing), W.fields(
            W.field("Give up after (minutes)", W.line(self.sms_track_timeout)),
            W.field("Check every (seconds)", W.line(self.sms_track_poll))))
        return self._page(
            "SMS Command", "Send SMS from the shared SIMs and follow their delivery.",
            *self._sms_who(),
            W.card("Send from", W.field("SIM", self._sms_sim_cb), self.sms_sim_state.label,
                   W.field("SemySMS token", W.line(self.sms_token, secret=True),
                           "Stored securely on this PC."),
                   W.row(W.button("Save token", self._save_sms_token), None),
                   self.sms_token_status.label),
            W.segments(self.sms_mode, [("paste", "Same message, many numbers"),
                                       ("excel", "Excel: a message per row")]),
            paste, excel,
            W.card("Options", W.fields(
                W.field("Delay between SMS (seconds)", W.line(self.sms_delay),
                        "Used for SMS instead of the delay in Settings."),
                W.field("Country code to add", W.line(self.sms_cc),
                        "Blank sends each number as it is.")),
                W.Check("Track delivery status", self.sms_track), timing,
                W.label("A message still pending when tracking gives up is logged as Pending.",
                        "dim", True)),
            W.row(self._go("Send SMS", self._run_sms, "Send SMS"), None), report)

    def _sms_log(self, msg, tag=None):
        self.log(msg, tag)

    def _sms_reset_table(self):
        self.sms_table.setRowCount(0)
        self._sms_table_rows = {}
        self.sms_summary.config(text="")

    def _sms_row_upsert(self, rec):
        """Add or change one row; the table is never rebuilt."""
        t = self.sms_table
        r = self._sms_table_rows.get(rec["n"])
        new = r is None
        if new:
            r = self._sms_table_rows[rec["n"]] = t.rowCount()
            t.insertRow(r)
        vals = (rec["n"], rec["phone"], sim_name_for_id(rec["sim_id"]) or rec["sim_id"],
                "✓" if rec["sent_ok"] else "✗",
                M.STATUS_LABEL.get(rec["status"], rec["status"]), rec.get("updated", ""))
        for c, v in enumerate(vals):
            if new:
                t.setItem(r, c, QTableWidgetItem(str(v)))
            elif t.item(r, c).text() != str(v):
                t.item(r, c).setText(str(v))
        tone = ("ok" if rec["status"] == M.SENT_DELIVERED else
                "bad" if rec["status"] in (M.SENT_FAILED, M.SENT_CANCELLED) else "warn")
        t.item(r, 4).setData(Qt.UserRole, tone)
        t.item(r, 4).setForeground(QColor(ST.pal()[tone]))
        if new:
            t.scrollToItem(t.item(r, 0))

    def _sms_recolour(self):
        t = getattr(self, "sms_table", None)
        for r in range(t.rowCount() if t else 0):
            t.item(r, 4).setForeground(QColor(ST.pal()[t.item(r, 4).data(Qt.UserRole)]))

    # ── SMS Users (SMS admins) ──

    def _page_sms_users(self):
        self._sms_gh = W.Var(load_gh_token())
        self._sms_new_email = W.Var("")
        self._sms_new_pw = W.Var("")
        self._sms_new_admin = W.Var(False)
        self._sms_admin_status = W.status()
        self._sms_user_list = QListWidget()
        self._sms_user_list.setAccessibleName("SMS users")
        lst = self._sms_user_list
        W.scaled(lst, lambda: lst.setFixedHeight(ST.px(250)))

        def save_token():
            save_gh_token(self._sms_gh.get().strip())
            self._sms_admin_status.config(text="Token saved.", foreground="green")
        page = self._page(
            "SMS Users", "Who can sign in to SMS Command and Messaging.",
            *self._sms_who(), self._sms_admin_status.label,
            W.card("Users", lst,
                   W.row(W.button("Reset password", self._sms_admin_reset),
                         W.button("Delete user", self._sms_admin_delete),
                         W.button("Refresh", self._sms_admin_refresh), None),
                   W.label("To reset, type the new password below, then choose the user and "
                           "Reset password.", "dim", True)),
            W.card("Add or update a user", W.fields(
                W.field("Email", W.line(self._sms_new_email)),
                W.field("Password", W.line(self._sms_new_pw))),
                W.row(W.button("Generate password", lambda: self._sms_new_pw.set(
                    A.generate_password())), W.Check("Admin", self._sms_new_admin), None, gap=16),
                W.row(W.button("Save user", self._sms_admin_save_user, "main"), None)),
            W.card("GitHub token", W.field("Token with gist scope", W.line(
                self._sms_gh, secret=True), "Stored securely on this PC."),
                W.row(W.button("Save token", save_token), None)))
        self._sms_admin_refresh()
        return page

    def _sms_admin_refresh(self):
        lst = self._sms_user_list
        lst.clear()
        for email, rec in sorted((self._sms_store or {}).get("users", {}).items()):
            text = email + ("  (admin)" if rec.get("admin") else "")
            if A.is_legacy_hash(rec.get("pw")):
                text += "  (old password format, reset advised)"
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, email)
            lst.addItem(item)

    def _sms_admin_selected_email(self):
        item = self._sms_user_list.currentItem()
        return item.data(Qt.UserRole) if item and item.isSelected() else None

    def _sms_show_credentials_once(self, email, password):
        d = W.Dialog(self, "New credentials")
        text = f"Email:    {email}\nPassword: {password}"
        shown = W.label(text)
        shown.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        copied = W.status("okText")

        def copy():
            QApplication.clipboard().setText(text)
            copied.config(text="Copied to clipboard.")
        W.add(d.body, W.label("Share these with the user now", "h2"),
              W.label("The password cannot be shown again.", "dim"), shown, copied.label)
        d.buttons(W.button("Copy", copy), W.button("Done", d.accept, "main"))
        d.exec()
        d.deleteLater()
