"""Updater rollback-safety (v3.11).

Regression tests for the real incident: antivirus quarantined the downloaded
.exe.new mid-swap, the old exe had already been deleted, and the user was left
with a broken install ("Failed to load Python DLL"). The swap must now refuse
to start unless the downloaded file is present and non-empty.
"""
import os
import tempfile

from fleetx_toolkit import updater as U


class TestSwapRefusesBadDownload:
    def test_missing_file_refused(self):
        ok, msg = U.apply_update_and_restart("/tmp/definitely_missing_9f8a7b.new")
        assert ok is False
        assert "quarantined" in msg or "missing" in msg

    def test_empty_file_refused(self):
        p = tempfile.mktemp(suffix=".new")
        open(p, "wb").close()
        try:
            ok, msg = U.apply_update_and_restart(p)
            assert ok is False
        finally:
            os.remove(p)


class TestVersionCompare:
    def test_ver_tuple(self):
        assert U._ver_tuple("3.11") == (3, 11)
        assert U._ver_tuple("3.9.5") == (3, 9, 5)

    def test_newer_versions_sort_correctly(self):
        # 3.11 must be treated as newer than 3.9 (not string-compared)
        assert U._ver_tuple("3.11") > U._ver_tuple("3.9")
        assert U._ver_tuple("3.10") > U._ver_tuple("3.9.5")
        assert U._ver_tuple("4.0") > U._ver_tuple("3.11")


class TestRelaunchEnvironment:
    """v4.1.2: the new exe inherited the old one's PyInstaller variables, looked
    for Python in the old temp folder and failed its first start."""

    def test_pyinstaller_markers_are_removed(self):
        env = U._relaunch_env({"PATH": "p", "_MEIPASS2": "x",
                               "_PYI_APPLICATION_HOME_DIR": "x", "_PYI_ARCHIVE_FILE": "x"})
        assert env == {"PATH": "p", "PYINSTALLER_RESET_ENVIRONMENT": "1"}

    def test_the_swap_uses_it(self, monkeypatch, tmp_path):
        exe, new = tmp_path / "app.exe", tmp_path / "app.exe.new"
        exe.write_bytes(b"old"); new.write_bytes(b"new")
        seen = {}
        monkeypatch.setenv("_PYI_ARCHIVE_FILE", "x")
        monkeypatch.setattr(U.sys, "executable", str(exe))
        monkeypatch.setattr(U.subprocess, "Popen", lambda *a, **k: seen.update(k))
        monkeypatch.setattr(U.os, "_exit", lambda code: None)
        U.apply_update_and_restart(str(new))
        assert "_PYI_ARCHIVE_FILE" not in seen["env"]
        assert seen["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
