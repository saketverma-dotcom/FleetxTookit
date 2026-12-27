"""Pure business logic — no Tk, no network, no file I/O.
Extracted from _run_tickets and _do_one so it can be unit-tested; the UI
methods delegate here. Semantics are byte-for-byte those of v3.0."""

import random as _random

# ─────────────── retry backoff (429 + transient network errors) ───────────────

RETRY_BACKOFFS = [5, 15, 30]     # seconds after 1st/2nd/3rd retryable failure


def retry_wait(attempt, backoffs=None):
    """Seconds to wait before retry number `attempt` (0-based), or None when
    the ladder is exhausted and the item should be recorded as failed."""
    b = RETRY_BACKOFFS if backoffs is None else backoffs
    return b[attempt] if 0 <= attempt < len(b) else None


# ─────────────── ticket quota splitting ───────────────

def split_tickets_equal(tickets, assignee_ids, rng=None):
    """Even round-robin split across assignees, over a shuffled copy of the
    tickets (shuffling avoids always giving the first person the oldest IDs).
    `rng` is injectable for deterministic tests."""
    shuffled = list(tickets)
    (rng or _random).shuffle(shuffled)
    return [(t, assignee_ids[i % len(assignee_ids)])
            for i, t in enumerate(shuffled)]


def split_tickets_by_counts(tickets, chosen):
    """Explicit-counts split. `chosen` is an ordered list of
    (assignee_id, raw_count_string); blank or 'rest' means "share of the
    remainder". Order matters: fixed counts consume tickets front-to-back
    (top of the on-screen list is assigned first).

    Returns (assignments, unassigned_count, invalid):
      assignments      list of (ticket, assignee_id)
      unassigned_count tickets left over when counts < total and nobody is 'rest'
      invalid          None, or (position_in_chosen, raw) for a non-numeric count
    """
    assignments, idx, rest_targets = [], 0, []
    for pos, (aid, raw) in enumerate(chosen):
        raw = (raw or "").strip().lower()
        if raw in ("", "rest"):
            rest_targets.append(aid)
            continue
        try:
            n = int(raw)
        except ValueError:
            return [], 0, (pos, raw)
        for t in tickets[idx:idx + n]:
            assignments.append((t, aid))
        idx += n
    remaining = tickets[idx:]
    if remaining and rest_targets:
        for i, t in enumerate(remaining):
            assignments.append((t, rest_targets[i % len(rest_targets)]))
        remaining = []
    return assignments, len(remaining), None


# ─────────────── Asset assign / attach row parsing (v3.14) ───────────────
#
# Two flows share these parsers:
#   • paste  — one record per line, comma-separated
#   • Excel  — one record per row, by column name
# A default accountId (from the tab) fills in whenever a record omits it.

def _clean(v):
    """Trim a cell/field to a string; None and blanks become ''."""
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("none", "nan") else s


