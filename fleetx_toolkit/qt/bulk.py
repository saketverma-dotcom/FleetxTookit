"""Bulk Onboard: the form, the live grid and the check before a run."""
import threading

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QTableWidgetItem

from .. import logic as L
from ..config import ASSET_SUPPLIERS, DEVICE_SUPPLIERS
from . import style as ST
from . import widgets as W
from .tools import DEVICE_TYPES

HEADS = ["Device", "Vehicle", "Account"] + L.ONBOARD_STEPS


class BulkPage:

    def _page_bulk_onboard(self):
        self.bo_device_type = W.Var("LCD40AI-2CH")
        self.bo_device_supplier = W.Var("CLIENT")
        self.bo_ignore_sheet_type = W.Var(False)
        self.bo_asset_model = W.Var("LCD40AI-2CH")
        self.bo_asset_type = W.Var("CAMERA")
        self.bo_supplier = W.Var("CLIENT")
        self.bo_user = W.Var("14203")
        self.bo_step_delay = W.Var("600")
        self.bo_row_delay = W.Var("1000")
        self.bo_dry = W.Var(False)
        src, self.bo_src = self._source(
            "Onboarding rows", self._bo_sample,
            "Columns: deviceId, vehicleId, accountId, sim, serialNumber, deviceType. Names are "
            "matched loosely, so IMEI, Vehicle ID and Account also work. Extra columns are "
            "ignored.",
            "One row per line: deviceId, vehicleId, accountId, then sim, serialNumber and "
            "deviceType if you have them. Leave a place empty to skip it: "
            "imei, vehicleId, accountId, , , FMB920")

        self.bo_filter = W.Var("all")
        self.bo_filter.changed.connect(lambda _: self._bo_apply_filter())
        self.bo_counts = W.Status(W.label("0 rows", "dim"), hide_empty=False)
        self.bo_retry_btn = W.button("Retry failed", lambda: self._run_thread(
            self._bo_retry_failed, "Bulk Onboard retry"))
        self.bo_retry_btn.setEnabled(False)
        self.bo_table = W.table(HEADS, [140, 90, 80] + [126] * 5, rows=10,
                                name="Onboarding progress")
        self._bo_rows = []
        return self._page(
            "Bulk Onboard", "Runs five steps for each row, in order: device, asset, vehicle "
                            "map, asset to account, asset to vehicle. A failed step stops that "
                            "row only.",
            W.card("Rows", src,
                   W.label("The account ID is required on every row.", "dim", True)),
            W.card("Defaults, used when a row has no value of its own", W.fields(
                self._combo_field("Device type", self.bo_device_type, DEVICE_TYPES),
                self._combo_field("Device supplier", self.bo_device_supplier, DEVICE_SUPPLIERS),
                W.field("Asset model", W.line(self.bo_asset_model)),
                W.field("Asset type", W.line(self.bo_asset_type)),
                self._combo_field("Asset supplier", self.bo_supplier, ASSET_SUPPLIERS),
                W.field("Issued to user ID", W.line(self.bo_user)),
                W.field("Gap between steps (ms)", W.line(self.bo_step_delay)),
                W.field("Gap between rows (ms)", W.line(self.bo_row_delay))),
                W.Check("Ignore the sheet's device type and use the one above",
                        self.bo_ignore_sheet_type)),
            W.row(self._go("Run Bulk Onboard", self._run_bulk_onboard, "Bulk Onboard"),
                  W.Check("Dry run (validate only, no API calls)", self.bo_dry), None, gap=16),
            W.card("Progress",
                   W.row(W.segments(self.bo_filter, [("all", "All"), ("failed", "Failed"),
                                                     ("pending", "Pending")]),
                         None, W.button("Copy failed IDs", self._bo_copy_failed),
                         self.bo_retry_btn),
                   self.bo_counts.label, self.bo_table))

    # ── live grid: rows are made once per run, then only their cells change ──

    def _bo_grid_reset(self):
        t, rows = self.bo_table, [rec["row"] for rec in self._bo_rows]
        t.setUpdatesEnabled(False)
        t.setRowCount(0)
        t.setRowCount(len(rows))
        for n, r in enumerate(rows):
            cells = [r["device_id"], r["vehicle_id"], r["account_id"]]
            for col, v in enumerate(cells + ["Queued"] * len(L.ONBOARD_STEPS)):
                t.setItem(n, col, QTableWidgetItem(str(v)))
            self._bo_paint(n, "dim")
        t.setUpdatesEnabled(True)
        self._bo_update_counts()

    def _bo_paint(self, idx, tone=None):
        rec = self._bo_rows[idx]
        rec["tone"] = tone = tone or rec.get("tone", "dim")
        colour = QColor(ST.pal()[tone])
        for col in range(3, len(HEADS)):
            self.bo_table.item(idx, col).setForeground(colour)

    def _bo_recolour(self):
        for i in range(len(getattr(self, "_bo_rows", []))):
            self._bo_paint(i)

    def _bo_grid_update(self, idx):
        rec = self._bo_rows[idx]
        tone = "dim"
        for col, step in enumerate(L.ONBOARD_STEPS, 3):
            v = rec["statuses"].get(step)
            text = f"{v[0]} {v[1]}".strip() if v else ""
            item = self.bo_table.item(idx, col)
            if item.text() != text:
                item.setText(text)
                item.setToolTip(v[2] if v else "")
            state = v[0] if v else None
            if state in ("FAILED", "ERROR"):
                tone = "bad"
            elif state == "EXISTS" and tone != "bad":
                tone = "warn"
            elif state == "SUCCESS" and tone == "dim":
                tone = "ok"
        if tone != rec.get("tone"):
            self._bo_paint(idx, tone)
        self._bo_update_counts()

    def _bo_update_counts(self):
        total = len(self._bo_rows)
        bad = sum(1 for r in self._bo_rows if self._bo_row_failed(r))
        good = sum(1 for r in self._bo_rows if r["done"] and not self._bo_row_failed(r))
        left = max(0, total - good - bad)
        self.bo_counts.config(text=f"{good} ok, {bad} failed, {left} pending ({total} rows)")
        self.bo_retry_btn.setEnabled(bool(bad))
        if self.log_panel:
            self.log_panel.set_counts(good, bad, total)

    def _bo_apply_filter(self):
        want = self.bo_filter.get()
        for i, rec in enumerate(self._bo_rows):
            show = (want == "all" or (want == "failed" and self._bo_row_failed(rec))
                    or (want == "pending" and not rec["done"]))
            if self.bo_table.isRowHidden(i) == show:
                self.bo_table.setRowHidden(i, not show)

    def _bo_copy_failed(self):
        ids = [r["row"]["device_id"] for r in self._bo_rows if self._bo_row_failed(r)]
        if ids:
            QApplication.clipboard().setText("\n".join(str(i) for i in ids))
            self.log(f"Copied {len(ids)} failed device id(s) to the clipboard.", "info")

    # ── the check before a run ──

    def _bo_preflight(self, rows):
        """Called on the run's thread. Waits for the answer: True, "dry" or False."""
        if threading.current_thread() is threading.main_thread():
            return self._bo_ask(rows)
        answer, done = [False], threading.Event()

        def show():
            try:
                answer[0] = self._bo_ask(rows)
            finally:
                done.set()
        self.after(0, show)
        done.wait()
        return answer[0]

    def _bo_ask(self, rows):
        d = self._bo_defaults()
        s = L.preflight_summary(rows, d)
        dlg = W.Dialog(self, "Confirm Bulk Onboard", 560)

        def fact(name, text):
            w = W.label(text, wrap=False)
            w.setWordWrap(True)
            return W.add(W.box(True, 2), W.label(name, "dim"), w)

        def spread(counts):
            return ", ".join(f"{k} ({n})" for k, n in counts.items())
        preview = "\n".join(s["preview"]) + (f"\nand {s['more']} more" if s["more"] else "")
        W.add(dlg.body, W.label(f"Run Bulk Onboard on {s['count']} row(s)?", "h1"),
              W.label(f"{s['writes']} API writes, 5 steps per row.", "dim"),
              fact("Accounts", spread(s["accounts"])),
              fact("Device types", spread(s["device_types"])),
              fact("Suppliers", f"Device {d.get('deviceSupplier') or 'CLIENT'}, asset "
                                f"{d.get('assetSupplier')} / {d.get('assetType')}"),
              fact("First rows", preview))
        for _, text in s["warnings"]:
            w = W.label("⚠  " + text, "badText")
            w.setWordWrap(True)
            dlg.body.addWidget(w)
        ack = W.Var(not s["needs_ack"])
        choice = [False]

        def end(value):
            choice[0] = value
            dlg.accept()
        go = W.button(f"Run {s['count']} row(s)", lambda: end(True), "main")
        go.setEnabled(ack.get())
        ack.changed.connect(go.setEnabled)
        if s["needs_ack"]:
            dlg.body.addWidget(W.Check(
                "I checked the accounts: these devices belong to different customers", ack))
        cancel = W.button("Cancel", dlg.reject)
        dlg.buttons(cancel, W.button("Dry run", lambda: end("dry")), go)
        cancel.setDefault(True)             # Enter never starts the writes by accident
        cancel.setFocus(Qt.OtherFocusReason)
        dlg.exec()
        dlg.deleteLater()
        return choice[0]
