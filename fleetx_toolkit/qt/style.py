"""Colours, sizes and the stylesheet for the PySide6 interface.

Zoom: every size in the interface goes through px(). Qt already applies the
Windows display scaling, so the zoom level is the only factor used here. One
factor, one place: text, spacing and controls always grow together.
"""

DARK = dict(bg="#0E1011", side="#131517", panel="#17191B", field="#23272A",
            fline="#565D63", line="#2A2D30", ink="#ECEEEF", dim="#A7ADB2",
            acc="#19C37D", acc_hi="#2BD991", acc_ink="#04130B", sel="#1A2F25",
            ok="#4FD897", bad="#FF8A80", info="#8AB8F0", btn="#2A2F33",
            btn_hi="#363C41", off="#6F767B", warn="#F2B45C")
LIGHT = dict(bg="#F4F6F5", side="#E9ECEB", panel="#FFFFFF", field="#FFFFFF",
             fline="#8A9296", line="#D8DCDA", ink="#16191B", dim="#545B60",
             acc="#0A7F47", acc_hi="#096E3E", acc_ink="#FFFFFF", sel="#D2E8DC",
             ok="#0A7544", bad="#B3261E", info="#1D5FA8", btn="#E7EBE9",
             btn_hi="#DAE0DD", off="#8A9296", warn="#8A5300")

ZOOM_MIN, ZOOM_MAX, ZOOM_STEP = 0.7, 1.8, 0.1

_state = {"pal": DARK, "zoom": 1.0}


def pal():
    return _state["pal"]


def set_theme(name):
    # "classic" is the name the saved settings already use for the light look
    _state["pal"] = DARK if str(name).lower() == "dark" else LIGHT


def zoom():
    return _state["zoom"]