def parse_account_paste(text, default_account):
    """Lines of 'assetId' or 'assetId,accountId'.
    Returns (rows, errors); rows are dicts {asset_id, account_id}."""
    rows, errors = [], []
    for lineno, raw in enumerate(str(text or "").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        parts = [_clean(p) for p in line.split(",")]
        asset = parts[0] if parts else ""
        acct = parts[1] if len(parts) > 1 and parts[1] else _clean(default_account)
        if not asset:
            errors.append(f"Line {lineno}: missing asset id.")
            continue
        if not acct:
            errors.append(f"Line {lineno}: no accountId (and no default set).")
            continue
        rows.append({"asset_id": asset, "account_id": acct})
    return rows, errors


def parse_account_records(records, default_account):
    """Excel rows with columns assetid / accountid (accountid optional)."""
    rows, errors = [], []
    for i, rec in enumerate(records or [], start=2):     # row 1 is the header
        asset = _clean(rec.get("assetid") or rec.get("asset_id") or rec.get("asset"))
        acct = _clean(rec.get("accountid") or rec.get("account_id")) or _clean(default_account)
        if not asset:
            errors.append(f"Row {i}: missing assetId.")
            continue
        if not acct:
            errors.append(f"Row {i}: no accountId (and no default set).")
            continue
        rows.append({"asset_id": asset, "account_id": acct})
    return rows, errors


def parse_attach_paste(text, default_account):
    """Lines of 'assetId,vehicleId' or 'assetId,vehicleId,accountId'."""
    rows, errors = [], []
    for lineno, raw in enumerate(str(text or "").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        parts = [_clean(p) for p in line.split(",")]
        asset = parts[0] if parts else ""
        vehicle = parts[1] if len(parts) > 1 else ""
        acct = parts[2] if len(parts) > 2 and parts[2] else _clean(default_account)
        if not asset or not vehicle:
            errors.append(f"Line {lineno}: need assetId,vehicleId.")
            continue
        if not str(vehicle).isdigit():
            errors.append(f"Line {lineno}: vehicleId '{vehicle}' must be numeric.")
            continue
        if not acct:
            errors.append(f"Line {lineno}: no accountId (and no default set).")
            continue
        rows.append({"asset_id": asset, "vehicle_id": int(vehicle),
                     "account_id": acct})
    return rows, errors


def parse_attach_records(records, default_account):
    """Excel rows with columns assetid / vehicleid / accountid (optional)."""
    rows, errors = [], []
    for i, rec in enumerate(records or [], start=2):
        asset = _clean(rec.get("assetid") or rec.get("asset_id") or rec.get("asset"))
        vehicle = _clean(rec.get("vehicleid") or rec.get("vehicle_id") or rec.get("vehicle"))
        acct = _clean(rec.get("accountid") or rec.get("account_id")) or _clean(default_account)
        if not asset or not vehicle:
            errors.append(f"Row {i}: need assetId and vehicleId.")
            continue
        if not vehicle.isdigit():
            errors.append(f"Row {i}: vehicleId '{vehicle}' must be numeric.")
            continue
        if not acct:
            errors.append(f"Row {i}: no accountId (and no default set).")
            continue
        rows.append({"asset_id": asset, "vehicle_id": int(vehicle),
                     "account_id": acct})
    return rows, errors


def build_account_assign(row):
    """(params, json_body) for PUT /assets/account — body is an ARRAY, and we
    send exactly one asset per call so each row reports its own result."""
    return {"accountId": str(row["account_id"])}, [str(row["asset_id"])]


def build_attach_body(row, asset_type):
    """JSON body for POST /assets/attach."""
    return {"assetId": str(row["asset_id"]),
            "vehicleId": int(row["vehicle_id"]),
            "type": asset_type,
            "accountId": int(row["account_id"]) if str(row["account_id"]).isdigit()
                         else row["account_id"]}


# ─────────────── Bulk Onboard: 5-step sequential flow (v3.15) ───────────────
#
# Per row, in order:
#   1 Device Add            POST /api/v1/devices/
#   2 Asset Add             POST /api/v1/assets
#   3 Vehicle-Device Map    POST /api/v1/vehicles/device
#   4 Asset -> Account      PUT  /api/v1/assets/account?accountId=
#   5 Asset -> Vehicle      POST /api/v1/assets/attach
# assetId == deviceId (the IMEI), so it is not a separate column.
# A failing step stops that row; remaining steps are marked SKIPPED.

ONBOARD_STEPS = ["Device Add", "Asset Add", "Vehicle Map",
                 "Asset→Account", "Asset→Vehicle"]

ONBOARD_COLUMNS = ["deviceid", "vehicleid", "accountid", "sim",
                   "serialnumber", "devicetype"]


def parse_onboard_paste(text, defaults):
    """Lines of: deviceId, vehicleId, accountId [, sim [, serialNumber [, deviceType]]]
    Returns (rows, errors)."""
    rows, errors = [], []
    for lineno, raw in enumerate(str(text or "").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        p = [_clean(x) for x in line.split(",")]
        rec = {
            "deviceid": p[0] if len(p) > 0 else "",
            "vehicleid": p[1] if len(p) > 1 else "",
            "accountid": p[2] if len(p) > 2 else "",
            "sim": p[3] if len(p) > 3 else "",
            "serialnumber": p[4] if len(p) > 4 else "",
            "devicetype": p[5] if len(p) > 5 else "",
        }
        row, err = _onboard_row(rec, defaults, f"Line {lineno}")
        (rows if row else errors).append(row or err)
    return rows, errors


def parse_onboard_records(records, defaults):
    """Excel rows keyed by column name (see ONBOARD_COLUMNS)."""
    rows, errors = [], []
    for i, rec in enumerate(records or [], start=2):
        norm = {}
        for k, v in (rec or {}).items():
            # Real sheets use headers like "Vehicle ID", "Device Type",
            # "Account" — strip spaces/punctuation so they match.
            key = "".join(ch for ch in str(k or "").lower() if ch.isalnum())
            norm[key] = v
        row, err = _onboard_row(norm, defaults, f"Row {i}")
        (rows if row else errors).append(row or err)
    return rows, errors


def _onboard_row(rec, defaults, where):
    """Validate one record. Returns (row, None) or (None, error-string)."""
    device = _clean(rec.get("deviceid") or rec.get("imei") or rec.get("id"))
    vehicle = _clean(rec.get("vehicleid") or rec.get("vehicle"))
    # accountId is REQUIRED per row — deliberately no default fallback, so a
    # missing value stops that row instead of silently using someone else's
    # account.
    account = _clean(rec.get("accountid") or rec.get("account")
                     or rec.get("accountno") or rec.get("acc"))
    if not device:
        return None, f"{where}: missing deviceId."
    if not device.isdigit():
        return None, f"{where}: deviceId '{device}' must be numeric (IMEI)."
    if not vehicle:
        return None, f"{where}: missing vehicleId."
    if not vehicle.isdigit():
        return None, f"{where}: vehicleId '{vehicle}' must be numeric."
    if not account:
        return None, f"{where}: accountId is required."
    return {
        "device_id": device,
        "asset_id": device,                 # assetId == deviceId (confirmed)
        "vehicle_id": int(vehicle),
        "account_id": account,
        "sim": _clean(rec.get("sim")),
        "serial_number": _clean(rec.get("serialnumber") or rec.get("serial")
                                or rec.get("sn")),
        # per-row value wins; otherwise the run-level default
        "device_type": (_clean(defaults.get("deviceType"))
                        if defaults.get("ignoreSheetDeviceType") else
                        (_clean(rec.get("devicetype")) or _clean(rec.get("type"))
                         or _clean(defaults.get("deviceType")))),
    }, None


def build_onboard_device(row, defaults=None):
    """Step 1 body — must match the standalone Device Add tab exactly.

    id/imei are sent as INTEGERS (the working Camera Quick Add does
    ``int(imei)``); sending them as strings was the one difference between
    this flow and the tab that works, and it produced 409 responses.
    deviceSupplier is selectable and defaults to CLIENT.
    """
    try:
        dev = int(row["device_id"])
    except (TypeError, ValueError):
        dev = row["device_id"]
    supplier = _clean((defaults or {}).get("deviceSupplier")) or "CLIENT"
    payload = {"id": dev, "imei": dev,
               "deviceType": row["device_type"], "deviceSupplier": supplier,
               "sim": row["sim"], "mobile": row["sim"],
               "serialNumber": row["serial_number"]}
    return {k: v for k, v in payload.items() if v not in (None, "", "None")}


def build_onboard_asset(row, defaults):
    """Step 2 body. assetId/name/productId all equal the device id."""
    aid = int(row["asset_id"])
    return {"assetId": aid, "name": aid, "productId": aid,
            "supplier": _clean(defaults.get("assetSupplier")) or "CLIENT",
            "model": _clean(defaults.get("assetModel")),
            "type": _clean(defaults.get("assetType")),
            "status": "ACTIVE",
            "issuedToUserId": int(_clean(defaults.get("issuedToUserId")) or 0)}


def build_asset_add(asset_id, name="", supplier="", model="", asset_type="",
                    issued_to=""):
    """JSON body for POST /assets from the Assets page."""
    aid = int(asset_id)
    body = {"assetId": aid, "name": _clean(name) or aid,
            "supplier": _clean(supplier) or "CLIENT",
            "model": _clean(model), "type": _clean(asset_type),
            "productId": aid, "status": "ACTIVE"}
    if _clean(issued_to):
        body["issuedToUserId"] = int(_clean(issued_to))
    return body


# ─────────────── Bulk ticket comments + reassignment (v3.18) ───────────────

def comment_to_html(text):
    """The comment field is HTML. A plain-text box would lose its line breaks,
    so wrap each non-empty line in <p>…</p>. Text that already looks like HTML
    is passed through untouched."""
    s = (text or "").strip()
    if not s:
        return ""
    if s.startswith("<") and ">" in s:
        return s                      # already HTML — don't double-wrap
    out = []
    for line in s.splitlines():
        line = line.strip()
        if line:
            out.append("<p>" + _html_escape(line) + "</p>")
    return "\n".join(out) + "\n"


def _html_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def build_comment_body(ticket_id, html, event_time):
    """Body for POST /api/v1/internal/comment/ — mirrors the browser request."""
    return {"title": "", "internal": True,
            "commentableType": "INTERNAL_ISSUE",
            "commentableId": int(ticket_id),
            "comment": html,
            "eventTime": event_time,
            "commentImages": []}


def build_reassign_body(ticket_id, assignee_id):
    """Body for PUT /api/v1/internal/issue/change-assignment."""
    return {"id": int(ticket_id), "assignedToId": int(assignee_id)}


def parse_ticket_ids(text):
    """Ticket ids from a pasted block — commas, spaces or newlines.
    Returns (ids, errors); duplicates are collapsed, order preserved."""
    raw = str(text or "").replace(",", "\n").replace(" ", "\n")
    ids, errors, seen = [], [], set()
    for tok in raw.splitlines():
        t = tok.strip()
        if not t:
            continue
        if not t.isdigit():
            errors.append(f"'{t}' is not a numeric ticket id.")
            continue
        if t not in seen:
            seen.add(t)
            ids.append(t)
    return ids, errors


def parse_comment_records(records, default_assignee=""):
    """Excel rows: ticketId | comment | assignTo (assignTo optional).
    Returns (rows, errors) where each row is {ticket_id, comment, assignee}."""
    rows, errors = [], []
    for i, rec in enumerate(records or [], start=2):
        norm = {}
        for k, v in (rec or {}).items():
            norm[str(k or "").strip().lower().replace("_", "").replace(" ", "")] = v
        tid = _clean(norm.get("ticketid") or norm.get("id") or norm.get("issueid"))
        cmt = _clean(norm.get("comment") or norm.get("remark") or norm.get("note"))
        asg = _clean(norm.get("assignto") or norm.get("assigneeid")
                     or norm.get("assignedtoid")) or _clean(default_assignee)
        if not tid:
            errors.append(f"Row {i}: missing ticketId.")
            continue
        if not tid.isdigit():
            errors.append(f"Row {i}: ticketId '{tid}' must be numeric.")
            continue
        if not cmt:
            errors.append(f"Row {i}: missing comment.")
            continue
        if asg and not str(asg).isdigit():
            errors.append(f"Row {i}: assignTo '{asg}' must be a numeric user id.")
            continue
        rows.append({"ticket_id": tid, "comment": cmt, "assignee": asg})
    return rows, errors


# ─────────────── SensorType update: read-modify-write (v3.19) ───────────────
#
# PATCH /api/v1/vehicles/{id} expects the FULL vehicle object. Sending only
# {"id": …, "sensorType": …} is rejected with 403, so we GET the vehicle,
# change one field, and PATCH the whole object back. This also guarantees we
# never blank a field the server would otherwise treat as cleared.

def apply_sensor_type(vehicle, sensor_type):
    """Return (new_vehicle, previous_sensor_type).

    Only `sensorType` is touched; every other field is passed through exactly
    as the server returned it.
    """
    if not isinstance(vehicle, dict):
        raise ValueError("vehicle payload was not a JSON object")
    prev = vehicle.get("sensorType")
    out = dict(vehicle)                 # shallow copy is enough: we replace a scalar
    out["sensorType"] = sensor_type
    return out, prev


def sensor_update_needed(vehicle, sensor_type):
    """True when the vehicle isn't already on this sensor type."""
    return (vehicle or {}).get("sensorType") != sensor_type


def vehicle_label(vehicle):
    """Readable identity for logs: plate / name, falling back to the id."""
    v = vehicle or {}
    return (str(v.get("licensePlate") or "").strip()
            or str(v.get("name") or "").strip()
            or str(v.get("id") or "?"))


# ─────────────── Pre-flight analysis for bulk runs (v3.20) ───────────────
#
# A bulk onboard writes five times per row. A wrong accountId is invisible
# until assets land in the wrong customer's fleet, and undoing that is manual.
# So before writing anything we summarise what is about to happen and surface
# the things worth a second look.

def preflight_summary(rows, defaults=None):
    """Describe a pending Bulk Onboard run.

    Returns a dict with counts, the account spread, and a list of warnings.
    Pure — no Tk, no network, so it is fully testable.
    """
    defaults = defaults or {}
    rows = rows or []
    accounts, devices, vehicles = {}, {}, {}
    types = {}
    for r in rows:
        accounts[r["account_id"]] = accounts.get(r["account_id"], 0) + 1
        devices[r["device_id"]] = devices.get(r["device_id"], 0) + 1
        vehicles[r["vehicle_id"]] = vehicles.get(r["vehicle_id"], 0) + 1
        t = r.get("device_type") or "(unset)"
        types[t] = types.get(t, 0) + 1

    warnings = []
    if len(accounts) > 1:
        spread = " · ".join(f"{a} ({n})" for a, n in sorted(accounts.items()))
        warnings.append(("accounts",
                         f"{len(accounts)} different accountIds in one batch: {spread}"))
    dup_dev = sorted(d for d, n in devices.items() if n > 1)
    if dup_dev:
        warnings.append(("duplicate-device",
                         f"{len(dup_dev)} device id(s) appear more than once: "
                         + ", ".join(dup_dev[:5]) + ("…" if len(dup_dev) > 5 else "")))
    dup_veh = sorted(str(v) for v, n in vehicles.items() if n > 1)
    if dup_veh:
        warnings.append(("duplicate-vehicle",
                         f"{len(dup_veh)} vehicle id(s) appear more than once: "
                         + ", ".join(dup_veh[:5]) + ("…" if len(dup_veh) > 5 else "")))
    if len(types) > 1:
        warnings.append(("device-type",
                         "mixed device types: "
                         + " · ".join(f"{t} ({n})" for t, n in sorted(types.items()))))
    if "(unset)" in types:
        warnings.append(("device-type-missing", "some rows have no device type"))

    return {
        "count": len(rows),
        "writes": len(rows) * len(ONBOARD_STEPS),
        "accounts": dict(sorted(accounts.items())),
        "device_types": dict(sorted(types.items())),
        "warnings": warnings,
        "preview": [
            f"{r['device_id']} → vehicle {r['vehicle_id']}  (account {r['account_id']})"
            for r in rows[:5]
        ],
        "more": max(0, len(rows) - 5),
        "needs_ack": any(k == "accounts" for k, _ in warnings),
    }


# ─────────────── SIM update: read-modify-write (v4.1) ───────────────
#
# PUT /api/v1/devices/{id} expects the FULL device object. The browser request
# that works carries createdDate, createdBy, deviceType, imei, serialNumber,
# status, blockInstall and the rest — a three-field body was rejected. So we
# GET the device, change sim/mobile only, and PUT the whole object back.

def apply_sim_update(device, sim, mobile=None):
    """Return (new_device, previous_sim).

    Only sim/mobile are touched; every other field is passed through exactly
    as the server returned it.
    """
    if not isinstance(device, dict):
        raise ValueError("device payload was not a JSON object")
    prev = device.get("sim")
    out = dict(device)
    out["sim"] = sim
    out["mobile"] = mobile if mobile else sim
    # GET returns 13 fields and omits blockInstallReason, but the browser's
    # working PUT sends it as null. Add it only when absent so the body is
    # identical to the request known to succeed.
    out.setdefault("blockInstallReason", None)
    return out, prev


def sim_update_needed(device, sim, mobile=None):
    """True when the device isn't already carrying this SIM."""
    d = device or {}
    want_mobile = mobile if mobile else sim
    return d.get("sim") != sim or d.get("mobile") != want_mobile


def device_label(device):
    """Readable identity for logs: IMEI / serial, falling back to the id."""
    d = device or {}
    return (str(d.get("imei") or "").strip()
            or str(d.get("serialNumber") or "").strip()
            or str(d.get("id") or "?"))
