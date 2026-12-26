"""SMS sign in and SMS user management.

The steps here are the ones v4.1.2 ran. Screens live in fleetx_toolkit/qt.
"""
import threading
from .. import sms_auth as A
from ..storage import load_gh_token, save_sms_login, clear_sms_login
from ..dialogs import messagebox


class SmsUserRuns:

    def _sms_try_auto_auth(self):
        """Skip the second login when the user has already proved their identity
        via the FleetX Bearer login AND is authorised for SMS by either route:

          • "SMS Command" or "Messaging" ticked for them in User Access (Admin), or
          • their email is in the admin-managed SMS user list.

        Anyone else still sees the SMS login screen. Admin rights inside the SMS
        panel come only from the SMS list (admin: true) or ADMIN_EMAILS — a tab
        grant alone never confers user management.
        """
        import threading as _t
        from .. import state as _state
        from ..access_control import allowed_tabs_for
        from ..config import ADMIN_EMAILS
        email = getattr(_state, "user_email", None)
        if not email or self._sms_authed:
            return

        # Route 1: FleetX tab grant (checked locally from the access snapshot)
        try:
            granted = allowed_tabs_for(email) or []
        except Exception:
            granted = []
        by_tab_grant = ("SMS Command" in granted) or ("Messaging" in granted)

        def worker():
            store = A.load_store()
            def finish():
                if not store:
                    return
                by_list = A.user_exists(store, email)
                if not (by_tab_grant or by_list):
                    return                    # not authorised -> normal login
                self._sms_store = store
                self._sms_authed = True
                # admin only via the SMS list flag or a global admin email
                self._sms_is_admin = (A.user_is_admin(store, email)
                                      or A.normalize_email(email) in
                                      {e.lower() for e in ADMIN_EMAILS})
                self._sms_user = A.normalize_email(email)
                self._sms_enter()
                self._sms_ensure_token()
            self.after(0, finish)
        _t.Thread(target=worker, daemon=True).start()

    def _sms_do_login(self):
        email = self._sms_email.get().strip()
        pw = self._sms_pass.get()
        if not email or not pw:
            self._sms_login_status.config(text="Enter email and password.")
            return
        self._sms_login_status.config(text="Checking…", foreground="black")

        def worker():
            store = A.load_store()
            def finish():
                if store is None:
                    self._sms_login_status.config(
                        text="Could not reach the user list. Check your connection.",
                        foreground="red")
                    return
                ok, is_admin, why = A.check_login(store, email, pw)
                if not ok:
                    self._sms_login_status.config(text=why, foreground="red")
                    return
                self._sms_store = store
                self._sms_authed = True
                self._sms_is_admin = is_admin
                self._sms_user = A.normalize_email(email)
                if self._sms_remember.get():
                    save_sms_login(self._sms_user, pw)
                else:
                    clear_sms_login()
                self._sms_pass.set("")
                self._sms_enter()
                self._sms_ensure_token()   # prompt once if no local token yet
            self.after(0, finish)
        threading.Thread(target=worker, daemon=True).start()

    def _sms_admin_push(self, new_store, ok_msg, on_success=None):
        tok = self._sms_gh.get().strip() or load_gh_token()
        if not tok:
            self._sms_admin_status.config(
                text="Enter and save a GitHub token first.", foreground="red")
            return
        def worker():
            ok, msg = A.push_store(new_store, tok)
            def finish():
                if ok:
                    self._sms_store = new_store
                    self._sms_admin_status.config(text=ok_msg, foreground="green")
                    self._sms_admin_refresh()
                    if on_success:
                        on_success()
                else:
                    self._sms_admin_status.config(text=msg, foreground="red")
            self.after(0, finish)
        threading.Thread(target=worker, daemon=True).start()

    def _sms_admin_save_user(self):
        email = self._sms_new_email.get().strip()
        pw = self._sms_new_pw.get()
        if not email or not pw:
            self._sms_admin_status.config(text="Email and password required.", foreground="red")
            return
        new = A.apply_user_change(self._sms_store, "set", email, password=pw,
                                  admin=self._sms_new_admin.get())
        shown_email, shown_pw = A.normalize_email(email), pw
        self._sms_new_email.set(""); self._sms_new_pw.set(""); self._sms_new_admin.set(False)
        self._sms_admin_push(new, f"Saved {shown_email}.",
                             on_success=lambda: self._sms_show_credentials_once(
                                 shown_email, shown_pw))

    def _sms_admin_reset(self):
        email = self._sms_admin_selected_email()
        if not email:
            return
        pw = self._sms_new_pw.get()
        if not pw:
            self._sms_admin_status.config(
                text="Type the new password in the Password field, then Reset.",
                foreground="red")
            return
        new = A.apply_user_change(self._sms_store, "set", email, password=pw)
        self._sms_new_pw.set("")
        self._sms_admin_push(new, f"Password reset for {email}.",
                             on_success=lambda: self._sms_show_credentials_once(email, pw))

    def _sms_admin_delete(self):
        email = self._sms_admin_selected_email()
        if not email:
            return
        if email == self._sms_user:
            self._sms_admin_status.config(text="You can't delete yourself.", foreground="red")
            return
        if not messagebox.askyesno("Delete user", f"Remove {email}?"):
            return
        new = A.apply_user_change(self._sms_store, "delete", email)
        self._sms_admin_push(new, f"Deleted {email}.")
