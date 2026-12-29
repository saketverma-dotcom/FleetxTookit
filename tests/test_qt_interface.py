"""The PySide6 interface, driven the way a person would, against a local server."""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("PySide6.QtWidgets")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if sys.platform == "win32":                 # the offscreen screen has no fonts of its own
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ["WINDIR"], "Fonts"))

import openpyxl
import requests
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QLineEdit, QListWidget, QPlainTextEdit,
                               QPushButton, QWidget)

from fleetx_toolkit import config, io_utils, state
from fleetx_toolkit import access_control, dialogs, http, storage
from fleetx_toolkit import messaging as M
from fleetx_toolkit import sms_auth as A
from fleetx_toolkit.qt import access as QA
from fleetx_toolkit.qt import sms as QS
from fleetx_toolkit.qt import style as ST
from fleetx_toolkit.qt import widgets as W
from fleetx_toolkit.qt import window as QW
from fleetx_toolkit.runs import access as RA
from fleetx_toolkit.runs import base as RB
from fleetx_toolkit.runs import sms_users as RU
from fleetx_toolkit.runs import ticket_comments as RT


@pytest.fixture(scope="session")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyle("Fusion")
    return a


@pytest.fixture
def server():
    calls, plan = [], {"fail": set(), "slow": 0}

    class H(BaseHTTPRequestHandler):
        def _do(self):
            raw = self.rfile.read(int(self.headers.get("content-length", 0)))
            if self.path == "/login":
                good = b"right" in raw
                self._send(200 if good else 401,
                           {"access_token": "test-token"} if good else {"message": "Bad login"})
                return
            body = json.loads(raw)
            calls.append((self.command, self.path, body, self.headers.get("authorization")))
            time.sleep(plan["slow"])
            self._send(500 if any(f in json.dumps(body) for f in plan["fail"]) else
                       201 if self.command == "POST" else 204, {})

        def _send(self, code, data):
            out = b"" if code == 204 else json.dumps(data).encode()
            self.send_response(code)
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
        do_POST = do_PUT = _do

        def log_message(self, *_):
            pass
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    s.calls, s.plan, s.url = calls, plan, f"http://127.0.0.1:{s.server_port}"
    yield s
    s.shutdown()


class Wire(requests.adapters.BaseAdapter):
    """Answers every https request in memory, and remembers it."""

    def __init__(self):
        super().__init__()
        self.sent, self.plan = [], {}

    def send(self, r, **_):
        body = r.body or b""
        body = body if isinstance(body, str) else body.decode("utf8", "replace")
        self.sent.append((r.method, r.url, body))
        x = requests.Response()
        x.status_code, x.url, x.request = 200, r.url, r
        data = {}
        for part, answer in self.plan.items():
            if part in r.url or part in body:
                x.status_code, data = answer
        x._content = json.dumps(data).encode()
        return x

    def close(self):
        pass


@pytest.fixture
def wire():
    w = Wire()
    old = http.session.adapters["https://"]
    http.session.mount("https://", w)
    yield w
    http.session.mount("https://", old)


