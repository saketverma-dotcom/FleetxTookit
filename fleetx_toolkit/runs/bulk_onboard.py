"""Five onboarding calls per row, in order.

The steps here are the ones v4.1.2 ran. Screens live in fleetx_toolkit/qt.
"""
import datetime
import time
import openpyxl
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from ..config import (API_BASE, ASSET_ATTACH_TYPE, ASSET_ATTACH_URL, ASSET_ACCOUNT_URL,
                      LOGS_DIR)
from ..api_client import api_headers
from ..http import session
from ..io_utils import load_excel_records
from .. import logic as L
from ..dialogs import filedialog, messagebox


class BulkOnboardRuns:

    def _bo_defaults(self):
        return {"ignoreSheetDeviceType": bool(self.bo_ignore_sheet_type.get()),
                "deviceType": self.bo_device_type.get(),
                "deviceSupplier": self.bo_device_supplier.get(),
                "assetModel": self.bo_asset_model.get(),
                "assetType": self.bo_asset_type.get(),
                "assetSupplier": self.bo_supplier.get(),
                "issuedToUserId": self.bo_user.get()}

    def _bo_delays(self):
        """(step_gap_seconds, row_gap_seconds) from the pacing fields."""
        def ms(var, default):
            try:
                v = int(float(var.get().strip() or default))
                return max(0, min(60000, v)) / 1000.0
            except Exception:
                return default / 1000.0
        return ms(self.bo_step_delay, 600), ms(self.bo_row_delay, 1000)

    def _bo_collect(self):
        defaults = self._bo_defaults()
        src = self.bo_src
        if src["mode"].get() == "excel":
            path = src["path"].get().strip()
            if not path:
                self._ui_error("Input", "Select an Excel file.")
                return None
            records = self._load_excel_safe(load_excel_records, path)
            if records is None:
                return None
            rows, errors = L.parse_onboard_records(records, defaults)
        else:
            rows, errors = L.parse_onboard_paste(src["paste"].get("1.0", "end"), defaults)

        for e in errors[:20]:
            self.log(f"  ⚠ {e}", "err")
        if len(errors) > 20:
            self.log(f"  ⚠ ...and {len(errors) - 20} more skipped rows.", "err")
        if not rows:
            self._ui_error("Input", "No valid rows to process."
                           + ("\n\n" + errors[0] if errors else ""))
            return None
        if errors and not self._ui_askyesno(
                "Skip invalid rows?",
                f"{len(errors)} row(s) will be skipped.\n"
                f"Continue with the {len(rows)} valid row(s)?"):
            return None
        return rows

    def _bo_row_failed(self, rec):
        return any(v[0] in ("FAILED", "ERROR") for v in rec["statuses"].values())

    def _bo_retry_failed(self):
        idxs = [i for i, r in enumerate(self._bo_rows) if self._bo_row_failed(r)]
        if not idxs:
            return
        self.log(f"── Retrying {len(idxs)} failed row(s) ──", "info")
        for i in idxs:
            self._bo_rows[i]["statuses"] = {}
            self._bo_rows[i]["done"] = False
            self.after(0, lambda i=i: self._bo_grid_update(i))
        self._bo_execute(idxs)

    def _bo_step_calls(self, row):
        """(step name, callable) for each step, in order."""
        hdr_json = api_headers(self.token, content_type="application/json")

        def device_add():
            return session.post(f"{API_BASE}/api/v1/devices/",
                                json=L.build_onboard_device(row, self._bo_defaults()),
                                headers=api_headers(self.token), timeout=30)

        def asset_add():
            return session.post(f"{API_BASE}/api/v1/assets",
                                json=L.build_onboard_asset(row, self._bo_defaults()),
                                headers=hdr_json, timeout=30)

        def vehicle_map():
            # multipart form, like the standalone mapping tab
            return session.post(
                f"{API_BASE}/api/v1/vehicles/device",
                files={"deviceId": (None, str(row["device_id"])),
                       "vehicleId": (None, str(row["vehicle_id"]))},
                headers={k: v for k, v in api_headers(self.token).items()
                         if k != "content-type"},
                timeout=30)

        def asset_account():
            params, body = L.build_account_assign(row)
            return session.put(ASSET_ACCOUNT_URL, params=params, json=body,
                               headers=hdr_json, timeout=30)

        def asset_vehicle():
            return session.post(ASSET_ATTACH_URL,
                                json=L.build_attach_body(row, ASSET_ATTACH_TYPE),
                                headers=hdr_json, timeout=30)

        return list(zip(L.ONBOARD_STEPS,
                        [device_add, asset_add, vehicle_map,
                         asset_account, asset_vehicle]))

    def _run_bulk_onboard(self):
        rows = self._bo_collect()
        if not rows:
            return

        if self.bo_dry.get():
            self._bo_dry_report(rows)
            return

        verdict = self._bo_preflight(rows)       # modal: True / "dry" / False
        if verdict == "dry":
            self._bo_dry_report(rows)
            return
        if not verdict:
            self.log("Cancelled before any write.", "info")
            return

        # v5.0: the rows are set here, not when the grid gets round to it. The
        # run could start first, on the rows of the run before.
        self._bo_rows = [{"row": r, "statuses": {}, "done": False} for r in rows]
        self.after(0, self._bo_grid_reset)
        self._bo_execute(list(range(len(rows))))

    def _bo_dry_report(self, rows):
        self.log(f"── DRY RUN — {len(rows)} row(s), no API calls ──", "info")
        for r in rows:
            self.log(f"  {r['device_id']} → vehicle {r['vehicle_id']}, "
                     f"account {r['account_id']}, type {r['device_type']}", "info")
        self.log("Dry run complete.", "ok")

    def _bo_execute(self, idxs):
        """Run the five steps for the given row indices, updating the grid in
        place. Used by both the initial run and Retry failed."""
        step_gap, row_gap = self._bo_delays()
        self.log(f"── Bulk Onboard: {len(idxs)} row(s) × 5 steps "
                 f"(step gap {step_gap:g}s, row gap {row_gap:g}s) ──", "info")
        for pos, idx in enumerate(idxs):
            if self.stop_flag:
                self.log("STOPPED by user.", "err")
                break
            if pos and row_gap:
                time.sleep(row_gap)
            rec = self._bo_rows[idx]
            row = rec["row"]
            halted = False
            self.log(f"[{pos+1}/{len(idxs)}] device {row['device_id']}", "info")
            for step_no, (name, call) in enumerate(self._bo_step_calls(row)):
                if halted:
                    rec["statuses"][name] = ("SKIPPED", "", "")
                    continue
                if step_no and step_gap:
                    time.sleep(step_gap)
                if self.stop_flag:
                    rec["statuses"][name] = ("SKIPPED", "", "stopped by user")
                    halted = True
                    continue
                try:
                    r = call()
                    ok = 200 <= r.status_code < 300
                    body = (r.text or "")[:300]
                    already = (r.status_code == 409
                               and name in ("Device Add", "Asset Add"))
                    if already:
                        rec["statuses"][name] = ("EXISTS", r.status_code, body)
                        self.log(f"    ⤼ {name} already exists (409) — continuing", "info")
                    else:
                        rec["statuses"][name] = (
                            "SUCCESS" if ok else "FAILED", r.status_code, body)
                        self.log(f"    {'✓' if ok else '✗'} {name} ({r.status_code})",
                                 "ok" if ok else "err")
                        if not ok:
                            halted = True
                            self.log("      ↳ stopping this row; remaining steps skipped",
                                     "err")
                            if body:
                                self.log(f"      ↳ {body[:160]}", "err")
                except Exception as e:
                    rec["statuses"][name] = ("ERROR", "", str(e)[:300])
                    self.log(f"    ✗ {name} — {e}", "err")
                    halted = True
                self.after(0, lambda i=idx: self._bo_grid_update(i))
            rec["done"] = True
            self.after(0, lambda i=idx: self._bo_grid_update(i))

        ok_rows = sum(1 for r in self._bo_rows
                      if r["done"] and not self._bo_row_failed(r))
        self.log(f"── Done: {ok_rows}/{len(self._bo_rows)} row(s) completed all 5 steps ──",
                 "ok" if ok_rows == len(self._bo_rows) else "err")
        self.after(0, self._bo_apply_filter)
        self._bo_save_log([(r["row"], r["statuses"],
                            r["done"] and not self._bo_row_failed(r))
                           for r in self._bo_rows])

    def _bo_save_log(self, results):
        if not results:
            return
        try:
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Bulk Onboard"
            headers = (["Device ID", "Asset ID", "Vehicle ID", "Account ID"]
                       + L.ONBOARD_STEPS + ["All Steps OK", "Timestamp"])
            ws.append(headers)
            for c in ws[1]:
                c.font = Font(bold=True)
            green = PatternFill("solid", fgColor="C6EFCE")
            red = PatternFill("solid", fgColor="FFC7CE")
            grey = PatternFill("solid", fgColor="E0E0E0")
            yellow = PatternFill("solid", fgColor="FFEB9C")
            ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            for row, statuses, done in results:
                line = [row["device_id"], row["asset_id"], row["vehicle_id"],
                        row["account_id"]]
                for s in L.ONBOARD_STEPS:
                    state, code, _ = statuses.get(s, ("", "", ""))
                    line.append(f"{state} {code}".strip())
                line += ["YES" if done else "NO", ts]
                ws.append(line)
                for i, s in enumerate(L.ONBOARD_STEPS, start=5):
                    cell = ws.cell(row=ws.max_row, column=i)
                    txt = str(cell.value or "")
                    cell.fill = (green if txt.startswith("SUCCESS")
                                 else yellow if txt.startswith("EXISTS")
                                 else grey if txt.startswith("SKIPPED")
                                 else red if txt else None) or cell.fill
            for i in range(1, len(headers) + 1):
                ws.column_dimensions[get_column_letter(i)].width = 18

            import os
            os.makedirs(LOGS_DIR, exist_ok=True)
            path = os.path.join(
                LOGS_DIR,
                f"bulk_onboard_{datetime.datetime.now():%Y%m%d_%H%M%S}.xlsx")
            wb.save(path)
            self.log(f"Result log saved: {path}", "ok")
        except Exception as e:
            self.log(f"Could not save result log: {e}", "err")

    def _bo_sample(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx", initialfile="bulk_onboard_sample.xlsx",
            filetypes=[("Excel", "*.xlsx")])
        if not path:
            return
        try:
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Input"
            ws.append(["deviceId", "vehicleId", "accountId", "sim",
                       "serialNumber", "deviceType"])
            ws.append(["862798051206510", 2793621, 17809, "8991000012345",
                       "SN123", "LCD40AI-2CH"])
            ws.append(["862798051206511", 2793622, 17809, "", "", ""])
            for c in ws[1]:
                c.font = Font(bold=True)
            for i in range(1, 7):
                ws.column_dimensions[get_column_letter(i)].width = 20
            wb.save(path)
            messagebox.showinfo(
                "Sample Excel",
                f"Saved:\n{path}\n\naccountId is required on every row. "
                f"A blank deviceType falls back to the tab default.")
        except Exception as e:
            self._ui_error("Sample Excel", f"Could not save:\n{e}")
