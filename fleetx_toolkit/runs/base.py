"""Sign in, the request loop, input reading, settings and self-update.

The steps here are the ones v4.1.2 ran. Screens live in fleetx_toolkit/qt.
"""
import datetime
import os
import sys
import threading
import time
import requests
from ..http import session
from .. import access_control, state
from ..access_control import is_admin, is_authorized, load_access
from ..config import (API_BASE, APP_VERSION, CLIENT_ID, DELAY_MS, LOGIN_URL, LOGS_DIR,
                      load_settings, save_settings)
from ..io_utils import load_excel_column, parse_pasted_ids, save_result_log
from ..storage import clear_credentials, save_credentials, save_bearer_token
from ..updater import apply_update_and_restart, download_update
from ..logic import RETRY_BACKOFFS, retry_wait
from ..dialogs import filedialog, messagebox


class RunBase:

    def do_login(self):
        # APPROVED FIX: network I/O used to run on the main thread — a hung
        # connection froze the whole window for up to 30s. Now threaded.
        if getattr(self, "_logging_in", False):
            return
        email = self.email_var.get().strip()
        password = self.pass_var.get()
        if not email or not password:
            self.login_status.config(text="Enter email and password.")
            return
        remember = self.remember_var.get()          # read Tk vars on main thread
        self._logging_in = True
        self.login_status.config(text="Logging in...", foreground="black")
        threading.Thread(target=self._login_worker,
                         args=(email, password, remember), daemon=True).start()

    def _login_worker(self, email, password, remember):
        """Network-only: login POST + access fetch. UI updates go via after()."""
        login_headers = {
            "accept": "application/json, text/plain, */*",
            "accept-language": "en",
            "cache-control": "no-cache",
            "clientid": CLIENT_ID,
            "dnt": "1",
            "origin": API_BASE,
            "pragma": "no-cache",
            "referer": f"{API_BASE}/users/login",
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36",
        }
        fields = {"username": (None, email), "password": (None, password),
                  "grant_type": (None, "password")}

        resp = None
        last_err = ""
        try:
            resp = session.post(LOGIN_URL, files=fields, headers=login_headers,
                                 timeout=30, allow_redirects=True)
        except Exception as e:
            last_err = str(e)

        try:
            body = {}
            if resp is not None:
                try:
                    body = resp.json()
                except Exception:
                    body = {}
            # token may be nested under data/result
            def _find_token(d):
                if not isinstance(d, dict):
                    return None
                for k in ("access_token", "token", "value", "accessToken", "authToken", "jwt"):
                    if d.get(k):
                        return d[k]
                for sub in ("data", "result", "payload"):
                    if isinstance(d.get(sub), dict):
                        t = _find_token(d[sub])
                        if t:
                            return t
                return None
            token = _find_token(body)

            if resp is None:
                self._logging_in = False
                self._login_status_safe(f"Login error (network): {last_err}. "
                                        "Paste token manually below.")
                return

            if resp.status_code == 200 and token:
                snapshot = load_access()             # network fetch, still off-thread
                def finish():
                    self._logging_in = False
                    access_control.set_snapshot(snapshot)
                    if not is_authorized(email):
                        self.login_status.config(
                            text="Access denied: this email is not authorized for this tool.\n"
                                 "Contact saket.verma@fleetx.io for access.",
                            foreground="red")
                        return
                    self.token = token
                    state.user_email = email
                    self.is_admin_user = is_admin(email)
                    # v3.13.2: always remember the email + Bearer token so the
                    # next launch can pre-fill them. The "Remember me" tick
                    # governs the PASSWORD only.
                    try:
                        s = load_settings(); s["last_email"] = email; save_settings(s)
                    except Exception:
                        pass
                    save_bearer_token(email, token)
                    if remember:
                        save_credentials(email, password)
                    else:
                        clear_credentials()
                    self._enter_main()
                self.after(0, finish)
            else:
                detail = ""
                if isinstance(body, dict):
                    detail = body.get("error_description") or body.get("message") or body.get("error") or ""
                if not detail:
                    detail = (resp.text or "")[:150]
                final_url = resp.url
                self._logging_in = False
                self._login_status_safe(
                    f"Login failed (HTTP {resp.status_code}) at {final_url}\n{detail}")
        except Exception as e:
            self._logging_in = False
            self._login_status_safe(f"Login error: {e}. Paste token manually.")

    def do_google_login(self):
        # Capture the Google ID token via a local One-Tap page, exchange it at
        # FleetX for a Bearer token, then reuse the normal login finish path.
        if getattr(self, "_logging_in", False):
            return
        self._logging_in = True
        self.login_status.config(
            text="Opening Google sign-in in your browser…", foreground="black")
        threading.Thread(target=self._google_worker, daemon=True).start()

    def _google_worker(self):
        from .. import google_auth as ga
        id_token, err = ga.capture_google_token()
        if err or not id_token:
            self._logging_in = False
            self._login_status_safe(err or "Google sign-in was cancelled.")
            return
        claims = ga.decode_id_token(id_token)
        ok, reason = ga.validate_claims(claims)
        if not ok:
            self._logging_in = False
            self._login_status_safe(reason)
            return
        email = ga.google_email(claims)
        self._login_status_safe("Exchanging sign-in with FleetX…", "black")
        bearer, xerr = ga.exchange_google_token(id_token)
        if not bearer:
            self._logging_in = False
            self._login_status_safe(
                (xerr or "FleetX login failed.") + " You can paste a token manually below.")
            return
        snapshot = load_access()

        def finish():
            self._logging_in = False
            access_control.set_snapshot(snapshot)
            if not is_authorized(email):
                self.login_status.config(
                    text="Access denied: this email is not authorized for this tool.\n"
                         "Contact saket.verma@fleetx.io for access.",
                    foreground="red")
                return
            self.token = bearer
            state.user_email = email
            self.is_admin_user = is_admin(email)
            try:
                s = load_settings(); s["last_email"] = email; save_settings(s)
            except Exception:
                pass
            save_bearer_token(email, bearer)
            self._enter_main()
        self.after(0, finish)

    def use_manual_token(self):
        tok = self.token_var.get().strip().replace("Bearer ", "")
        if not tok:
            self.login_status.config(text="Token is empty.", foreground="red")
            return
        email = self.email_var.get().strip()
        if not email:
            self.login_status.config(text="Enter your fleetx email above to use a manual token.",
                                     foreground="red")
            return
        # v5.0: the access list is fetched off the interface thread
        if getattr(self, "_logging_in", False):
            return
        self._logging_in = True
        self.login_status.config(text="Checking access...", foreground="black")

        def worker():
            snapshot = load_access()

            def finish():
                self._logging_in = False
                access_control.set_snapshot(snapshot)
                if not is_authorized(email):
                    self.login_status.config(
                        text="Access denied: this email is not authorized for this tool.",
                        foreground="red")
                    return
                self.token = tok
                state.user_email = email
                self.is_admin_user = is_admin(email)
                # v3.13: remember email + token locally for next launch
                save_bearer_token(email, tok)
                try:
                    s = load_settings(); s["last_email"] = email; save_settings(s)
                except Exception:
                    pass
                self._enter_main()
            self.after(0, finish)
        threading.Thread(target=worker, daemon=True).start()

    def _sim_refresh_status(self, force=False):
        """Kick off a cached, background refresh of SemySMS device status.
        Never blocks: the dropdown keeps working with the last known values,
        and the labels update when the fetch returns."""
        from .. import device_status as DS
        token = self._current_sms_token()
        if not token:
            return
        DS.device_status.refresh_async(
            token, on_done=lambda data: self.after(0, self._sim_apply_status),
            force=force)
        # paint whatever we already have, immediately
        self._sim_apply_status()

    def _current_sms_token(self):
        """SemySMS token — stored LOCALLY per user in Windows Credential Manager
        (DPAPI). Never comes from the Gist. Entered once after login."""
        from ..storage import load_sms_token
        return load_sms_token()

    def _do_self_update(self, latest, url, sha):
        """Download off the main thread, verify, then swap + relaunch."""
        if not getattr(sys, "frozen", False):
            messagebox.showinfo("Update", "Auto-update only runs from the built exe.\n"
                                          f"Dev mode: pull v{latest} from the repo instead.")
            return
        if getattr(self, "_busy", False):
            messagebox.showwarning("Update", "Finish or STOP the current run first.")
            return
        if not messagebox.askyesno("Update",
                f"Update FleetX Toolkit v{APP_VERSION} → v{latest}?\n\n"
                "The app will restart automatically."):
            return
        self._busy = True   # block bulk runs while updating
        self.log(f"\n⬆ Downloading v{latest}...", "info")
        def worker():
            last = [0]
            def prog(done, total):
                if done - last[0] >= 2 * 1048576 or done == total:   # every ~2 MB
                    last[0] = done
                    self.log(f"    {done // 1048576} / {total // 1048576} MB", "info")
            new_path, err = download_update(url, sha, prog)
            if err:
                self._busy = False
                self.log(f"  ✗ Update failed: {err}", "err")
                self._ui_error("Update", err)
                return
            self.log("  ✓ Verified. Restarting...", "info")
            def _swap():
                res = apply_update_and_restart(new_path)
                # Only returns when the swap was refused (file missing/quarantined)
                if isinstance(res, tuple) and not res[0]:
                    messagebox.showerror("Update", res[1])
            self.after(500, _swap)
        threading.Thread(target=worker, daemon=True).start()

    def _ui_error(self, title, msg):
        if threading.current_thread() is threading.main_thread():
            messagebox.showerror(title, msg)
        else:
            self.after(0, lambda: messagebox.showerror(title, msg))

    def _ui_askyesno(self, title, msg):
        if threading.current_thread() is threading.main_thread():
            return messagebox.askyesno(title, msg)
        result = {"v": False}
        done = threading.Event()
        def show():
            result["v"] = messagebox.askyesno(title, msg)
            done.set()
        self.after(0, show)
        done.wait()
        return result["v"]

    def _get_ids(self, src):
        if src["mode"].get() == "excel":
            path = src["path"].get().strip()
            if not path:
                self._ui_error("Input", "Select an Excel file.")
                return None
            vals = self._load_excel_safe(load_excel_column, path)
            if vals is None:
                return None
            return self._dedupe(vals)
        ids = parse_pasted_ids(src["paste"].get("1.0", "end"))
        if not ids:
            self._ui_error("Input", "Paste at least one ID.")
            return None
        return self._dedupe(ids)

    def _load_excel_safe(self, loader, path):
        """FIX-3: bad/locked/.xls files used to kill the worker thread silently."""
        try:
            return loader(path)
        except Exception as e:
            self.log(f"  ✗ Could not read Excel '{path}': {e!r}", "err")
            self._ui_error("Excel",
                f"Could not read the Excel file:\n{e}\n\n"
                "• Close the file if it's open in Excel\n"
                "• Only .xlsx is supported (not .xls)")
            return None

    def _dedupe(self, ids):
        seen, out = set(), []
        for x in ids:
            if x not in seen:
                seen.add(x)
                out.append(x)
        removed = len(ids) - len(out)
        if removed:
            self.log(f"  ℹ Removed {removed} duplicate ID(s) — {len(out)} unique remain.", "info")
        return out

    def _run_thread(self, fn):
        # FIX-2: one run at a time; any uncaught error in a worker is logged
        # instead of killing the thread silently.
        if getattr(self, "_busy", False):
            messagebox.showwarning("Busy",
                "A run is already in progress.\nPress STOP or wait for it to finish.")
            return
        self._busy = True
        self.stop_flag = False
        def _wrapper():
            try:
                fn()
            except Exception as e:
                self.log(f"  ✗ Run aborted — unexpected error: {e!r}", "err")
            finally:
                self._busy = False
        threading.Thread(target=_wrapper, daemon=True).start()

    def _current_delay(self):
        # A tab can set self._delay_override (seconds) to use its own gap for
        # one run instead of the shared Settings delay; cleared when None.
        ov = getattr(self, "_delay_override", None)
        if ov is not None:
            try:
                return max(0.0, float(ov))
            except Exception:
                pass
        try:
            return max(0.2, float(self.delay_var.get()) / 1000)
        except Exception:
            return DELAY_MS / 1000

    def _do_one(self, item, fn, columns):
        """Execute one request with 429 + network-error backoff. Returns (result_dict, http_status)."""
        attempt = 0
        while True:
            try:
                fields, r = fn(item)
                wait = retry_wait(attempt)
                if r.status_code == 429 and wait is not None:
                    attempt += 1
                    self.log(f"      429 rate-limited — waiting {wait}s "
                             f"(retry {attempt}/{len(RETRY_BACKOFFS)})...", "err")
                    time.sleep(wait)
                    continue
                ok = 200 <= r.status_code < 300
                return ({"fields": fields, "status": r.status_code,
                         "body": r.text[:250],
                         "ts": f"{datetime.datetime.now():%H:%M:%S}"},
                        r.status_code, fields, ok)
            except (requests.exceptions.ConnectionError,
                    requests.exceptions.Timeout) as e:
                # APPROVED FIX: transient network drop — back off and retry
                # instead of failing the rest of the list at full speed.
                wait = retry_wait(attempt)
                if wait is not None and not self.stop_flag:
                    attempt += 1
                    self.log(f"      ⚡ network error — waiting {wait}s "
                             f"(retry {attempt}/{len(RETRY_BACKOFFS)}): {type(e).__name__}", "err")
                    for _ in range(wait):          # STOP-interruptible wait
                        if self.stop_flag:
                            break
                        time.sleep(1)
                    continue
                fields = (str(item)[:40],) + ("",) * (len(columns) - 1)
                return ({"fields": fields, "status": 0, "body": str(e),
                         "ts": f"{datetime.datetime.now():%H:%M:%S}"},
                        0, fields, False)
            except Exception as e:
                fields = (str(item)[:40],) + ("",) * (len(columns) - 1)
                return ({"fields": fields, "status": 0, "body": str(e),
                         "ts": f"{datetime.datetime.now():%H:%M:%S}"},
                        0, fields, False)

    def _loop(self, items, label, fn, columns, save=True):
        """Request loop with: dry-run, 429 backoff, 401 halt, progress/ETA,
        one automatic retry pass over failures.
        Returns (results, halted). save=False lets callers combine multiple
        phases into one result log (used by Sequential 2-Phase)."""
        # ── Dry run: preview only, zero API calls ──
        if getattr(self, "dry_run_var", None) and self.dry_run_var.get():
            self.log(f"\n══ [DRY RUN] {label} — {len(items)} items — NO requests sent ══", "info")
            for i, item in enumerate(items[:50], 1):
                self.log(f"  [DRY {i}/{len(items)}] would process: {str(item)[:60]}")
            if len(items) > 50:
                self.log(f"  ... and {len(items) - 50} more.", "info")
            self.log("  Dry run complete. Untick 'Dry run' in Settings to execute.", "info")
            return [], False

        self.log(f"\n══ {label} — {len(items)} items ══", "info")
        results = []
        failed_items = []
        start = time.time()
        halted = False

        for i, item in enumerate(items, 1):
            if self.stop_flag:
                break
            res, status, fields, ok = self._do_one(item, fn, columns)
            results.append(res)
            self.log(f"  [{i}/{len(items)}] {fields[0]} → HTTP {status}",
                     "ok" if ok else "err")
            if not ok:
                failed_items.append(item)

            # Token expiry: halt instead of burning through the whole list
            if status == 401:
                self.log("\n  ⛔ HTTP 401 — token expired/invalid. HALTING run. "
                         "Logout and login again, then use 'retry failed' output.", "err")
                halted = True
                break

            # Progress + ETA every 10 items
            if i % 10 == 0 and i < len(items):
                elapsed = time.time() - start
                per_item = elapsed / i
                remaining = per_item * (len(items) - i)
                eta = datetime.datetime.now() + datetime.timedelta(seconds=remaining)
                self.log(f"      ▸ {i}/{len(items)} ({i*100//len(items)}%) — "
                         f"ETA {eta:%H:%M:%S} (~{int(remaining//60)}m {int(remaining%60)}s left)",
                         "info")
            time.sleep(self._current_delay())

        # ── One automatic retry pass over failures (skip if halted/stopped) ──
        if (failed_items and not halted and not self.stop_flag
                and getattr(self, "auto_retry_var", None) and self.auto_retry_var.get()):
            self.log(f"\n  ↻ Auto-retrying {len(failed_items)} failed item(s) once...", "info")
            time.sleep(3)
            still_failed = []
            for j, item in enumerate(failed_items, 1):
                if self.stop_flag:
                    break
                res, status, fields, ok = self._do_one(item, fn, columns)
                res["fields"] = tuple(list(res["fields"])) if ok else res["fields"]
                results.append({**res, "body": "[RETRY] " + res["body"]})
                self.log(f"  [retry {j}/{len(failed_items)}] {fields[0]} → HTTP {status}",
                         "ok" if ok else "err")
                if not ok:
                    still_failed.append(item)
                time.sleep(self._current_delay())
            failed_items = still_failed

        # Surface remaining failures as a paste-ready list for a manual re-run
        if failed_items:
            self.log(f"\n  ✗ {len(failed_items)} item(s) still failed. "
                     "Paste-ready list (copy from here to re-run just these):", "err")
            self.log("\n".join(str(x) for x in failed_items))

        if save:
            save_result_log(results, columns, label, self.log)
        return results, halted

    def _save_settings_ui(self):
        try:
            d = int(self.delay_var.get())
            if d < 200:
                raise ValueError
        except ValueError:
            self.settings_status.config(text="Delay must be a number ≥ 200 ms.", foreground="red")
            return
        # Merge: this file also holds the zoom level, theme and last email.
        s = load_settings()
        s.update(delay_ms=d, auto_retry=bool(self.auto_retry_var.get()))
        save_settings(s)
        self.settings_status.config(text="Settings saved.", foreground="green")

    def _download_sample(self, kind, default_name):
        """Save a formatted sample .xlsx for the given tab kind."""
        from ..sms import write_sample
        path = filedialog.asksaveasfilename(
            title="Save sample Excel", defaultextension=".xlsx",
            initialfile=default_name,
            filetypes=[("Excel", "*.xlsx")])
        if not path:
            return
        try:
            write_sample(kind, path)
            self.log(f"  ✓ Sample template saved → {path}", "info")
            messagebox.showinfo("Sample saved",
                f"Template saved to:\n{path}\n\nFill it in and select it as your Excel input.")
        except Exception as e:
            self._ui_error("Sample", f"Could not write sample: {e}")

    def _open_logs(self):
        os.makedirs(LOGS_DIR, exist_ok=True)
        try:
            os.startfile(LOGS_DIR)            # Windows
        except AttributeError:
            import subprocess
            subprocess.Popen(["xdg-open", LOGS_DIR])