def set_zoom(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = 1.0
    if value != value:                      # NaN
        value = 1.0
    _state["zoom"] = round(min(ZOOM_MAX, max(ZOOM_MIN, value)), 2)
    return _state["zoom"]


def px(n):
    """A design size at the current zoom, in whole pixels, never below 1."""
    return max(1, int(round(n * _state["zoom"]))) if n else 0


UI_FONTS = '"Segoe UI", "Inter", sans-serif'
MONO_FONTS = '"Consolas", "DejaVu Sans Mono", monospace'


def sheet():
    p = pal()
    s = px
    return f"""
* {{ font-family: {UI_FONTS}; font-size: {s(14)}px; color: {p['ink']}; }}
QMainWindow, QDialog, #page, #pageBody {{ background: {p['bg']}; }}
QScrollArea {{ background: transparent; border: 0; }}
QLabel {{ background: transparent; }}
#side, #sideBody, #sideFoot, #log {{ background: {p['side']}; }}
#side {{ border-right: 1px solid {p['line']}; }}
#sideFoot {{ border-top: 1px solid {p['line']}; }}
#brand {{ font-size: {s(17)}px; font-weight: 700; }}
#h1 {{ font-size: {s(22)}px; font-weight: 600; }}
#h2 {{ font-size: {s(15)}px; font-weight: 600; }}
#lab {{ font-size: {s(13)}px; font-weight: 600; }}
#dim {{ font-size: {s(13)}px; color: {p['dim']}; }}
#small {{ font-size: {s(12)}px; color: {p['dim']}; }}
#okText {{ font-size: {s(13)}px; color: {p['ok']}; }}
#badText {{ font-size: {s(13)}px; color: {p['bad']}; }}
#warnText {{ font-size: {s(13)}px; color: {p['warn']}; }}
#infoText {{ font-size: {s(13)}px; color: {p['info']}; }}
#card {{ background: {p['panel']}; border: 1px solid {p['line']}; border-radius: {s(8)}px; }}
QPushButton {{ background: {p['btn']}; border: 1px solid {p['fline']};
  border-radius: {s(6)}px; padding: 0 {s(15)}px; min-height: {s(34)}px; }}
QPushButton:hover {{ background: {p['btn_hi']}; }}
QPushButton:focus {{ border: 2px solid {p['acc']}; padding: 0 {s(15) - 1}px;
  min-height: {s(34) - 2}px; }}
QPushButton:disabled {{ color: {p['off']}; border-color: {p['line']}; }}
QPushButton[kind="main"] {{ background: {p['acc']}; border-color: {p['acc']};
  color: {p['acc_ink']}; font-weight: 600; }}
QPushButton[kind="main"]:hover {{ background: {p['acc_hi']}; }}
QPushButton[kind="main"]:focus {{ border: 2px solid {p['ink']}; }}
QPushButton[kind="main"]:disabled {{ background: {p['btn']}; color: {p['off']};
  border-color: {p['line']}; }}
QPushButton[kind="stop"] {{ background: transparent; color: {p['bad']};
  border-color: {p['bad']}; }}
QPushButton[kind="stop"]:disabled {{ color: {p['off']}; border-color: {p['line']}; }}
QPushButton[kind="mini"] {{ font-size: {s(13)}px; padding: 0; min-height: {s(26)}px;
  min-width: {s(28)}px; }}
QPushButton[kind="mini"]:focus {{ min-height: {s(26) - 2}px; min-width: {s(28) - 2}px; }}
QPushButton[kind="nav"], QPushButton[kind="link"] {{ background: transparent;
  border: 0; text-align: left; color: {p['dim']}; }}
QPushButton[kind="nav"] {{ padding: 0 {s(10)}px; min-height: {s(30)}px; }}
QPushButton[kind="nav"]:hover {{ color: {p['ink']}; background: {p['btn']}; }}
QPushButton[kind="nav"]:checked {{ background: {p['sel']}; color: {p['ink']};
  font-weight: 600; }}
QPushButton[kind="nav"]:focus {{ border: 1px solid {p['acc']}; padding: 0 {s(10) - 1}px;
  min-height: {s(30) - 2}px; }}
QPushButton[kind="group"] {{ background: {p['btn_hi']}; border: 1px solid {p['line']};
  text-align: left; font-size: {s(16)}px; font-weight: 700; padding: 0 {s(10)}px;
  min-height: {s(36)}px; }}
QPushButton[kind="group"]:hover {{ background: {p['sel']}; }}
QPushButton[kind="group"][here="true"] {{ border-color: {p['acc']}; }}
QPushButton[kind="group"]:focus {{ border: 2px solid {p['acc']}; padding: 0 {s(10) - 1}px;
  min-height: {s(36) - 2}px; }}
QPushButton[kind="nav"]:disabled {{ color: {p['off']}; }}
QPushButton[kind="link"] {{ color: {p['ink']}; text-decoration: underline;
  font-size: {s(13)}px; padding: 0 {s(4)}px; min-height: {s(26)}px; }}
QPushButton[kind="link"]:focus {{ color: {p['acc']}; min-height: {s(26)}px; }}
#seg {{ background: {p['side']}; border: 1px solid {p['line']}; border-radius: {s(8)}px; }}
QPushButton[kind="seg"] {{ background: transparent; border: 0; color: {p['dim']};
  font-weight: 600; min-height: {s(30)}px; padding: 0 {s(14)}px; }}
QPushButton[kind="seg"]:checked {{ background: {p['btn_hi']}; color: {p['ink']}; }}
QPushButton[kind="seg"]:focus {{ border: 1px solid {p['acc']}; padding: 0 {s(14) - 1}px;
  min-height: {s(30) - 2}px; }}
QLineEdit, QPlainTextEdit {{ background: {p['field']}; border: 1px solid {p['fline']};
  border-radius: {s(6)}px; selection-background-color: {p['acc']};
  selection-color: {p['acc_ink']}; }}
QLineEdit {{ padding: 0 {s(10)}px; min-height: {s(34)}px; }}
QPlainTextEdit {{ padding: {s(6)}px; }}
QLineEdit:focus, QPlainTextEdit:focus {{ border: 1px solid {p['acc']}; }}
QLineEdit:disabled {{ color: {p['off']}; background: {p['panel']}; border-color: {p['line']}; }}
QPlainTextEdit[mono="true"] {{ font-family: {MONO_FONTS}; }}
#logBox {{ background: {p['side']}; border: 0; border-top: 1px solid {p['line']};
  border-radius: 0; font-family: {MONO_FONTS}; font-size: {s(13)}px; padding: {s(6)}px 0; }}
QComboBox {{ background: {p['field']}; border: 1px solid {p['fline']};
  border-radius: {s(6)}px; padding: 0 {s(28)}px 0 {s(10)}px; min-height: {s(34)}px;
  selection-background-color: {p['acc']}; selection-color: {p['acc_ink']}; }}
QComboBox:focus, QComboBox:on {{ border-color: {p['acc']}; }}
QComboBox:disabled {{ color: {p['off']}; background: {p['panel']}; border-color: {p['line']}; }}
QComboBox::drop-down {{ border: 0; width: {s(26)}px; }}
QComboBox::down-arrow {{ image: none; }}
QComboBox QLineEdit {{ background: transparent; border: 0; padding: 0; min-height: {s(30)}px; }}
QComboBox QAbstractItemView {{ background: {p['panel']}; border: 1px solid {p['fline']};
  outline: 0; selection-background-color: {p['sel']}; selection-color: {p['ink']}; }}
QComboBox QAbstractItemView::item {{ min-height: {s(30)}px; padding: 0 {s(8)}px; }}
QTableWidget, QListWidget, QListView, #thread {{ background: {p['panel']};
  border: 1px solid {p['line']}; border-radius: {s(6)}px; outline: 0;
  selection-background-color: {p['sel']}; selection-color: {p['ink']}; }}
QTableWidget::item {{ padding: 0 {s(8)}px; border-bottom: 1px solid {p['line']}; }}
QListWidget::item {{ min-height: {s(30)}px; padding: 0 {s(8)}px; }}
QTableWidget:focus, QListWidget:focus, QListView:focus {{ border-color: {p['acc']}; }}
QHeaderView, QTableCornerButton::section {{ background: {p['panel']}; border: 0; }}
QHeaderView::section {{ background: {p['panel']}; color: {p['dim']}; border: 0;
  border-bottom: 1px solid {p['fline']}; padding: 0 {s(8)}px; min-height: {s(32)}px;
  font-size: {s(12)}px; font-weight: 600; }}
QHeaderView::section:vertical {{ color: {p['ink']}; font-size: {s(13)}px; font-weight: 400;
  border-bottom: 1px solid {p['line']}; min-height: 0; }}
QTextEdit {{ background: {p['panel']}; }}
QToolTip {{ background: {p['panel']}; color: {p['ink']}; border: 1px solid {p['fline']}; }}
QCheckBox {{ background: transparent; spacing: {s(8)}px; }}
QProgressBar {{ background: {p['btn']}; border: 0; border-radius: {s(3)}px;
  min-height: {s(6)}px; max-height: {s(6)}px; }}
QProgressBar::chunk {{ background: {p['acc']}; border-radius: {s(3)}px; }}
QSplitter::handle {{ background: {p['line']}; }}
QSplitter::handle:hover {{ background: {p['acc']}; }}
QScrollBar:vertical {{ background: transparent; width: {s(12)}px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: {s(12)}px; margin: 0; }}
QScrollBar::handle {{ background: {p['fline']}; border-radius: {s(4)}px; margin: {s(2)}px; }}
QScrollBar::handle:vertical {{ min-height: {s(28)}px; }}
QScrollBar::handle:horizontal {{ min-width: {s(28)}px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
"""