@pytest.fixture
def win(app, server, wire, tmp_path, monkeypatch):
    put = monkeypatch.setattr
    put(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    put(storage, "CMD_FILE", str(tmp_path / "commands.json"))
    for mod in (config, RB, RT, sys.modules["fleetx_toolkit.runs.sms"],
                sys.modules["fleetx_toolkit.runs.bulk_onboard"], io_utils):
        put(mod, "LOGS_DIR", str(tmp_path / "logs"), raising=False)
    put(QA, "ACCESS_FILE", str(tmp_path / "access.json"))
    put(RB, "LOGIN_URL", server.url + "/login")
    put(RT, "API_BASE", server.url)
    for mod in (RB, QW):
        put(mod, "load_access", dict)
        put(mod, "clear_credentials", lambda: None)
    put(QW, "load_credentials", lambda: ("", ""))
    put(QW, "load_bearer_token", lambda e: "")
    put(QW, "check_update", lambda: None)
    put(RB, "save_credentials", lambda *a: None)
    put(RB, "save_bearer_token", lambda *a: None)
    put(RB, "is_authorized", lambda e: True)
    put(RB, "is_admin", lambda e: True)
    put(QW, "allowed_tabs_for", lambda e: list(config.CONTROLLABLE_TABS))
    put(access_control, "allowed_tabs_for", lambda e: [])
    put(QA, "fetch_remote_access", lambda: {"ana@fleetx.io": ["Tickets"], "raj@fleetx.io": []})
    put(QA, "load_gh_token", lambda: "gh")
    put(QS, "load_gh_token", lambda: "gh")
    put(QS, "load_sms_login", lambda: ("", ""))
    put(QS, "load_sms_token", lambda: "sms-token")
    put(storage, "load_sms_token", lambda: "sms-token")
    put(RU, "save_sms_login", lambda *a: None)
    put(RU, "clear_sms_login", lambda: None)
    put(A, "load_store", lambda: None)
    put(state, "user_email", "")
    real_sleep = time.sleep
    put(RB.time, "sleep", lambda s: real_sleep(min(s, .002)
                                               if threading.current_thread() is not
                                               threading.main_thread() else s))
    asked = []
    put(dialogs.messagebox, "_show", classmethod(
        lambda cls, title, text, yes="OK", no=None: asked.append((title, text)) or cls.answer))
    put(dialogs.messagebox, "answer", True, raising=False)
    # a label written from a run's own thread is a crash waiting to happen
    real_config = W.Status.config

    def checked(self, *a, **k):
        assert threading.current_thread() is threading.main_thread()
        return real_config(self, *a, **k)
    put(W.Status, "config", checked)
    w = QW.Window()
    w.asked = asked
    w.resize(1440, 900)
    w.show()
    yield w
    w._busy = False
    w.close()
    w.deleteLater()
    app.processEvents()


def wait(cond, secs=20):
    end = time.time() + secs
    while not cond():
        assert time.time() < end, "timed out"
        QApplication.processEvents()
        time.sleep(.005)
    QApplication.processEvents()


def press(w, text):
    QApplication.processEvents()
    group = next((g for g, (_, _, tools) in getattr(w, "_groups", {}).items()
                  if text in tools), None)
    if group and group != w._open_group:     # a closed list: open it first, as a person would
        QTest.mouseClick(w._groups[group][0], Qt.LeftButton)
        QApplication.processEvents()
    b = next(b for b in w.findChildren(QPushButton) if b.text() == text and b.isVisible())
    QTest.mouseClick(b, Qt.LeftButton)


def sign_in(w, password="right"):
    if not hasattr(w, "email_var"):
        press(w, "FleetX Tools")
    w.email_var.set("someone@example.com")
    w.pass_var.set(password)
    press(w, "Login")
    wait(lambda: not w._logging_in)
    if w.stack:
        w._open("Ticket Comments")


def fill(w, ids, comment):
    a, b = w.stack.currentWidget().findChildren(QPlainTextEdit)
    a.setPlainText(ids)
    b.setPlainText(comment)


def finished(w):
    return lambda: not w._busy and w.log_panel.state.text() in ("Finished", "Stopped")


def test_sign_in_right_and_wrong(win):
    sign_in(win, "wrong")
    assert win.token is None and "401" in win.login_status.label.text()
    sign_in(win)
    assert win.token == "test-token" and win.log_panel is not None


def test_comment_then_reassign_and_result_file(win, server, tmp_path):
    sign_in(win)
    server.plan["fail"] = {"435789"}
    fill(win, "435793, 435789\n435786", "Line one\nLine two")
    win.tc_reassign.set(True)
    win.tc_assignee.set("881902")
    press(win, "Post Comments")
    wait(finished(win))
    posts = [c for c in server.calls if c[0] == "POST"]
    puts = [c for c in server.calls if c[0] == "PUT"]
    assert len(posts) == 3
    assert "435789" not in json.dumps(puts) and len(puts) == 2   # failed one never moves
    assert all(c[3] == "Bearer test-token" for c in server.calls)
    p = win.log_panel
    assert (p.done, p.failed, p.total) == (2, 1, 3)
    assert not p.stop.isEnabled()
    f = list((tmp_path / "logs").glob("ticket_comments_*.xlsx"))
    assert len(f) == 1 and openpyxl.load_workbook(f[0]).active.max_row == 4


def test_dry_run_and_no_send_nothing(win, server):
    sign_in(win)
    fill(win, "1 2 3", "Hello")
    win.tc_dry.set(True)
    press(win, "Post Comments")
    wait(finished(win))
    win.tc_dry.set(False)
    dialogs.messagebox.answer = False
    press(win, "Post Comments")
    wait(finished(win))
    assert server.calls == []


def test_stop_and_one_run_at_a_time(win, server):
    sign_in(win)
    server.plan["slow"] = .1
    fill(win, " ".join(str(n) for n in range(1, 41)), "Hello")
    press(win, "Post Comments")
    wait(lambda: len(server.calls) >= 2)
    press(win, "Post Comments")
    assert win.asked[-1][0] == "Busy"
    press(win, "STOP")
    wait(finished(win))
    assert len(server.calls) < 40 and win.log_panel.state.text() == "Stopped"


def test_excel_mode(win, server, tmp_path):
    sign_in(win)
    wb = openpyxl.Workbook()
    wb.active.append(["ticketId", "comment", "assignTo"])
    wb.active.append([11, "First", 77])
    wb.active.append([12, "Second", None])
    wb.save(tmp_path / "in.xlsx")
    press(win, "Excel: a comment per ticket")
    win.tc_path.set(str(tmp_path / "in.xlsx"))
    win.tc_reassign.set(True)
    press(win, "Post Comments")
    wait(finished(win))
    assert [c[0] for c in server.calls] == ["POST", "PUT", "POST"]


def _sizes(w):
    return [(type(x).__name__, x.geometry().getRect(), x.font().pixelSize())
            for x in w.findChildren(QWidget) if x.isVisible()]


def test_zoom_every_level_up_and_down_is_exact(win):
    sign_in(win)
    win.resize(1440, 900)
    win._zoom_to(.7)
    up = {}
    while True:
        QTest.qWait(5)
        up[ST.zoom()] = _sizes(win)
        if not win.zoom_in.isEnabled():
            break
        press(win, "A+")
    assert len(up) == 12
    while win.zoom_out.isEnabled():
        press(win, "A−")
        QTest.qWait(5)
        assert _sizes(win) == up[ST.zoom()], f"differs at {ST.zoom()}"
    heights = [next(s[2] for s in v if s[0] == "QLineEdit") for v in up.values()]
    assert heights == sorted(heights) and heights[-1] > 2 * heights[0]


def test_zoom_theme_and_other_settings_survive_saving(win):
    config.save_settings({"last_email": "a@b.c", "something": 1})
    sign_in(win)
    win._zoom_to(1.3)
    win.set_theme("classic")
    win._open("Settings")
    press(win, "Save settings")
    s = config.load_settings()
    assert (s["ui_scale"], s["ui_theme"], s["something"]) == (1.3, "classic", 1)
    again = QW.Window()
    assert ST.zoom() == 1.3 and again._theme == "classic"
    again.deleteLater()


@pytest.mark.parametrize("bad", ["x", None, "nan", 99, -4])
def test_bad_saved_zoom_is_ignored(bad):
    assert ST.ZOOM_MIN <= ST.set_zoom(bad) <= ST.ZOOM_MAX
    ST.set_zoom(1)


def test_zoom_buttons_visible_in_smallest_window(win):
    sign_in(win)
    win.resize(820, 560)
    win._zoom_to(1.8)
    QTest.qWait(20)
    for b in (win.zoom_out, win.log_panel.stop):
        r = b.rect()
        assert win.rect().contains(b.mapTo(win, r.topLeft()))
        assert win.rect().contains(b.mapTo(win, r.bottomRight()))
        assert not b.visibleRegion().isEmpty()


def test_long_log_stays_capped_and_quick(win):
    sign_in(win)
    t = time.time()
    for n in range(5000):
        win.log(f"[{n + 1}/5000] #{n} comment ✓ (201)", "ok")
    QApplication.processEvents()
    assert win.log_panel.box.document().blockCount() <= win.log_panel.MAX_LINES
    assert time.time() - t < 15


# ── every tool: open its page, fill it, press its button, see what is sent ──

TOOLS = [
    ("Device Add", "cam_src", "111\n222", "Add Devices", 2, "POST", "/api/v1/devices/"),
    ("SIM Inventory", "simi_src", "8991\n8992", "Add SIMs to Inventory", 2, "POST",
     "/api/v1/inventory/sim"),
    ("Vehicle-Device Map", "map_src", "1,2\n3,4", "Map Devices to Vehicles", 2, "POST",
     "/api/v1/vehicles/device"),
    ("SensorType", "sens_src", "5", "Update SensorType", 2, "PATCH", "/vehicles"),
    ("Send Command", "cmd_src", "1\n2\n3", "Send Command to All", 3, "POST",
     "/trigger/sendcommands"),
    ("Sequential 2-Phase", "seq_src", "1\n2", "Run 2-Phase Sequence", 4, "POST",
     "/trigger/sendcommands"),
    ("Assets", "asset_src", "101\n102", "Add Assets", 2, "POST", "/api/v1/assets"),
    ("Assets", "asset_src", "101\n102", "Update Supplier", 1, "PATCH", "/assets/update"),
    ("Asset Assign/Attach", "aa_src", "101,9\n102,8", "Assign to Account", 2, "PUT",
     "/assets/account"),
    ("Asset Assign/Attach", "at_src", "101,3,9", "Attach to Vehicle", 1, "POST",
     "/assets/attach"),
]


@pytest.mark.parametrize("tool,src,ids,button,count,method,path", TOOLS)
def test_each_tool_sends_its_requests(win, wire, tool, src, ids, button, count, method, path):
    sign_in(win)
    press(win, tool)
    getattr(win, src)["paste"].set(ids)
    press(win, button)
    wait(finished(win))
    assert len(wire.sent) >= 1, win.log_panel.box.toPlainText()
    assert wire.sent[-1][0] == method and path in wire.sent[-1][1]
    if path != "/assets/update":          # that one sends a single list
        assert len(wire.sent) == count
    assert win.log_panel.failed == 0


def test_add_assets_sends_a_dhanuka_lock(win, wire):
    sign_in(win)
    press(win, "Assets")
    win.asset_src["paste"].set("101\n102")
    press(win, "Dhanuka lock")
    press(win, "Add Assets")
    wait(finished(win))
    assert [json.loads(b) for _, _, b in wire.sent] == [
        {"assetId": n, "name": "Dhanuka_Lock", "supplier": "DHANUKA_API",
         "model": "SAFE_BUDDY_V7", "type": "WELDED_LOCK", "productId": n,
         "status": "ACTIVE"} for n in (101, 102)]


def test_add_assets_fuel_sensor_request_is_unchanged(win, wire):
    sign_in(win)
    press(win, "Assets")
    press(win, "Dhanuka lock")
    press(win, "Fuel sensor")
    win.asset_src["paste"].set("101")
    press(win, "Add Assets")
    wait(finished(win))
    assert json.loads(wire.sent[0][2]) == {
        "assetId": 101, "name": 101, "supplier": "CLIENT", "model": "ESCORT_TDBLE",
        "type": "FUEL_SENSOR", "productId": 101, "status": "ACTIVE",
        "issuedToUserId": 14203}


def test_add_assets_stops_on_a_bad_user_id(win, wire, monkeypatch):
    sign_in(win)
    press(win, "Assets")
    shown = []
    monkeypatch.setattr(win, "_ui_error", lambda *a: shown.append(a))
    win.asset_src["paste"].set("101")
    win.asset_user.set("abc")
    press(win, "Add Assets")
    wait(lambda: shown)
    assert not wire.sent


def excel(path, *rows):
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    wb.save(path)
    return str(path)


def test_device_register_and_sim_update_from_excel(win, wire, tmp_path):
    sign_in(win)
    press(win, "Device Add")
    win.reg_path.set(excel(tmp_path / "a.xlsx", ["id", "device_type", "sim", "serial_number"],
                           [86001, "FMB920", "s1", "n1"]))
    press(win, "Register")
    wait(finished(win))
    assert json.loads(wire.sent[0][2])["deviceSupplier"] == "CLIENT"
    wire.sent.clear()
    wire.plan["/devices/"] = (200, {"id": 1, "sim": "old", "keep": "me"})
    press(win, "SIM Update")
    win.simu_path.set(excel(tmp_path / "b.xlsx", ["device_id", "sim", "mobile"], [1, "new", None]))
    press(win, "Update SIM Mapping")
    wait(finished(win))
    assert [s[0] for s in wire.sent] == ["GET", "PUT"]
    sent = json.loads(wire.sent[1][2])
    assert sent["sim"] == "new" and sent["keep"] == "me"


def test_tickets_follow_the_order_on_screen(win, wire):
    sign_in(win)
    press(win, "Tickets")
    second = win.assignee_order[1]
    win._assignee_rows[second].up.click()
    assert win.assignee_order[0] == second and not win._assignee_rows[second].up.isEnabled()
    first = win.assignee_order[1]
    for name, n in ((second, "2"), (first, "rest")):
        win.assignee_pick[name]["on"].set(True)
        win.assignee_pick[name]["count"].set(n)
    win.tick_src["paste"].set("1\n2\n3")
    press(win, "Assign Tickets")
    wait(finished(win))
    got = [json.loads(s[2])["assignedToId"] for s in wire.sent]
    assert got == [win.assignee_pick[second]["id"]] * 2 + [win.assignee_pick[first]["id"]]


def opened(w):
    return [g for g, (_, tools_box, _) in w._groups.items() if tools_box.isVisible()]


def test_menu_headings_open_and_close_their_lists(win):
    sign_in(win)
    QApplication.processEvents()
    assert opened(win) == ["Tickets"]
    page = win.stack.currentWidget()
    head = win._groups["SIMs"][0]
    QTest.mouseClick(head, Qt.LeftButton)
    assert opened(win) == ["SIMs"] and win.stack.currentWidget() is page
    assert win.nav["SIM Inventory"].isVisible() and win.nav["SIM Update"].isVisible()
    assert win._groups["Tickets"][0].property("here") and not head.property("here")
    QTest.mouseClick(head, Qt.LeftButton)
    assert opened(win) == []
    for group, (head, _, tools) in list(win._groups.items()):
        if head.isVisible():
            QTest.mouseClick(head, Qt.LeftButton)
            assert opened(win) == [group]
            assert head.fontInfo().pixelSize() > win.nav[tools[0]].fontInfo().pixelSize()


def test_dry_run_in_settings_stops_every_tool(win, wire):
    sign_in(win)
    win.dry_run_var.set(True)
    press(win, "Send Command")
    win.cmd_src["paste"].set("1\n2")
    press(win, "Send Command to All")
    wait(finished(win))
    assert wire.sent == []


def test_command_library_add_and_delete_reach_every_list(win, monkeypatch):
    sign_in(win)
    win._open("Send Command")
    win._open("Sequential 2-Phase")
    n = len(win.commands)
    chosen = win.p2_pick.currentText()

    def use(d):
        d.show()
        a, b = [x for x in d.findChildren(QLineEdit)][:2]
        a.setText("MY_CMD")
        b.setText("abcdef123456")
        press(d, "Add")
        assert len(win.commands) == n + 1
        assert win.cmd_pick.count() == win.p1_pick.count() == n + 1
        assert win.p2_pick.currentText() == chosen
        d.findChild(QListWidget).setCurrentRow(n)
        press(d, "Delete selected")
        return 1
    monkeypatch.setattr(W.Dialog, "exec", use)
    press(win, "Add or manage commands")
    assert len(win.commands) == n and win.p2_pick.currentText() == chosen


# ── Bulk Onboard ──

def test_bulk_grid_filter_retry_and_counts(win, wire, monkeypatch):
    sign_in(win)
    press(win, "Bulk Onboard")
    monkeypatch.setattr(win, "_bo_ask", lambda rows: True)
    wire.plan["777"] = (500, {})
    win.bo_src["paste"].set("1,2,3\n777,5,3\n8,9,3")
    press(win, "Run Bulk Onboard")
    wait(finished(win))
    assert len(wire.sent) == 5 + 1 + 5
    t = win.bo_table
    assert t.item(1, 3).text() == "FAILED 500" and t.item(1, 4).text().startswith("SKIPPED")
    p = win.log_panel
    assert (p.done, p.failed, p.total) == (2, 1, 3)
    win.bo_filter.set("failed")
    assert [t.isRowHidden(r) for r in range(3)] == [True, False, True]
    win._bo_copy_failed()
    assert QApplication.clipboard().text() == "777"
    wire.plan.clear()
    wire.sent.clear()
    press(win, "Retry failed")
    wait(finished(win))
    assert len(wire.sent) == 5 and (p.done, p.failed) == (3, 0)
    # a second batch must never touch the rows of the first
    wire.sent.clear()
    win.bo_src["paste"].set("41,42,43")
    press(win, "Run Bulk Onboard")
    wait(finished(win))
    assert len(wire.sent) == 5 and all("41" in s[2] or "41" in s[1] for s in wire.sent)
    assert t.rowCount() == 1


@pytest.mark.parametrize("answer,calls", [(False, 0), ("dry", 0)])
def test_bulk_check_can_stop_the_run(win, wire, monkeypatch, answer, calls):
    sign_in(win)
    press(win, "Bulk Onboard")
    monkeypatch.setattr(win, "_bo_ask", lambda rows: answer)
    win.bo_src["paste"].set("1,2,3")
    press(win, "Run Bulk Onboard")
    wait(finished(win))
    assert len(wire.sent) == calls


def test_bulk_check_needs_the_tick_for_several_accounts(win, monkeypatch):
    sign_in(win)
    press(win, "Bulk Onboard")
    seen = []

    def use(d):
        d.show()
        go = next(b for b in d.findChildren(QPushButton) if b.text() == "Run 2 row(s)")
        seen.append(go.isEnabled())
        d.findChild(W.Check).click()
        seen.append(go.isEnabled())
        go.click()
        return 1
    monkeypatch.setattr(W.Dialog, "exec", use)
    rows = [{"device_id": i, "vehicle_id": i, "account_id": i, "device_type": "X"}
            for i in (1, 2)]
    assert win._bo_ask(rows) is True and seen == [False, True]


# ── SMS sign in, SMS Command, Messaging, SMS Users ──

STORE = {"users": {}}


def sms_in(w, monkeypatch, admin=True):
    store = A.apply_user_change(STORE, "set", "boss@fleetx.io", password="pw", admin=admin)
    monkeypatch.setattr(A, "load_store", lambda: store)
    w._sms_email.set("boss@fleetx.io")
    w._sms_pass.set("pw")
    press(w, "Login")
    wait(lambda: w._sms_authed)


def test_app_opens_on_sms_and_works_without_a_fleetx_sign_in(win, wire, monkeypatch):
    assert win.stack is None
    win._sms_email.set("x@fleetx.io")
    win._sms_pass.set("bad")
    press(win, "Login")
    wait(lambda: "Could not reach" in win._sms_login_status.label.text())
    sms_in(win, monkeypatch, admin=False)
    assert set(win.nav) == {"SMS Command", "Messaging", "SMS Users"}
    assert win.nav["SMS Users"].isHidden() and win.token is None
    wire.plan["sms.php"] = (200, {"code": "0", "id": 7})
    wire.plan["outbox_sms"] = (200, {"code": 0, "data": [
        {"id": 7, "send": 1, "delivered": 1, "is_send": 1, "is_delivered": 1}]})
    win.sms_numbers.set("9876543210")
    win.sms_msg.set("getgps")
    win.sms_track_timeout.set("0.25")
    monkeypatch.setattr(M, "parse_outbox_status", lambda j: {7: M.SENT_DELIVERED})
    press(win, "Send SMS")
    wait(finished(win))
    assert win.sms_table.rowCount() == 1
    assert win.sms_table.item(0, 4).text() == M.STATUS_LABEL[M.SENT_DELIVERED]
    press(win, "Sign out")
    assert win.stack is None


def test_sms_inside_the_toolkit_asks_for_its_own_sign_in(win, monkeypatch):
    sign_in(win)
    press(win, "Messaging")
    assert win.stack.currentWidget().property("tool") == "SMS sign in"
    sms_in(win, monkeypatch)
    assert win.stack.currentWidget().property("tool") == "Messaging"
    assert win.log_panel.isHidden() and not win.nav["SMS Users"].isHidden()
    press(win, "Tickets")
    assert not win.log_panel.isHidden()
    press(win, "SMS Command")
    press(win, "Sign out")
    assert win.stack.currentWidget().property("tool") == "SMS sign in"
    assert win.nav["SMS Users"].isHidden()


def test_stop_stays_in_reach_when_the_log_is_hidden(win, server, monkeypatch):
    sign_in(win)
    server.plan["slow"] = .05
    fill(win, " ".join(map(str, range(1, 41))), "Hello")
    press(win, "Post Comments")
    press(win, "Messaging")
    press(win, "STOP current run")
    wait(finished(win))
    assert not win.stop_btn.isVisible() and len(server.calls) < 40


def chat(w, phones, each=2):
    M.add_messages(w._msg_threads, [
        {"id": i * 100 + k, "phone": f"+91980000{i:04d}", "msg": f"m{k}",
         "date": f"2026-12-26 12:{k % 60:02d}:00"} for i in range(phones) for k in range(each)],
        "in")
    w._msg_refresh_conv_list()


def test_messaging_reply_status_and_search(win, wire, monkeypatch):
    sms_in(win, monkeypatch)
    press(win, "Messaging")
    chat(win, 3)
    rect = win._msg_view.visualRect(win._msg_model.index(1))
    QTest.mouseClick(win._msg_view.viewport(), Qt.LeftButton, pos=rect.center())
    phone = win._msg_active_phone
    assert phone and phone in win.msg_thread_lbl.label.text()
    wire.plan["sms.php"] = (200, {"code": "0", "id": 55})
    win.msg_reply.set("hello there")
    press(win, "Send")
    assert "hello there" in win.msg_thread_box.toPlainText() and win.msg_reply.get() == ""
    wait(lambda: 55 in win._msg_pending_status)
    win._msg_apply_status({55: M.SENT_DELIVERED})
    assert M.STATUS_LABEL[M.SENT_DELIVERED] in win.msg_thread_box.toPlainText()
    win.msg_search.set(phone[-4:])
    assert win._msg_model.rowCount() == 1


def test_messaging_start_poll_stop(win, wire, monkeypatch):
    sms_in(win, monkeypatch)
    press(win, "Messaging")
    monkeypatch.setattr(M, "parse_inbox", lambda j: [
        {"id": 5, "phone": "+911", "msg": "hi", "date": "2026-12-26 10:00:00"}])
    press(win, "▶ Start")
    wait(lambda: win._msg_model.rowCount() == 1)
    assert "Watching" in win.msg_status.label.text()
    press(win, "⏸ Stop")
    assert win.msg_status.label.text() == "Stopped"
    monkeypatch.setattr(win, "MSG_IDLE_TIMEOUT", -1, raising=False)
    press(win, "▶ Start")
    assert "Auto-stopped" in win.msg_status.label.text() and not win._msg_polling


def test_messaging_keeps_the_place_and_stays_quick(win, monkeypatch):
    """The list and thread once froze the window with many conversations."""
    sms_in(win, monkeypatch)
    press(win, "Messaging")
    chat(win, 500)
    win._msg_open_phone("+919800000001")
    chat_box, bar = win.msg_thread_box, win._msg_view.verticalScrollBar()
    QApplication.processEvents()
    bar.setValue(400)
    widgets = len(win.findChildren(QWidget))
    t = time.time()
    for n in range(100):
        win._msg_ingest([{"id": 90000 + n, "phone": "+919800000001", "msg": f"new {n}",
                          "date": f"2026-12-26 13:{n % 60:02d}:00"}])
        QApplication.processEvents()
    assert time.time() - t < 15
    assert len(win.findChildren(QWidget)) == widgets
    assert bar.value() == 400
    chat_box.verticalScrollBar().setValue(3)          # reading older messages
    win._msg_ingest([{"id": 99999, "phone": "+919800000001", "msg": "later",
                      "date": "2026-12-26 14:00:00"}])
    assert chat_box.verticalScrollBar().value() == 3


def test_new_message_to_several_numbers(win, wire, monkeypatch):
    sms_in(win, monkeypatch)
    press(win, "Messaging")

    def use(d):
        d.show()
        d.findChild(QLineEdit).setText("+919800000001, +919800000002")
        d.findChild(QPlainTextEdit).setPlainText("hello")
        press(d, "Send")
        return 1
    monkeypatch.setattr(W.Dialog, "exec", use)
    press(win, "New message")
    wait(lambda: len([s for s in wire.sent if s[0] == "POST"]) == 2)
    assert win._msg_model.rowCount() == 2


def test_sim_battery_and_offline_marks(win, monkeypatch):
    sms_in(win, monkeypatch)
    win._open("Messaging")
    win._open("SMS Command")
    first = config.SEMYSMS_SIM_NAMES[0]
    status = {config.sim_id_for_name(first): {"online": False, "battery": 40}}
    monkeypatch.setattr(QS.DS.device_status, "_data", status)
    win._sim_apply_status()
    assert "OFFLINE" in win.sms_sim.get() and "OFFLINE" in win._msg_sim_cb.currentText()
    assert win.sms_sim_state.label.text() == "● OFFLINE"
    assert config.sim_id_for_name(win.sms_sim.get()) == config.sim_id_for_name(first)


def test_sms_users_add_reset_delete(win, monkeypatch):
    sms_in(win, monkeypatch)
    press(win, "SMS Users")
    pushed, shown = [], []
    monkeypatch.setattr(A, "push_store", lambda s, t: (pushed.append(s), (True, "ok"))[1])
    monkeypatch.setattr(win, "_sms_show_credentials_once", lambda e, p: shown.append((e, p)))
    win._sms_new_email.set("New@fleetx.io")
    win._sms_new_pw.set("secret1")
    press(win, "Save user")
    wait(lambda: shown)
    assert shown == [("new@fleetx.io", "secret1")]
    lst = win._sms_user_list
    lst.setCurrentRow(1)
    assert win._sms_admin_selected_email() == "new@fleetx.io"
    press(win, "Delete user")
    wait(lambda: len(pushed) == 2)
    wait(lambda: lst.count() == 1)
    assert "new@fleetx.io" not in pushed[-1]["users"]


# ── User Access and Update ──

def test_access_grid_edit_and_save(win, monkeypatch):
    sign_in(win)
    press(win, "User Access")
    wait(lambda: win._matrix.rowCount() == 2)
    saved = []
    monkeypatch.setattr(RA, "push_access_to_gist",
                        lambda rules, tok: (saved.append(rules), (True, "Saved."))[1])
    m = win._matrix
    at = m.visualRect(m.model().index(1, 0)).center()
    QTest.mouseClick(m.viewport(), Qt.LeftButton, pos=at)
    win.new_user_var.set("zed@fleetx.io")
    press(win, "Add user")
    assert m.rowCount() == 3
    press(win, "Save all changes")
    wait(lambda: "Saved" in win.access_status.label.text())
    assert saved == [{"ana@fleetx.io": ["Tickets"], "raj@fleetx.io": ["Device Add"],
                      "zed@fleetx.io": []}]


def test_access_cannot_be_saved_when_nothing_was_loaded(win, monkeypatch):
    monkeypatch.setattr(QA, "fetch_remote_access", lambda: None)
    sign_in(win)
    press(win, "User Access")
    wait(lambda: "Could not load" in win.access_status.label.text())
    assert not win._access_edit[2].isEnabled() and win._access_reload.isEnabled()


def test_update_button_appears_and_starts_the_update(win, monkeypatch):
    monkeypatch.setattr(QW, "check_update", lambda: ("9.9", "https://x/y.exe", "abc"))
    sign_in(win)
    wait(lambda: win.update_btn.isVisible())
    press(win, "Update to v9.9")
    assert win.asked[-1][0] == "Update"               # from source it only explains


def test_only_granted_tools_are_listed(win, monkeypatch):
    monkeypatch.setattr(RB, "is_admin", lambda e: False)
    monkeypatch.setattr(QW, "allowed_tabs_for", lambda e: ["Tickets"])
    sign_in_plain(win)
    assert set(win.nav) == {"Tickets", "SMS Command", "Messaging", "SMS Users", "Settings"}
    monkeypatch.setattr(QW, "allowed_tabs_for", lambda e: [])
    press(win, "Logout")
    sign_in_plain(win)
    assert win.stack.currentWidget().property("tool") == "No access"


def sign_in_plain(w):
    if not hasattr(w, "email_var"):
        press(w, "FleetX Tools")
    w.email_var.set("someone@example.com")
    w.token_var.set("Bearer abc")
    press(w, "Use Token")
    wait(lambda: not w._logging_in)


def test_no_tkinter_left():
    assert not [m for m in sys.modules if m.startswith("tkinter")]


@pytest.mark.parametrize("palette", [ST.DARK, ST.LIGHT])
def test_text_is_readable_on_every_surface(palette):
    def lum(h):
        v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        v = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in v]
        return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]

    def ratio(a, b):
        a, b = sorted((lum(palette[a]), lum(palette[b])))
        return (b + .05) / (a + .05)
    for surface in ("bg", "side", "panel", "field"):
        for ink in ("ink", "dim", "ok", "bad", "info", "warn"):
            assert ratio(ink, surface) >= 4.5, (ink, surface)
    assert ratio("acc_ink", "acc") >= 4.5 and ratio("fline", "panel") >= 1.8


def test_self_test_opens_and_closes(app, monkeypatch, wire):
    """The release build runs this on the finished exe."""
    class One:                              # a process can only have one QApplication
        instance = staticmethod(lambda: app)

        def __new__(cls, argv):
            return app
    monkeypatch.setattr(QW, "QApplication", One)
    monkeypatch.setattr(sys, "argv", ["x", "--self-test"])
    assert QW.main() == 0 and wire.sent == []
