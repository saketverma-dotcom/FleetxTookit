"""Screens for devices, SIMs, commands, assets, tickets and settings.

Each page sets the inputs its run method in fleetx_toolkit/runs reads, under
the same names as before.
"""
import datetime

from PySide6.QtWidgets import QListWidget, QSizePolicy, QWidget

from .. import logic as L
from ..config import (APP_VERSION, ASSET_ATTACH_TYPE, ASSET_KINDS, ASSET_SUPPLIERS,
                      ASSIGNEE_DIRECTORY, DEVICE_SUPPLIERS, LOGS_DIR, SENSOR_PRESETS, SIM_PROVIDERS)
from ..dialogs import filedialog, messagebox
from ..io_utils import parse_curl_command, parse_pasted_ids
from ..storage import save_commands
from . import widgets as W

DEVICE_TYPES = ["LCD40AI-2CH", "LCD40", "LCD603", "FMB920", "Cello-CANiQ 2G K-Line"]


class ToolPages:

    # ── shared pieces ──

    def _browse_into(self, var, pattern="*.xlsx"):
        def pick():
            path = filedialog.askopenfilename(filetypes=[("Excel", pattern)])
            if path:                        # Cancel keeps the file already chosen
                var.set(path)
        return pick

    def _file_row(self, var, *more, pattern="*.xlsx"):
        path = W.line(var, "Choose an .xlsx file")
        path.setAccessibleName("Excel file")
        return W.row(path, W.button("Browse...", self._browse_into(var, pattern)),
                     *more, gap=8)

    def _source(self, noun, sample=None, hint="", paste_hint="", rows=6):
        """Paste or Excel. Returns (layout, the dict the run code reads)."""
        src = {"mode": W.Var("paste"), "path": W.Var(""), "paste": W.TextVar("")}
        count = W.label("0 lines", "dim")

        def recount(_=None):
            n = len(parse_pasted_ids(src["paste"].get()))
            count.setText(f"{n} line" + ("" if n == 1 else "s"))
        src["paste"].changed.connect(recount)
        text = W.text_area(src["paste"], rows, mono=True)
        text.setAccessibleName(noun)
        paste, excel = QWidget(), QWidget()
        paste.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        W.add(W.box(True, 6, parent=paste),
              W.row(W.label(noun, "lab"), None, count), text)
        extra = [W.button("Sample Excel", sample)] if sample else []
        W.add(W.box(True, 6, parent=excel), W.label("Excel file", "lab"),
              self._file_row(src["path"], *extra, pattern="*.xlsx *.xls"))
        hints = {"paste": paste_hint or "One per line.",
                 "excel": hint or f"The first column is read as the {noun}."}
        help_line = W.label(hints["paste"], "dim", True)

        def mode(v):
            paste.setVisible(v == "paste")
            excel.setVisible(v == "excel")
            help_line.setText(hints[v])
        src["mode"].changed.connect(mode)
        excel.hide()
        lay = W.add(W.box(True, 12), W.segments(
            src["mode"], [("paste", "Paste"), ("excel", "Excel file")]), paste, excel, help_line)
        return lay, src

    def _go(self, text, fn, title):
        return W.button(text, lambda: self._run_thread(fn, title), "main")

    def _combo_field(self, text, var, values, hint=""):
        return W.field(text, W.Combo(var, values, editable=True), hint)

    # ── devices ──

    def _page_device_add(self):
        self.reg_path = W.Var("")
        self.cam_type = W.Var("LCD40AI-2CH")
        self.dev_supplier = W.Var("CLIENT")
        src, self.cam_src = self._source("IMEIs")
        return self._page(
            "Device Add", "Register devices from Excel, or add cameras by IMEI only.",
            W.card("Defaults", W.fields(
                self._combo_field("Device supplier", self.dev_supplier, DEVICE_SUPPLIERS,
                                  "Used by both ways of adding. A device_supplier column "
                                  "in Excel wins over this."))),
            W.card("Register with SIM and serial number",
                   self._file_row(self.reg_path, W.button(
                       "Sample Excel", lambda: self._download_sample(
                           "device_add", "device_add_sample.xlsx"))),
                   W.label("Columns: id, device_type, sim, serial_number.", "dim", True),
                   W.row(self._go("Register", self._run_register, "Device register"), None)),
            W.card("Camera quick add, no SIM",
                   W.fields(self._combo_field("Device type", self.cam_type, DEVICE_TYPES)),
                   src,
                   W.row(self._go("Add Devices", self._run_camera_add, "Camera add"),
                         W.label("The IMEI is also used as the device ID.", "dim"), None, gap=14)))

    def _page_vehicle_map(self):
        src, self.map_src = self._source(
            "Device and vehicle pairs", lambda: self._download_sample(
                "vehicle_map", "vehicle_map_sample.xlsx"),
            "Columns: device_id, vehicle_id.", "One pair per line: deviceId,vehicleId")
        return self._page(
            "Vehicle-Device Map", "Attach each device to its vehicle.", W.card("", src),
            W.row(self._go("Map Devices to Vehicles", self._run_vehicle_map,
                           "Vehicle map"), None))

    def _page_sensor_type(self):
        self.sensor_var = W.Var(SENSOR_PRESETS[0])
        self.sens_skip_same = W.Var(True)
        self.sensor_combo = W.Combo(self.sensor_var, self._sensor_values(), editable=True)
        src, self.sens_src = self._source("Vehicle IDs")
        return self._page(
            "SensorType", "Change the sensor type on many vehicles.",
            W.card("Sensor type",
                   W.field("Sensor type", self.sensor_combo,
                           "Pick one, or type a new one and save it for the team."),
                   W.row(W.button("Save to shared list", self._save_sensor_type), None),
                   W.Check("Skip vehicles already on this sensor type", self.sens_skip_same)),
            W.card("", src),
            W.label("Each vehicle is read first, only its sensor type is changed, and the "
                    "full record is saved back.", "dim", True),
            W.row(self._go("Update SensorType", self._run_sensor, "SensorType"), None))

    # ── SIMs ──

    def _page_sim_inventory(self):
        self.sim_provider = W.Var("ONOMONDO")
        self.sim_status = W.Var("ACTIVE")
        self.sim_date = W.Var(f"{datetime.date.today()}")
        src, self.simi_src = self._source("SIM numbers")
        return self._page(
            "SIM Inventory", "Add SIM cards to the inventory.",
            W.card("Details for every SIM", W.fields(
                self._combo_field("Provider and supplier", self.sim_provider, SIM_PROVIDERS),
                self._combo_field("Status", self.sim_status, ["ACTIVE", "INACTIVE"]),
                W.field("Received date", W.line(self.sim_date)), columns=3)),
            W.card("", src, W.label("The mobile number is set to the SIM number.", "dim", True)),
            W.row(self._go("Add SIMs to Inventory", self._run_sim_inventory,
                           "SIM inventory"), None))

    def _page_sim_update(self):
        self.simu_path = W.Var("")
        self.simu_skip_same = W.Var(True)
        return self._page(
            "SIM Update", "Change the SIM and mobile number on existing devices.",
            W.card("Excel file", self._file_row(self.simu_path, W.button(
                "Sample Excel", lambda: self._download_sample(
                    "sim_update", "sim_update_sample.xlsx"))),
                W.label("Columns: device_id, sim, mobile. A blank mobile uses the SIM number.",
                        "dim", True),
                W.Check("Skip devices already carrying this SIM", self.simu_skip_same)),
            W.label("Each device is read first, only its SIM and mobile are changed, and the "
                    "full record is saved back.", "dim", True),
            W.row(self._go("Update SIM Mapping", self._run_sim_update, "SIM update"), None))

    # ── commands ──

    def _command_combo(self, name):
        c = W.Combo(values=self._cmd_display_list(), name=name)
        c.setPlaceholderText("Choose a command")
        return c

    def _page_send_command(self):
        self.cmd_pick = self._command_combo("Command")
        if self.commands:
            self.cmd_pick.current(0)
        src, self.cmd_src = self._source("IMEIs")
        return self._page(
            "Send Command", "Send one command to many devices.",
            W.card("Command", self.cmd_pick,
                   W.row(W.button("Add or manage commands", self._open_command_manager), None)),
            W.card("", src),
            W.row(self._go("Send Command to All", self._run_send_command, "Send command"),
                  W.label("You confirm before anything is sent.", "dim"), None, gap=14))

    def _page_sequential(self):
        self.p1_pick = self._command_combo("Phase 1")
        self.p2_pick = self._command_combo("Phase 2")
        for i, c in enumerate(self.commands):
            if c["name"] == "SPEED_ON_FX10_GPRS":
                self.p1_pick.current(i)
            if c["name"] == "SPEED_OFF_FX10_GPRS":
                self.p2_pick.current(i)
        self.gap_var = W.Var("20")
        src, self.seq_src = self._source("IMEIs")
        return self._page(
            "Sequential 2-Phase", "Send one command to every device, wait, then send a second.",
            W.card("Commands", W.field("Phase 1", self.p1_pick), W.field("Phase 2", self.p2_pick),
                   W.field("Gap between phases (seconds)", W.line(self.gap_var, width=120)),
                   W.row(W.button("Add or manage commands", self._open_command_manager), None)),
            W.card("", src),
            W.row(self._go("Run 2-Phase Sequence", self._run_seq, "2-phase sequence"), None))

    def _open_command_manager(self):
        d = W.Dialog(self, "Command Library", 640)
        lst = QListWidget()
        lst.setAccessibleName("Saved commands")
        W.scaled(lst, lambda: lst.setMinimumHeight(W.ST.px(190)))

        def refresh():
            lst.clear()
            lst.addItems([f"{c['name']}  |  {c['id']}  |  {c['deviceType']}  |  {c['style']}"
                          for c in self.commands])
            for name in ("cmd_pick", "p1_pick", "p2_pick"):
                combo = getattr(self, name, None)
                if combo is not None:           # only the tools this person has
                    combo.config(values=self._cmd_display_list())

        def delete():
            i = lst.currentRow()
            if i >= 0:
                del self.commands[i]
                save_commands(self.commands)
                refresh()

        name, cid = W.Var(""), W.Var("")
        kind, style = W.Var("FX10"), W.Var("json")

        def add_manual():
            if not name.get().strip() or not cid.get().strip():
                messagebox.showerror("Add", "Name and Command ID required.")
                return
            self.commands.append({"name": name.get().strip(), "id": cid.get().strip(),
                                  "deviceType": kind.get().strip() or "FX10",
                                  "style": style.get()})
            save_commands(self.commands)
            name.set("")
            cid.set("")
            refresh()

        curl = W.TextVar("")

        def add_curl():
            parsed = parse_curl_command(curl.get())
            if not parsed["id"]:
                messagebox.showerror("Parse", "Could not find a commandId in the curl.")
                return
            if not parsed["name"]:
                parsed["name"] = f"CMD_{parsed['id'][:8]}"
            self.commands.append(parsed)
            save_commands(self.commands)
            curl.set("")
            refresh()
            messagebox.showinfo("Added", f"Added: {parsed['name']}\nID: {parsed['id']}\n"
                                f"Type: {parsed['deviceType']}  Style: {parsed['style']}")

        refresh()
        curl_box = W.text_area(curl, 3, mono=True)
        curl_box.setAccessibleName("curl command")
        W.add(d.body, W.label("Command Library", "h1"), lst,
              W.row(W.button("Delete selected", delete), None),
              W.card("Add by command ID",
                     W.fields(W.field("Name", W.line(name)), W.field("Command ID", W.line(cid)),
                              W.field("Device type", W.line(kind))),
                     W.row(W.segments(style, [("json", "JSON"), ("form", "Form (DYNAMIC)")]),
                           None, W.button("Add", add_manual))),
              W.card("Add from curl", curl_box,
                     W.row(W.label("The command ID and name are found for you.", "dim"),
                           None, W.button("Parse and Add", add_curl))))
        close = W.button("Close", d.accept)
        d.buttons(close)
        for b in d.findChildren(type(close)):
            b.setAutoDefault(False)             # Enter in a field must not press one
        d.exec()
        d.deleteLater()

    # ── assets ──

    def _page_assets(self):
        first = next(iter(ASSET_KINDS))
        self.asset_kind = W.Var(first)
        self.asset_name = W.Var(ASSET_KINDS[first]["name"])
        self.asset_model = W.Var(ASSET_KINDS[first]["model"])
        self.asset_type = W.Var(ASSET_KINDS[first]["type"])
        self.asset_user = W.Var(ASSET_KINDS[first]["user"])
        self.asset_add_supplier = W.Var(ASSET_KINDS[first]["supplier"])

        def fill(kind):
            for var, key in ((self.asset_name, "name"), (self.asset_model, "model"),
                             (self.asset_type, "type"), (self.asset_user, "user"),
                             (self.asset_add_supplier, "supplier")):
                var.set(ASSET_KINDS[kind][key])
        self.asset_kind.changed.connect(fill)
        self.asset_supplier = W.Var("HHD")
        src, self.asset_src = self._source(
            "Asset IDs", hint="The first column is read as the asset ID.")
        return self._page(
            "Assets", "Add assets, or change the supplier on existing ones. "
                      "Both use the asset IDs below.",
            W.card("", src),
            W.card("Add assets",
                   W.segments(self.asset_kind, [(k, k) for k in ASSET_KINDS]),
                   W.fields(
                       W.field("Name", W.line(self.asset_name, "Same as the asset ID")),
                       W.field("Model", W.line(self.asset_model)),
                       W.field("Type", W.line(self.asset_type)),
                       W.field("Issued to user ID", W.line(self.asset_user, "Not sent")),
                       self._combo_field("Supplier", self.asset_add_supplier, ASSET_SUPPLIERS)),
                   W.label("The choice above fills these in, and you can change any of them. "
                           "Every asset in the run gets the same name. The asset ID is also "
                           "the product ID.", "dim", True),
                   W.row(self._go("Add Assets", self._run_asset_add, "Add assets"), None)),
            W.card("Update supplier",
                   W.field("New supplier", W.line(self.asset_supplier, width=260)),
                   W.row(self._go("Update Supplier", self._run_asset_update,
                                  "Update supplier"), None)))

    def _page_asset_assign(self):
        self.aa_account = W.Var("")
        self.at_account = W.Var("")
        a, self.aa_src = self._source(
            "Asset IDs", self._aa_sample_account, "Columns: assetId, accountId.",
            "One per line: assetId, or assetId,accountId", rows=5)
        b, self.at_src = self._source(
            "Asset and vehicle pairs", self._aa_sample_attach,
            "Columns: assetId, vehicleId, accountId.",
            "One per line: assetId,vehicleId, or assetId,vehicleId,accountId", rows=5)
        hint = "Used when a row has no account ID of its own."
        return self._page(
            "Asset Assign/Attach", "Assign assets to an account, then attach them to vehicles.",
            W.card("1. Assign to an account",
                   W.field("Default account ID", W.line(self.aa_account, width=200), hint), a,
                   W.row(self._go("Assign to Account", self._run_asset_account,
                                  "Assign to account"), None)),
            W.card("2. Attach to a vehicle",
                   W.field("Default account ID", W.line(self.at_account, width=200), hint), b,
                   W.row(self._go("Attach to Vehicle", self._run_asset_attach,
                                  "Attach to vehicle"),
                         W.label(f"The type is always {ASSET_ATTACH_TYPE}.", "dim"),
                         None, gap=14)))

    # ── tickets ──

    def _page_tickets(self):
        self.assignee_order = list(ASSIGNEE_DIRECTORY)
        self.assignee_pick = {n: {"on": W.Var(False), "count": W.Var(""), "id": i}
                              for n, i in ASSIGNEE_DIRECTORY.items()}
        self.tick_split = W.Var("counts")
        self._assignee_box = W.box(True, 4)
        self._assignee_rows = {}
        for n in self.assignee_order:
            self._assignee_rows[n] = r = self._assignee_row(n)
            self._assignee_box.addWidget(r)
        self._assignee_ends()
        src, self.tick_src = self._source("Ticket IDs")
        return self._page(
            "Tickets", "Assign many tickets across the team.",
            W.card("Assignees, first one is given tickets first",
                   W.segments(self.tick_split, [("counts", "Use the counts"),
                                                ("equal", "Split equally")]),
                   self._assignee_box,
                   W.label("Leave a count blank, or type rest, to share what remains. "
                           "Split equally ignores the counts.", "dim", True)),
            W.card("", src),
            W.row(self._go("Assign Tickets", self._run_tickets, "Assign tickets"), None))

    def _assignee_row(self, name):
        d, w = self.assignee_pick[name], QWidget()
        w.up = W.button("▲", lambda: self._move_assignee(name, -1), "mini", f"Move {name} up")
        w.down = W.button("▼", lambda: self._move_assignee(name, 1), "mini", f"Move {name} down")
        count = W.line(d["count"], "rest", width=80)
        count.setAccessibleName(f"Count for {name}")
        W.add(W.box(False, 8, parent=w), w.up, w.down, W.Check(name, d["on"]), None,
              W.label(str(d["id"]), "dim"), count)
        return w

    def _move_assignee(self, name, delta):
        """Move the row itself; no row is rebuilt."""
        i = self.assignee_order.index(name)
        j = i + delta
        if 0 <= j < len(self.assignee_order):
            self.assignee_order.insert(j, self.assignee_order.pop(i))
            self._assignee_box.removeWidget(self._assignee_rows[name])
            self._assignee_box.insertWidget(j, self._assignee_rows[name])
            self._assignee_ends()

    def _assignee_ends(self):
        for i, n in enumerate(self.assignee_order):
            self._assignee_rows[n].up.setEnabled(i > 0)
            self._assignee_rows[n].down.setEnabled(i < len(self.assignee_order) - 1)

    def _page_ticket_comments(self):
        self.tc_mode = W.Var("paste")
        self.tc_ids = W.TextVar("")
        self.tc_comment = W.TextVar("")
        self.tc_path = W.Var("")
        self.tc_reassign = W.Var(False)
        self.tc_assignee = W.Var("")
        self.tc_dry = W.Var(False)

        count = W.label("0 tickets", "dim")

        def recount(_=None):
            n = len(L.parse_ticket_ids(self.tc_ids.get())[0])
            count.setText(f"{n} ticket" + ("" if n == 1 else "s"))
        self.tc_ids.changed.connect(recount)

        ids_box = W.text_area(self.tc_ids, 5, mono=True)
        ids_box.setAccessibleName("Ticket IDs")
        ids = W.add(W.box(True, 6), W.row(W.label("Ticket IDs", "lab"), None, count), ids_box)
        paste = W.card("", ids, W.field("Comment", W.text_area(self.tc_comment, 5)),
                       W.label("Separate IDs with commas, spaces or new lines. Each line of the "
                               "comment becomes a paragraph. Pasted HTML is sent as it is.",
                               "dim", True))
        path = W.line(self.tc_path, "Choose an .xlsx file")
        path.setAccessibleName("Excel file")
        excel = W.card("", W.label("Excel file", "lab"),
                       W.row(path, W.button("Browse...", self._tc_browse),
                             W.button("Sample Excel", self._tc_sample), gap=8),
                       W.label("Columns: ticketId, comment, assignTo. "
                               "The assignTo column is optional.", "dim", True))

        def mode(v):
            paste.setVisible(v == "paste")
            excel.setVisible(v == "excel")
        self.tc_mode.changed.connect(mode)
        excel.hide()

        who = W.line(self.tc_assignee, width=260)
        who.setEnabled(False)
        self.tc_reassign.changed.connect(who.setEnabled)
        re_card = W.card("Re-assignment",
                         W.Check("Re-assign after a successful comment", self.tc_reassign),
                         W.field("Assign to user ID", who,
                                 "An assignTo value in Excel wins over this."),
                         W.label("A ticket whose comment fails is never re-assigned.", "dim", True))
        return self._page(
            "Ticket Comments",
            "Comment on many tickets at once, then optionally re-assign them.",
            W.segments(self.tc_mode, [("paste", "One comment, many tickets"),
                                      ("excel", "Excel: a comment per ticket")]),
            paste, excel, re_card,
            W.row(self._go("Post Comments", self._run_ticket_comments, "Ticket comments"),
                  W.Check("Dry run (validate only, no API calls)", self.tc_dry), None, gap=16))

    # ── settings ──

    def _page_settings(self):
        theme = W.Var("dark" if self._theme == "dark" else "classic")
        theme.changed.connect(self.set_theme)
        self.settings_status = W.status()
        return self._page(
            "Settings", "These apply to every tool.",
            W.card("Appearance", W.segments(theme, [("classic", "Light"), ("dark", "Dark")]),
                   W.label("Applies at once and is remembered.", "dim", True)),
            W.card("Requests",
                   W.field("Delay between requests (ms)", W.line(self.delay_var, width=200),
                           "1250 is recommended. Raise it if you see 429 rate limits."),
                   W.Check("Retry failed items once at the end of each run", self.auto_retry_var),
                   W.Check("Dry run: preview items without sending any request", self.dry_run_var),
                   W.row(W.button("Save settings", self._save_settings_ui, "main"), None),
                   self.settings_status.label),
            W.card("Logs", W.label(f"Every run saves its results to {LOGS_DIR}", "dim", True),
                   W.row(W.button("Open logs folder", self._open_logs), None)),
            W.card("About", W.label(
                f"FleetX Toolkit v{APP_VERSION}. A 429 rate limit waits 5, 15, then 30 seconds "
                "for each item. An expired token (401) stops the run at once, and the failed "
                "items are listed ready to paste.", "dim", True)))
