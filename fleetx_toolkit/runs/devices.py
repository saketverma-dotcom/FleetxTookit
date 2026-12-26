"""Device Add, SIM Inventory, SIM Update, Vehicle-Device Map.

The steps here are the ones v4.1.2 ran. Screens live in fleetx_toolkit/qt.
"""
from ..http import session
from ..api_client import api_headers
from ..config import API_BASE
from .. import logic as L
from ..io_utils import load_excel_records, parse_pasted_pairs


class DeviceRuns:

    def _run_register(self):
        path = self.reg_path.get().strip()
        if not path:
            self.log("Select an Excel file first.", "err"); return
        records = self._load_excel_safe(load_excel_records, path)
        if records is None: return

        default_supplier = self._device_supplier()

        def fn(rec):
            dev_id = rec.get("id", "")
            sim = str(rec.get("sim", "")).strip()
            # a device_supplier column in the sheet overrides the dropdown
            supplier = str(rec.get("device_supplier")
                           or rec.get("devicesupplier") or "").strip() or default_supplier
            payload = {"id": dev_id, "imei": dev_id,
                       "deviceType": str(rec.get("device_type") or "FMB920").strip(),
                       "deviceSupplier": supplier, "sim": sim, "mobile": sim,
                       "serialNumber": str(rec.get("serial_number", "")).strip()}
            payload = {k: v for k, v in payload.items() if v not in (None, "", "None")}
            r = session.post(f"{API_BASE}/api/v1/devices/", json=payload,
                              headers=api_headers(self.token), timeout=30)
            return (dev_id, sim, supplier), r
        self._loop(records, "Device Register", fn, ["ID", "SIM", "Supplier"])

    def _device_supplier(self):
        """Selected device supplier; CLIENT when the box is left empty."""
        return (self.dev_supplier.get().strip() or "CLIENT") \
            if hasattr(self, "dev_supplier") else "CLIENT"

    def _run_camera_add(self):
        imeis = self._get_ids(self.cam_src)
        if not imeis: return
        dtype = self.cam_type.get().strip()

        supplier = self._device_supplier()

        def fn(imei):
            payload = {"id": int(imei), "imei": int(imei),
                       "deviceType": dtype, "deviceSupplier": supplier}
            r = session.post(f"{API_BASE}/api/v1/devices/", json=payload,
                              headers=api_headers(self.token), timeout=30)
            return (imei, dtype, supplier), r
        self._loop(imeis, "Camera Device Add", fn, ["IMEI", "Type", "Supplier"])

    def _run_sim_inventory(self):
        sims = self._get_ids(self.simi_src)
        if not sims: return

        def fn(sim):
            payload = {"simNumber": sim, "mobileNumber": sim,
                       "simProvider": self.sim_provider.get(),
                       "simStatus": self.sim_status.get(),
                       "simSupplier": self.sim_provider.get(),
                       "reveived_date": self.sim_date.get()}
            r = session.post(f"{API_BASE}/api/v1/inventory/sim", json=payload,
                              headers=api_headers(self.token), timeout=30)
            return (sim, self.sim_provider.get()), r
        self._loop(sims, "SIM Inventory Add", fn, ["SIM", "Provider"])

    def _run_sim_update(self):
        path = self.simu_path.get().strip()
        if not path:
            self.log("Select an Excel file first.", "err"); return
        records = self._load_excel_safe(load_excel_records, path)
        if records is None: return

        skip_same = bool(getattr(self, "simu_skip_same", None)
                         and self.simu_skip_same.get())

        def fn(rec):
            cell = lambda k: ("" if rec.get(k) is None
                              else str(rec.get(k)).strip())
            did, sim = cell("device_id"), cell("sim")
            # A blank Excel cell comes back as None; str(None) would send the
            # literal "None" as the mobile number, so fall back to the SIM.
            mob = cell("mobile") or sim
            hdr = api_headers(self.token,
                              content_type="application/json;charset=UTF-8")

            # 1) read the current device — PUT needs the FULL object
            g = session.get(f"{API_BASE}/api/v1/devices/{did}",
                            headers=api_headers(self.token), timeout=30)
            if not (200 <= g.status_code < 300):
                return (did, "", sim, "GET failed"), g
            try:
                dev = g.json()
            except Exception:
                g.status_code = 422
                return (did, "", sim, "GET returned non-JSON"), g

            label = L.device_label(dev)
            if skip_same and not L.sim_update_needed(dev, sim, mob):
                class _Skip:
                    status_code = 200
                    text = '{"skipped":"already set"}'
                return (did, label, sim, "already set — skipped"), _Skip()

            # 2) change sim/mobile  3) write the whole object back
            body, prev = L.apply_sim_update(dev, sim, mob)
            r = session.put(f"{API_BASE}/api/v1/devices/{did}",
                            json=body, headers=hdr, timeout=30)
            return (did, label, f"{prev or '(none)'} → {sim}", ""), r

        self._loop(records, "SIM Update", fn,
                   ["Device ID", "IMEI", "SIM", "Note"])

    def _run_vehicle_map(self):
        if self.map_src["mode"].get() == "excel":
            path = self.map_src["path"].get().strip()
            if not path:
                self.log("Select an Excel file.", "err"); return
            records = self._load_excel_safe(load_excel_records, path)
            if records is None: return
            pairs = [(str(r.get("device_id", "")).split(".")[0],
                      str(r.get("vehicle_id", "")).split(".")[0]) for r in records]
        else:
            pairs = parse_pasted_pairs(self.map_src["paste"].get("1.0", "end"))
        pairs = [(d, v) for d, v in pairs if d and v]
        if not pairs:
            self.log("No valid device/vehicle pairs found.", "err"); return

        def fn(pair):
            device_id, vehicle_id = pair
            r = session.post(f"{API_BASE}/api/v1/vehicles/device",
                              files={"deviceId": (None, device_id),
                                     "vehicleId": (None, vehicle_id)},
                              headers={k: v for k, v in api_headers(self.token).items()
                                       if k != "content-type"},
                              timeout=30)
            return (device_id, vehicle_id), r
        self._loop(pairs, "Vehicle-Device Mapping", fn, ["Device ID", "Vehicle ID"])
