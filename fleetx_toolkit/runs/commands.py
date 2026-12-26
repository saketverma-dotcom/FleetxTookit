"""Send Command and Sequential 2-Phase.

The steps here are the ones v4.1.2 ran. Screens live in fleetx_toolkit/qt.
"""
import time
from ..http import session
from .. import state
from ..api_client import api_headers
from ..config import APP_BASE, MOBILE_PARAM, TOKEN_PARAM
from ..io_utils import save_result_log


class CommandRuns:

    def _cmd_display_list(self):
        return [f"{c['name']}  [{c['id'][:8]}…]  ({c['deviceType']}, {c['style']})"
                for c in self.commands]

    def _selected_command(self, combo):
        idx = combo.current()
        if idx < 0 or idx >= len(self.commands):
            return None
        return self.commands[idx]

    def _run_send_command(self):
        cmd = self._selected_command(self.cmd_pick)
        if not cmd:
            self.log("Pick a command from the list.", "err"); return
        imeis = self._get_ids(self.cmd_src)
        if not imeis: return
        warn = "\n⚠ THIS IS A FIRMWARE UPDATE." if "FOTA" in cmd["name"].upper() else ""
        if not self._ui_askyesno("Confirm",
                f"Send '{cmd['name']}' to {len(imeis)} devices?{warn}\n\nThis cannot be undone."):
            return

        def fn(imei):
            r = self._send_cmd_request(imei, cmd)
            return (imei, cmd["name"]), r
        self._loop(imeis, f"Command {cmd['name']}", fn, ["IMEI", "Command"])

    def _send_cmd_request(self, imei, cmd):
        if cmd["style"] == "form":
            data = {"token": TOKEN_PARAM, "mobile": MOBILE_PARAM,
                    "type": "DYNAMIC_COMMAND_SETTING_TRIGGER",
                    "deviceid": imei, "mergedDeviceId": imei, "actualDeviceId": imei,
                    "userEmail": state.user_email or "toolkit@fleetx.io",
                    "commandId": cmd["id"], "commandName": cmd["name"],
                    "deviceType": cmd["deviceType"]}
            return session.post(f"{APP_BASE}/trigger/sendcommands", data=data,
                                 headers=api_headers(self.token, form=True), timeout=30)
        payload = {"commandId": cmd["id"], "commandName": cmd["name"], "imei": imei,
                   "token": TOKEN_PARAM, "mobile": MOBILE_PARAM,
                   "deviceType": cmd["deviceType"],
                   "userEmail": state.user_email or "toolkit@fleetx.io"}
        return session.post(f"{APP_BASE}/trigger/sendcommands", json=payload,
                             headers=api_headers(self.token), timeout=30)

    def _run_seq(self):
        c1 = self._selected_command(self.p1_pick)
        c2 = self._selected_command(self.p2_pick)
        if not c1 or not c2:
            self.log("Pick both phase commands.", "err"); return
        imeis = self._get_ids(self.seq_src)
        if not imeis: return
        if not self._ui_askyesno("Confirm",
                f"Phase 1: {c1['name']}\nPhase 2: {c2['name']}\nDevices: {len(imeis)}\n\nProceed?"):
            return
        # FIX-5: non-numeric gap used to raise ValueError and kill the thread
        try:
            gap = int(float(self.gap_var.get().strip() or 20))
            if gap < 0:
                raise ValueError
        except ValueError:
            self.log(f"  ✗ Invalid gap '{self.gap_var.get()}' — must be seconds ≥ 0.", "err")
            self._ui_error("Sequential", "Gap must be a number of seconds (e.g. 20).")
            return
        # APPROVED FIX: both phases now go through _loop — Sequential 2-Phase
        # gets dry-run, 429 + network backoff, 401 halt, Settings delay, and
        # the auto-retry pass, same as every other tab. One combined log file.
        all_results = []
        for phase, cmd in [(1, c1), (2, c2)]:
            def fn(imei, _cmd=cmd, _p=phase):
                r = self._send_cmd_request(imei, _cmd)
                return (imei, f"Phase {_p}", _cmd["name"]), r
            res, halted = self._loop(imeis, f"Phase {phase}: {cmd['name']}", fn,
                                     ["IMEI", "Phase", "Command"], save=False)
            all_results.extend(res)
            if halted or self.stop_flag:
                break
            if phase == 1:
                self.log(f"  Waiting {gap}s before Phase 2...", "info")
                for _ in range(gap):               # STOP-interruptible
                    if self.stop_flag:
                        break
                    time.sleep(1)
        if all_results:
            save_result_log(all_results, ["IMEI", "Phase", "Command"],
                            "Sequential Commands", self.log)
