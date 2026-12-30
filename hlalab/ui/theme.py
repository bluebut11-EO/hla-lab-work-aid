"""Colors, fonts and the style sheet."""
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QIcon, QPalette

ASSETS = (Path(__file__).resolve().parents[1] / "assets").as_posix()

INK, MUTED, LINE, SURFACE, PAGE = "#1b2733", "#5c6b7a", "#dbe2e9", "#ffffff", "#f3f6f9"
ACCENT, ACCENT_DARK, NAV = "#1f6aa5", "#17527f", "#14344c"
CHIPS = {  # state -> (background, text)
    "ordered": ("#e3effa", "#17527f"), "partial": ("#fff0d6", "#7a4a00"), "received": ("#ddf3e4", "#12602f"),
    "cancelled": ("#eceff2", "#5c6b7a"), "closed": ("#eceff2", "#5c6b7a"), "na": ("#f1f4f7", "#5c6b7a"),
    "pending": ("#fff0d6", "#7a4a00"), "pass": ("#ddf3e4", "#12602f"), "fail": ("#fbe0e0", "#9c1c1c"),
    "low": ("#fbe0e0", "#9c1c1c"), "ok": ("#ddf3e4", "#12602f"), "expired": ("#fbe0e0", "#9c1c1c"),
    "soon": ("#fff0d6", "#7a4a00"),
}

QSS = f"""
* {{ color: {INK}; }}
QMainWindow, QDialog, #page {{ background: {PAGE}; }}
QToolTip {{ background: {INK}; color: white; border: none; padding: 5px; }}
#nav {{ background: {NAV}; }}
#nav QLabel {{ color: #b9cad8; }}
#nav #brand {{ color: white; font-size: 16px; font-weight: 600; }}
#nav QPushButton {{ color: #d9e4ec; background: transparent; border: none; border-radius: 6px; padding: 9px 12px; text-align: left; }}
#nav QPushButton:hover {{ background: #20475f; }}
#nav QPushButton:checked {{ background: {ACCENT}; color: white; font-weight: 600; }}
#nav QPushButton:focus {{ border: 1px solid #8fc1e6; }}
#top {{ background: {SURFACE}; border-bottom: 1px solid {LINE}; }}
#title {{ font-size: 20px; font-weight: 600; }}
#h2 {{ font-size: 15px; font-weight: 600; }}
#muted {{ color: {MUTED}; }}
#error {{ color: #9c1c1c; }}
#banner {{ background: #fff0d6; border-bottom: 1px solid #eacb8f; }}
#banner QLabel {{ color: #6a4000; }}
#demo {{ background: #e3effa; border-bottom: 1px solid #b5d2ec; }}
#card {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: 8px; }}
#card:hover[link="true"] {{ border-color: {ACCENT}; }}
#kpi {{ font-size: 28px; font-weight: 600; }}
QPushButton {{ background: {SURFACE}; border: 1px solid #bfcad4; border-radius: 6px; padding: 7px 14px; }}
QPushButton:hover {{ background: #eef4f9; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #9aa6b1; background: #f1f4f6; border-color: {LINE}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT_DARK}; }}
QPushButton#primary:disabled {{ background: #b9cbd9; border-color: #b9cbd9; }}
QPushButton#seg {{ border-radius: 14px; padding: 5px 14px; }}
QPushButton#seg:checked {{ background: {NAV}; border-color: {NAV}; color: white; }}
QLineEdit, QComboBox, QDateEdit, QDoubleSpinBox, QSpinBox, QPlainTextEdit {{ background: white; border: 1px solid #bfcad4;
  border-radius: 6px; padding: 6px 8px; selection-background-color: {ACCENT}; selection-color: white; }}
QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QDoubleSpinBox:focus, QSpinBox:focus, QPlainTextEdit:focus {{ border: 1px solid {ACCENT}; }}
QLineEdit:disabled, QComboBox:disabled, QDateEdit:disabled {{ background: #f1f4f6; color: #8794a0; }}
QComboBox::drop-down, QDateEdit::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow, QDateEdit::down-arrow {{ image: url({ASSETS}/down.png); width: 10px; height: 10px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{ border: none; width: 22px; background: transparent; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({ASSETS}/up.png); width: 9px; height: 9px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({ASSETS}/down.png); width: 9px; height: 9px; }}
#warn {{ color: #7a4a00; background: #fff0d6; border-radius: 6px; padding: 7px 10px; }}
QTableView {{ background: white; border: 1px solid {LINE}; border-radius: 6px; gridline-color: transparent;
  alternate-background-color: #f8fafc; selection-background-color: #d5e7f6; selection-color: {INK}; }}
QTableView::item {{ padding: 0 6px; border-bottom: 1px solid #edf1f4; }}
QHeaderView::section {{ background: #eaf0f5; color: #3c4c5a; border: none; border-bottom: 1px solid {LINE}; padding: 7px 8px; font-weight: 600; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ padding: 8px 18px; border-bottom: 3px solid transparent; color: {MUTED}; }}
QTabBar::tab:selected {{ color: {ACCENT_DARK}; border-bottom-color: {ACCENT}; font-weight: 600; }}
QScrollArea {{ border: none; background: transparent; }}
QListWidget {{ background: white; border: 1px solid {LINE}; border-radius: 6px; }}
QListWidget::item {{ padding: 8px 10px; }}
QListWidget::item:selected {{ background: #d5e7f6; color: {INK}; }}
QSplitter::handle {{ background: transparent; height: 10px; }}
QStatusBar {{ background: {SURFACE}; border-top: 1px solid {LINE}; }}
"""


def apply(app):
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(["Segoe UI", "Malgun Gothic", "Noto Sans CJK KR", "Noto Sans"])
    font.setPointSizeF(10)
    app.setFont(font)
    p = QPalette()
    for role, c in ((QPalette.Window, PAGE), (QPalette.Base, SURFACE), (QPalette.AlternateBase, "#f8fafc"),
                    (QPalette.Text, INK), (QPalette.WindowText, INK), (QPalette.ButtonText, INK), (QPalette.Button, SURFACE),
                    (QPalette.Highlight, ACCENT), (QPalette.HighlightedText, "#ffffff"), (QPalette.PlaceholderText, "#7d8a96")):
        p.setColor(role, QColor(c))
    app.setPalette(p)
    app.setStyleSheet(QSS)
    app.setWindowIcon(QIcon(f"{ASSETS}/icon.png"))
