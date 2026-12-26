"""
FleetX_Toolkit.py — entry point.
═════════════════════════════════════════════════════════════════════════════
Code lives in the fleetx_toolkit/ package:
  config.py          constants, paths, settings store
  state.py           runtime state (logged-in email)
  storage.py         secrets (Windows Credential Manager) + command library
  api_client.py      FleetX API headers
  io_utils.py        pasted-ID / curl / Excel parsing, result logs
  access_control.py  Gist-backed per-tab access rules
  updater.py         self-update (Gist meta -> GitHub Release exe)
  runs/              what each tool does: requests, retries, result files
  qt/                the screens (PySide6)
  dialogs.py         message boxes and file pickers used by runs/

Dependencies:  pip install -r requirements.txt
Run:           python FleetX_Toolkit.py
Build exe:     see .github/workflows/release.yml
═════════════════════════════════════════════════════════════════════════════
"""
import sys

from fleetx_toolkit.qt.window import main

if __name__ == "__main__":
    sys.exit(main())
