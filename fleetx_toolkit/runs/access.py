"""User Access: rules kept in the Gist.

The steps here are the ones v4.1.2 ran. Screens live in fleetx_toolkit/qt.
"""
import threading
from .. import access_control
from ..access_control import push_access_to_gist
from ..config import ACCESS_URL, ADMIN_EMAILS, ALLOWED_DOMAIN, CONTROLLABLE_TABS
from ..storage import load_gh_token, save_gh_token
from ..dialogs import messagebox


class AccessRuns:

    def _save_gh_token(self):
        tok = self.gh_token_var.get().strip()
        if not tok:
            self.access_status.config(text="Token is empty.", foreground="red")
            return
        if save_gh_token(tok):
            self.access_status.config(
                text="GitHub token saved in Windows Credential Manager.", foreground="green")
        else:
            self.access_status.config(
                text="Could not store token securely (keyring unavailable) — "
                     "it will be used for this session only.", foreground="red")

    def _open_gist_editor(self):
        import webbrowser
        webbrowser.open(ACCESS_URL.split("/raw/")[0])

    def _collect_grid(self):
        """Read checkboxes back into self.access_rules."""
        result = {}
        for (email, tabname), var in self.grid_checks.items():
            result.setdefault(email, [])
            if var.get():
                result[email].append(tabname)
        # keep users that exist but have zero tabs
        for email in self.access_rules:
            result.setdefault(email, [])
        # preserve canonical tab order
        for email in result:
            result[email] = [t for t in CONTROLLABLE_TABS if t in result[email]]
        return result

    def _add_access_user(self):
        email = self.new_user_var.get().strip().lower()
        if not email:
            return
        if not email.endswith(ALLOWED_DOMAIN):
            messagebox.showerror("User Access", f"Only {ALLOWED_DOMAIN} emails are allowed.")
            return
        if email in ADMIN_EMAILS:
            messagebox.showinfo("User Access", "That email is already an admin (full access).")
            return
        # Merge current checkbox state, then add the new user
        self.access_rules = self._collect_grid()
        if email in self.access_rules:
            messagebox.showinfo("User Access", "That user already exists in the grid.")
            return
        self.access_rules[email] = []
        self.new_user_var.set("")
        self._build_grid()
        self.access_status.config(
            text=f"Added {email}. Tick tabs, then SAVE to push to Gist.", foreground="blue")

    def _remove_access_user(self, email):
        if not messagebox.askyesno("Remove", f"Remove {email} from access?"):
            return
        self.access_rules = self._collect_grid()
        self.access_rules.pop(email, None)
        self._build_grid()
        self.access_status.config(text=f"Removed {email}. SAVE to push to Gist.", foreground="blue")

    def _save_access_to_gist(self):
        gh_token = self.gh_token_var.get().strip() or load_gh_token()
        if not gh_token:
            messagebox.showerror("Save", "Paste a GitHub token (gist scope) and click 'Save token' first.")
            return
        final = self._collect_grid()
        # v5.0: saved off the interface thread
        self.access_status.config(text="Saving...", foreground="black")
        self._access_busy(True)

        def worker():
            try:
                ok, msg = push_access_to_gist(final, gh_token)
            except Exception as e:
                ok, msg = False, f"Save failed: {e}"

            def finish():
                self._access_busy(False)
                if ok:
                    self.access_rules = final
                    access_control.set_snapshot(final)
                    self.access_status.config(
                        text="✓ " + msg + " Users get it on next login.",
                        foreground="green")
                    self.log(f"  Access saved to Gist: {len(final)} user(s)", "info")
                else:
                    self.access_status.config(text="✗ " + msg, foreground="red")
                    self.log(f"  Gist save failed: {msg}", "err")
            self.after(0, finish)
        threading.Thread(target=worker, daemon=True).start()
