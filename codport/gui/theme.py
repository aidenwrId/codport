"""Dark theme for the desktop interface."""

from __future__ import annotations

BG = "#0e1116"
BG_PANEL = "#161b22"
BG_RAISED = "#1c2330"
BORDER = "#262d3a"
BORDER_SOFT = "#1e2530"
TEXT = "#e6edf3"
TEXT_DIM = "#8b949e"
TEXT_FAINT = "#6b7481"
ACCENT = "#4c8dff"
ACCENT_DIM = "#2f5fa8"

OK = "#3fb950"
WARN = "#d29922"
ERROR = "#f85149"
FATAL = "#ff6b6b"
INFO = "#58a6ff"
NOTE = "#8b949e"

SEVERITY_COLORS = {
    "Info": INFO,
    "Note": NOTE,
    "Warning": WARN,
    "Error": ERROR,
    "Fatal": FATAL,
}


def grade_color(score: float) -> str:
    if score >= 0.88:
        return OK
    if score >= 0.7:
        return "#8fc866"
    if score >= 0.5:
        return WARN
    return ERROR


STYLESHEET = f"""
QWidget {{
    background: {BG};
    color: {TEXT};
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}}
QMainWindow, QDialog {{ background: {BG}; }}

#Sidebar {{
    background: {BG_PANEL};
    border-right: 1px solid {BORDER};
}}
#SidebarTitle {{
    color: {TEXT};
    font-size: 15px;
    font-weight: 600;
    padding: 18px 16px 4px 16px;
}}
#SidebarSubtitle {{
    color: {TEXT_FAINT};
    font-size: 11px;
    padding: 0 16px 14px 16px;
}}
QListWidget#Nav {{
    background: transparent;
    border: none;
    outline: none;
    padding: 6px 8px;
}}
QListWidget#Nav::item {{
    padding: 9px 12px;
    border-radius: 6px;
    color: {TEXT_DIM};
}}
QListWidget#Nav::item:hover {{ background: {BG_RAISED}; color: {TEXT}; }}
QListWidget#Nav::item:selected {{
    background: {ACCENT_DIM};
    color: #ffffff;
    font-weight: 600;
}}

#Panel {{
    background: {BG_PANEL};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
#PanelTitle {{ font-size: 14px; font-weight: 600; color: {TEXT}; }}
#PageTitle {{ font-size: 21px; font-weight: 600; color: {TEXT}; }}
#PageSubtitle {{ color: {TEXT_DIM}; font-size: 12px; }}
#Dim {{ color: {TEXT_DIM}; }}
#Faint {{ color: {TEXT_FAINT}; font-size: 11px; }}
#Mono {{ font-family: "Cascadia Mono", "Consolas", monospace; font-size: 12px; }}

QPushButton {{
    background: {BG_RAISED};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 7px 14px;
    color: {TEXT};
}}
QPushButton:hover {{ background: #232b3a; border-color: #36405240; }}
QPushButton:disabled {{ color: {TEXT_FAINT}; background: #141922; }}
QPushButton#Primary {{
    background: {ACCENT};
    border: 1px solid {ACCENT};
    color: #ffffff;
    font-weight: 600;
}}
QPushButton#Primary:hover {{ background: #5c99ff; }}
QPushButton#Primary:disabled {{ background: {ACCENT_DIM}; color: #c8d6f0; }}

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {{
    background: {BG};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 6px 8px;
    selection-background-color: {ACCENT_DIM};
}}
QLineEdit:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{
    background: {BG_PANEL};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT_DIM};
}}

QTableWidget, QTreeWidget {{
    background: {BG};
    border: 1px solid {BORDER};
    border-radius: 8px;
    gridline-color: {BORDER_SOFT};
    alternate-background-color: #12171f;
}}
QHeaderView::section {{
    background: {BG_RAISED};
    color: {TEXT_DIM};
    border: none;
    border-bottom: 1px solid {BORDER};
    padding: 7px 8px;
    font-weight: 600;
}}
QTableWidget::item:selected, QTreeWidget::item:selected {{
    background: {ACCENT_DIM};
    color: #ffffff;
}}

QProgressBar {{
    background: {BG};
    border: 1px solid {BORDER};
    border-radius: 6px;
    height: 8px;
    text-align: center;
}}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #2b3442; border-radius: 5px; min-height: 28px; }}
QScrollBar::handle:vertical:hover {{ background: #3a4557; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #2b3442; border-radius: 5px; min-width: 28px; }}

QCheckBox::indicator {{
    width: 15px; height: 15px;
    border: 1px solid {BORDER};
    border-radius: 4px;
    background: {BG};
}}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

QSplitter::handle {{ background: {BORDER}; }}
QToolTip {{
    background: {BG_RAISED};
    color: {TEXT};
    border: 1px solid {BORDER};
    padding: 5px;
}}
"""
