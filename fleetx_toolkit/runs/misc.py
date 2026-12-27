"""SensorType, Assets, Tickets.

The steps here are the ones v4.1.2 ran. Screens live in fleetx_toolkit/qt.
"""
import threading
from ..http import session
from .. import access_control
from ..api_client import api_headers
from ..config import API_BASE, SENSOR_PRESETS
from .. import logic as L
from ..storage import load_gh_token
from ..logic import split_tickets_by_counts, split_tickets_equal


class MiscRuns:

    def _sensor_values(self):
        """Built-in presets + team-shared custom types (deduped, order kept)."""
        vals = list(SENSOR_PRESETS)
        for t in access_control.get_shared_sensor_types():
            if t not in vals:
                vals.append(t)
        return vals

    def _save_sensor_type(self):
        stype = self.sensor_var.get().strip()
        if not stype:
            self._ui_error("SensorType", "Type a sensor type first.")
            return
        if stype in self._sensor_values():
            self._ui_error("SensorType", "That sensor type is already in the list.")
            return
        tok = load_gh_token()
        if not tok:
            self._ui_error("SensorType",
                "Saving to the shared list needs a GitHub token.\n"
                "Ask an admin to paste one in the User Access tab (admins only).")
            return
        def worker():
            ok, msg = access_control.push_sensor_type(stype, tok)
            def finish():
                self.log(("  ✓ " if ok else "  ✗ ") + msg, "info" if ok else "err")
                if ok:
                    self.sensor_combo.config(values=self._sensor_values())
            self.after(0, finish)
        threading.Thread(target=worker, daemon=True).start()

    def _run_sensor(self):
        """Read-modify-write.

        PATCH /vehicles/{id} expects the FULL vehicle object — the old code sent
        only {"id","sensorType"} and the server answered 403. We now GET each
        vehicle, change just sensorType, and PATCH the whole object back, so
        nothing else on the vehicle is altered.
        """
        vids = self._get_ids(self.sens_src)
        if not vids:
            return
        stype = self.sensor_var.get().strip()
        if not stype:
            self._ui_error("SensorType", "Choose or type a sensor type first.")
            return
        skip_same = bool(getattr(self, "sens_skip_same", None)
                         and self.sens_skip_same.get())

        def fn(vid):
            hdr = api_headers(self.token, content_type="application/json")
            # 1) read the current vehicle
            g = session.get(f"{API_BASE}/api/v1/vehicles/{vid}",
                            headers=api_headers(self.token), timeout=30)
            if not (200 <= g.status_code < 300):
                return (vid, "", stype, "GET failed"), g
            try:
                veh = g.json()
            except Exception:
                g.status_code = 422
                return (vid, "", stype, "GET returned non-JSON"), g

            label = L.vehicle_label(veh)
            if skip_same and not L.sensor_update_needed(veh, stype):
                class _Skip:            # reported as success, no write performed
                    status_code = 200
                    text = '{"skipped":"already set"}'
                return (vid, label, stype, "already set — skipped"), _Skip()

            # 2) change one field  3) write the whole object back
            body, prev = L.apply_sensor_type(veh, stype)
            p = session.patch(f"{API_BASE}/api/v1/vehicles/{vid}",
                              json=body, headers=hdr, timeout=30)
            return (vid, label, f"{prev or '(none)'} → {stype}", ""), p

        self._loop(vids, "SensorType Update", fn,
                   ["Vehicle ID", "Vehicle", "Sensor Type", "Note"])

    def _run_asset_add(self):
        ids = self._get_ids(self.asset_src)
        if not ids: return
        # Read once, so editing the form mid-run cannot mix two kinds of asset
        name = self.asset_name.get().strip()
        supplier = self.asset_add_supplier.get().strip() or "CLIENT"
        model = self.asset_model.get().strip()
        kind = self.asset_type.get().strip()
        user = self.asset_user.get().strip()
        if user and not (user.isascii() and user.isdigit()):
            self._ui_error("Assets", "Issued to user ID must be a number, or blank.")
            return

        def fn(aid):
            r = session.post(f"{API_BASE}/api/v1/assets",
                              json=L.build_asset_add(aid, name, supplier, model, kind, user),
                              headers=api_headers(self.token, content_type="application/json"),
                              timeout=30)
            return (aid, name or aid, model, supplier), r
        self._loop(ids, "Asset Add", fn, ["Asset ID", "Name", "Model", "Supplier"])

    def _run_asset_update(self):
        ids = self._get_ids(self.asset_src)
        if not ids: return

        def fn(aid):
            r = session.patch(f"{API_BASE}/api/v1/assets/update",
                               json={"assetId": str(aid),
                                     "supplier": self.asset_supplier.get().strip()},
                               headers=api_headers(self.token, content_type="application/json"),
                               timeout=30)
            return (aid, self.asset_supplier.get()), r
        self._loop(ids, "Asset Supplier Update", fn, ["Asset ID", "Supplier"])

    def _run_tickets(self):
        tickets = self._get_ids(self.tick_src)
        if not tickets:
            return

        # Which assignees are ticked? Respect the on-screen ORDER (▲▼).
        chosen = [(name, self.assignee_pick[name]) for name in self.assignee_order
                  if self.assignee_pick[name]["on"].get()]
        if not chosen:
            self.log("Tick at least one assignee.", "err")
            self._ui_error("Tickets", "Tick at least one assignee.")
            return

        if self.tick_split.get() == "equal":
            # Even round-robin split across ticked assignees
            ids = [d["id"] for _, d in chosen]
            assignments = split_tickets_equal(tickets, ids)
        else:
            # Explicit counts; blank / 'rest' = remainder (logic.py, unit-tested)
            pairs = [(d["id"], d["count"].get()) for _, d in chosen]
            assignments, unassigned, invalid = split_tickets_by_counts(tickets, pairs)
            if invalid is not None:
                name = chosen[invalid[0]][0]
                self.log(f"  Invalid count for {name}: '{invalid[1]}'", "err")
                self._ui_error("Tickets", f"Invalid count for {name}: '{invalid[1]}'")
                return
            if unassigned:
                self.log(f"  ⚠ {unassigned} tickets unassigned (counts < total, "
                         "and nobody set to 'rest').", "err")

        # Preview by name
        id_to_name = {d["id"]: name for name, d in self.assignee_pick.items()}
        preview = {}
        for _, aid in assignments:
            preview[aid] = preview.get(aid, 0) + 1
        preview_txt = "\n".join(f"{id_to_name.get(aid, aid)} ({aid}) → {cnt}"
                                 for aid, cnt in preview.items())
        if not self._ui_askyesno("Confirm",
                f"Assign {len(assignments)} tickets?\n\n{preview_txt}"):
            return

        def fn(pair):
            tid, aid = pair
            r = session.put(f"{API_BASE}/api/v1/internal/issue/change-assignment",
                             json={"id": int(tid), "assignedToId": int(aid)},
                             headers=api_headers(self.token), timeout=30)
            return (tid, id_to_name.get(aid, aid)), r
        self._loop(assignments, "Ticket Assignment", fn, ["Ticket ID", "Assignee"])
