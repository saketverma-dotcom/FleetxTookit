"""Assign assets to accounts and attach them to vehicles.

The steps here are the ones v4.1.2 ran. Screens live in fleetx_toolkit/qt.
"""
import openpyxl
from ..config import ASSET_ACCOUNT_URL, ASSET_ATTACH_TYPE, ASSET_ATTACH_URL
from ..api_client import api_headers
from ..http import session
from ..io_utils import load_excel_records
from .. import logic as L
from ..dialogs import filedialog, messagebox


class AssetAssignRuns:

    def _aa_collect(self, src, default_account, paste_parser, record_parser):
        """Returns parsed rows, or None if the user should fix something first."""
        if src["mode"].get() == "excel":
            path = src["path"].get().strip()
            if not path:
                self._ui_error("Input", "Select an Excel file.")
                return None
            records = self._load_excel_safe(load_excel_records, path)
            if records is None:
                return None
            rows, errors = record_parser(records, default_account)
        else:
            rows, errors = paste_parser(src["paste"].get("1.0", "end"), default_account)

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

    def _run_asset_account(self):
        rows = self._aa_collect(self.aa_src, self.aa_account.get(),
                                L.parse_account_paste, L.parse_account_records)
        if not rows:
            return

        def fn(row):
            params, body = L.build_account_assign(row)
            r = session.put(ASSET_ACCOUNT_URL, params=params, json=body,
                            headers=api_headers(self.token,
                                                content_type="application/json"),
                            timeout=30)
            return (row["asset_id"], row["account_id"]), r
        self._loop(rows, "Assign Asset to Account", fn, ["Asset ID", "Account ID"])

    def _run_asset_attach(self):
        rows = self._aa_collect(self.at_src, self.at_account.get(),
                                L.parse_attach_paste, L.parse_attach_records)
        if not rows:
            return

        def fn(row):
            body = L.build_attach_body(row, ASSET_ATTACH_TYPE)
            r = session.post(ASSET_ATTACH_URL, json=body,
                             headers=api_headers(self.token,
                                                 content_type="application/json"),
                             timeout=30)
            return (row["asset_id"], row["vehicle_id"], row["account_id"],
                    ASSET_ATTACH_TYPE), r
        self._loop(rows, "Attach Asset to Vehicle", fn,
                   ["Asset ID", "Vehicle ID", "Account ID", "Type"])

    def _aa_sample(self, headers, example_rows, default_name):
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx", initialfile=default_name,
            filetypes=[("Excel", "*.xlsx")])
        if not path:
            return
        try:
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Input"
            ws.append(headers)
            for row in example_rows:
                ws.append(row)
            for i in range(1, len(headers) + 1):
                ws.column_dimensions[chr(64 + i)].width = 20
            wb.save(path)
            messagebox.showinfo("Sample Excel", f"Saved:\n{path}")
        except Exception as e:
            self._ui_error("Sample Excel", f"Could not save:\n{e}")

    def _aa_sample_account(self):
        self._aa_sample(["assetId", "accountId"],
                        [["862798051206510", 17265],
                         ["862798051206511", ""]],
                        "assign_to_account_sample.xlsx")

    def _aa_sample_attach(self):
        self._aa_sample(["assetId", "vehicleId", "accountId"],
                        [["862798051206510", 2793621, 17809],
                         ["862798051206511", 2793622, ""]],
                        "attach_to_vehicle_sample.xlsx")
