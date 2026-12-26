"""Inbox polling, replies and delivery status.

The steps here are the ones v4.1.2 ran. Screens live in fleetx_toolkit/qt.
"""
import threading
from ..http import session
from ..config import sim_id_for_name
from .. import messaging as M
from .. import device_status as DS
from .. import tones as TH


class MessagingRuns:

    def _msg_apply_filter(self):
        self._msg_mark_activity()
        self._msg_query = self.msg_search.get()
        self._msg_force_redraw()
        self._msg_refresh_conv_list()

    def _msg_switch_sim(self):
        self._msg_mark_activity()
        self._msg_device_id = sim_id_for_name(self.msg_sim.get())
        self._msg_threads = {}
        self._msg_last_id = 0
        self._msg_active_phone = None
        self._msg_pending_status = {}
        self._msg_unread = set()
        self._msg_force_redraw()
        self._msg_refresh_conv_list()
        self._msg_render_thread()
        if self._msg_polling:
            self.msg_status.config(text=f"Watching {DS.label_to_name(self.msg_sim.get())}…", fg="green")

    def _msg_toggle(self):
        if self._msg_polling:
            self._msg_polling = False
            self.msg_toggle_btn.config(text="▶ Start")
            self.msg_status.config(text="Stopped", fg="gray")
            return
        if not self._current_sms_token():
            if True:
                self._ui_error("Messaging",
                    "No SemySMS token. Save it in the SMS Command tab first.")
                return
        self._msg_polling = True
        self._msg_idle_cycles = 0
        self._msg_fail_streak = 0
        self.msg_toggle_btn.config(text="⏸ Stop")
        self.msg_status.config(text=f"Watching {DS.label_to_name(self.msg_sim.get())}…", fg="green")
        self._msg_mark_activity()
        self._msg_schedule_idle_check()
        threading.Thread(target=self._msg_poll_loop, daemon=True).start()

    MSG_IDLE_TIMEOUT = 120        # seconds

    def _msg_mark_activity(self):
        import time as _t
        self._msg_last_activity = _t.monotonic()

    def _msg_schedule_idle_check(self):
        # single recurring 5s check while polling; cancels itself when stopped
        if getattr(self, "_msg_idle_job", None):
            try:
                self.after_cancel(self._msg_idle_job)
            except Exception:
                pass
            self._msg_idle_job = None
        if not self._msg_polling:
            return
        import time as _t
        idle = _t.monotonic() - getattr(self, "_msg_last_activity", _t.monotonic())
        if idle >= self.MSG_IDLE_TIMEOUT:
            self._msg_polling = False
            self.msg_toggle_btn.config(text="▶ Start")
            self.msg_status.config(
                text="Auto-stopped (idle 2 min) — press Start to resume", fg=TH.c("warn", "#e65100"))
            return
        self._msg_idle_job = self.after(5000, self._msg_schedule_idle_check)

    def _msg_poll_loop(self):
        token = self._current_sms_token()
        while self._msg_polling:
            device = self._msg_device_id
            url, params = M.build_inbox_request(token, device, since_id=self._msg_last_id)
            try:
                r = session.get(url, params=params, timeout=30)
                msgs = M.parse_inbox(r.json())
                # recovered — clear any previous warning
                self._msg_fail_streak = 0
                self.after(0, self._msg_clear_error)
            except Exception as e:
                msgs = []
                self._msg_fail_streak = getattr(self, "_msg_fail_streak", 0) + 1
                # A single slow response is normal; only warn if it persists.
                if self._msg_fail_streak >= 2:
                    self.after(0, lambda e=e, n=self._msg_fail_streak:
                               self._msg_show_error(e, n))
            # ignore results if the user switched SIM mid-request
            fresh_count = 0
            if device == self._msg_device_id and msgs:
                fresh = M.new_since(msgs, self._msg_last_id)
                self._msg_last_id = M.max_id(msgs, self._msg_last_id)
                fresh_count = len(fresh)
                if fresh:
                    self.after(0, lambda f=fresh: self._msg_ingest(f))
            # poll delivery status for still-pending sent messages
            if device == self._msg_device_id and self._msg_pending_status:
                ids = list(self._msg_pending_status.keys())
                ourl, oparams = M.build_outbox_request(token, device, ids)
                try:
                    ro = session.get(ourl, params=oparams, timeout=30)
                    statuses = M.parse_outbox_status(ro.json())
                except Exception:
                    statuses = {}
                if statuses:
                    self.after(0, lambda s=statuses: self._msg_apply_status(s))

            # Adaptive backoff: stay fast (7s) while a conversation is live,
            # stretch to 15s/30s when nothing is arriving. Cuts idle API load.
            if fresh_count:
                self._msg_idle_cycles = 0
            else:
                self._msg_idle_cycles = getattr(self, "_msg_idle_cycles", 0) + 1
            wait_s = M.next_poll_interval(self._msg_idle_cycles)
            for _ in range(int(wait_s * 2)):
                if not self._msg_polling:
                    break
                threading.Event().wait(0.5)

    def _msg_show_error(self, exc, streak):
        """Amber warning with a plain-language cause; polling keeps running."""
        msg = M.friendly_error(exc)
        if streak >= 5:
            msg += f" ({streak} failed attempts)"
        self.msg_status.config(text=msg, fg=TH.c("warn", "#e65100"))

    def _msg_clear_error(self):
        """Back to normal once a poll succeeds — the old code left a red error
        on screen forever, so users couldn't tell it had recovered."""
        if self._msg_polling:
            self.msg_status.config(text=f"Watching {DS.label_to_name(self.msg_sim.get())}…", fg="green")

    def _msg_ingest(self, fresh):
        M.add_messages(self._msg_threads, fresh, "in")
        for m in fresh:
            ph = m.get("phone", "").strip()
            if ph and ph != self._msg_active_phone:
                self._msg_unread.add(ph)
        self._msg_refresh_conv_list()
        if self._msg_active_phone in self._msg_threads:
            self._msg_render_thread()

    def _msg_apply_status(self, statuses):
        """Update outgoing message status from an outbox poll; stop tracking
        ones that reached a terminal state (delivered/failed/cancelled)."""
        changed = False
        for phone, msgs in self._msg_threads.items():
            for msg in msgs:
                if msg.get("dir") == "out" and msg.get("id") in statuses:
                    new = statuses[msg["id"]]
                    if msg.get("status") != new:
                        msg["status"] = new
                        changed = True
                    if new in M.TERMINAL_STATUSES:
                        self._msg_pending_status.pop(msg["id"], None)
        if changed and self._msg_active_phone:
            self._msg_render_thread()

    @staticmethod
    def _msg_short_time(date_str):
        """'2026-01-09 13:05:12.657' -> '13:05'. Best-effort, blank if unknown."""
        s = str(date_str or "").strip()
        if " " in s:
            clock = s.split(" ", 1)[1]
            parts = clock.split(":")
            if len(parts) >= 2:
                return f"{parts[0]}:{parts[1]}"
        return ""

    def _msg_send_reply(self):
        self._msg_mark_activity()
        phone = self._msg_active_phone
        if not phone:
            self._ui_error("Messaging", "Open a conversation first.")
            return
        text = self.msg_reply.get().strip()
        if not text:
            return
        token = self._current_sms_token()
        device = self._msg_device_id
        self.msg_reply.set("")

        # SPEED (v3.12): show the message immediately as Pending instead of
        # waiting for the network round-trip. A local ref links it to the API
        # response so we can fill in the real id/status when it arrives.
        import datetime as _dt
        now = f"{_dt.datetime.now():%Y-%m-%d %H:%M:%S}"
        self._msg_local_seq = getattr(self, "_msg_local_seq", 0) + 1
        local_ref = f"local-{self._msg_local_seq}"
        M.add_messages(self._msg_threads,
                       [{"id": 0, "ref": local_ref, "phone": phone, "msg": text,
                         "date": now, "status": M.SENT_PENDING}], "out")
        self._msg_render_thread()
        self._msg_force_redraw()
        self._msg_refresh_conv_list()

        def worker():
            url, data = M.build_reply_request(token, device, phone, text)
            ok, sms_id = False, 0
            try:
                r = session.post(url, data=data, timeout=30)
                body = r.json() or {}
                ok = str(body.get("code")) == "0"
                sms_id = int(body.get("id") or 0)
            except Exception:
                ok = False

            def finish():
                # find the optimistic entry and update it in place
                for msg in self._msg_threads.get(phone, []):
                    if msg.get("ref") == local_ref:
                        msg["id"] = sms_id
                        msg["status"] = M.SENT_SENT if ok else M.SENT_FAILED
                        break
                if ok and sms_id:
                    self._msg_pending_status[sms_id] = phone
                self._msg_render_thread()
                if not ok:
                    self.msg_status.config(text="Reply may have failed (check SemySMS).",
                                           fg="red")
            self.after(0, finish)
        threading.Thread(target=worker, daemon=True).start()
