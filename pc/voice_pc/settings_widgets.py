from collections import deque
import ctypes
from math import sin
import re
import sys

from PySide6.QtCore import (QEasingCurve, QPointF, QPropertyAnimation, QRect, QRectF, QSize, Qt,
                            QTimer, QVariantAnimation, Signal, Slot)
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen,
                           QSyntaxHighlighter, QTextCharFormat, QTextFormat)
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QFrame, QGraphicsOpacityEffect,
                               QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QSizePolicy,
                               QStackedWidget, QTextEdit, QVBoxLayout, QWidget)

PAPER = '#F3EFEA'
INK = '#111111'
WHITE = '#FFFFFF'
LIME = '#DAEF68'
LIME_SOFT = '#F1F7CC'
LIME_TEXT = '#4D6100'
LIME_ACCENT = '#7D9B00'
MINT = '#46ED93'
MINT_SOFT = '#E7FAF1'
MINT_TEXT = '#0F766E'
COBALT = '#609DFF'
COBALT_SOFT = '#EBF2FF'
COBALT_TEXT = '#1D5FD6'
INSET = '#F6F3EE'
EDITOR_BG = '#FAF8F5'
BORDER = '#E4DFD6'
TRACK = '#E8E3DA'
MUTED = '#6E6A62'
SUBTLE = '#545458'
SYNC_GREEN = '#16A34A'
ERROR_RED = '#C83E32'

FONT_UI = 'Microsoft YaHei UI'
FONT_MONO = 'Cascadia Mono'


def make_font(text, pixel_size, *, weight=QFont.Normal, mono=False):
    has_non_ascii = any(ord(ch) > 127 for ch in text)
    family = FONT_UI if (has_non_ascii or not mono) else FONT_MONO
    font = QFont(family)
    font.setPixelSize(pixel_size)
    font.setWeight(weight)
    font.setHintingPreference(QFont.PreferNoHinting)
    font.setStyleStrategy(QFont.PreferAntialias)
    return font

IDLE_BARS = tuple(
    0.16 + 0.72 * abs(sin(i * 0.24 + 0.5)) * (0.45 + 0.55 * abs(sin(i * 0.085 + 0.9)))
    for i in range(84)
)


def lerp_color(start_hex, end_hex, t):
    a, b = QColor(start_hex), QColor(end_hex)
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
        round(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


def set_windows_app_id(app_id='VoxIME.VoicePC'):
    if sys.platform != 'win32':
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def style_frameless_window(widget, border_hex='#DDD7CC'):
    if sys.platform != 'win32':
        return
    try:
        hwnd = int(widget.winId())
        dwm = ctypes.windll.dwmapi
        round_pref = ctypes.c_int(2)
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(round_pref), ctypes.sizeof(round_pref))
        color = QColor(border_hex)
        colorref = ctypes.c_int(color.red() | (color.green() << 8) | (color.blue() << 16))
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(colorref), ctypes.sizeof(colorref))
    except Exception:
        pass


def build_stylesheet():
    return f'''
    QDialog {{
        background: {PAPER};
        color: {INK};
        border: 1px solid #DDD7CC;
        font-family: "{FONT_UI}", "Segoe UI", sans-serif;
        font-size: 13px;
    }}
    QWidget#scrollContent {{
        background: transparent;
    }}
    QScrollArea {{
        background: transparent;
        border: none;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 4px 1px 4px 1px;
    }}
    QScrollBar::handle:vertical {{
        background: #D4CEC4;
        border-radius: 4px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: #B8B1A6;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: none;
        height: 0px;
    }}
    QFrame#card {{
        background: {WHITE};
        border: 1px solid #EAE5DC;
        border-radius: 22px;
    }}
    QFrame#floatingBar {{
        background: {WHITE};
        border: 1px solid #E5E0D7;
        border-radius: 23px;
    }}
    QFrame#insetPanel {{
        background: {INSET};
        border: 1px solid {BORDER};
        border-radius: 14px;
    }}
    QLabel#pageTitle {{
        color: {INK};
        font-size: 28px;
        font-weight: 700;
    }}
    QLabel#pageSubtitle {{
        color: {MUTED};
        font-size: 13px;
    }}
    QLabel#cardTitle {{
        color: {INK};
        font-size: 17px;
        font-weight: 700;
    }}
    QLabel#fieldLabel {{
        color: {SUBTLE};
        font-size: 12px;
        font-weight: 600;
    }}
    QLabel#mutedNote {{
        color: {MUTED};
        font-size: 12px;
    }}
    QLabel#monoTag {{
        color: {MUTED};
        font-family: "{FONT_MONO}", monospace;
        font-size: 11px;
        font-weight: 600;
    }}
    QLineEdit, QComboBox {{
        background: {INSET};
        color: {INK};
        border: 1px solid {BORDER};
        border-radius: 12px;
        padding: 7px 12px;
        min-height: 22px;
        font-size: 13px;
        outline: none;
        selection-background-color: {LIME};
        selection-color: {INK};
    }}
    QLineEdit:focus, QComboBox:focus {{
        border: 1.5px solid {INK};
        background: {WHITE};
        outline: none;
    }}
    QLineEdit[mono="true"], QComboBox[mono="true"] {{
        font-family: "{FONT_MONO}", "{FONT_UI}", monospace;
        font-size: 13px;
    }}
    QComboBox#presetSelector {{
        background: {PAPER};
        border: 1px solid #E2DDD3;
        border-radius: 15px;
        padding: 4px 24px 4px 10px;
        min-height: 22px;
        font-size: 12px;
        font-weight: 600;
    }}
    QComboBox::drop-down {{
        border: none;
        width: 24px;
    }}
    QComboBox::down-arrow {{
        image: none;
        width: 0px;
        height: 0px;
    }}
    QComboBox QAbstractItemView {{
        background: {WHITE};
        color: {INK};
        border: 1px solid {BORDER};
        border-radius: 10px;
        padding: 4px;
        outline: none;
        selection-background-color: {LIME};
        selection-color: {INK};
    }}
    QPlainTextEdit {{
        background: {EDITOR_BG};
        color: {INK};
        border: 1px solid {BORDER};
        border-radius: 14px;
        padding: 8px 10px;
        font-family: "{FONT_MONO}", "{FONT_UI}", monospace;
        font-size: 13px;
        outline: none;
        selection-background-color: {LIME};
        selection-color: {INK};
    }}
    QPlainTextEdit:focus {{
        border: 1.5px solid {INK};
    }}
    QPushButton, QAbstractButton {{
        outline: none;
    }}
    QPushButton {{
        background: {PAPER};
        color: {INK};
        border: 1px solid #E2DDD3;
        border-radius: 15px;
        min-height: 30px;
        padding: 0px 14px;
        font-size: 13px;
        font-weight: 500;
    }}
    QPushButton:focus, QAbstractButton:focus {{
        outline: none;
    }}
    QPushButton:hover {{
        background: {TRACK};
    }}
    QPushButton:pressed {{
        background: #DDD7CC;
    }}
    QPushButton:disabled {{
        color: #A6A096;
        background: #F4F1EC;
        border-color: #EAE5DC;
    }}
    QPushButton#primarySave {{
        background: {INK};
        color: {WHITE};
        border: 1px solid {INK};
        border-radius: 17px;
        min-height: 34px;
        padding: 0px 20px;
        font-size: 13px;
        font-weight: 600;
    }}
    QPushButton#primarySave:hover {{
        background: #27272A;
        border-color: #27272A;
    }}
    QPushButton#ghostButton {{
        background: transparent;
        border: 1px solid transparent;
        color: {SUBTLE};
        min-height: 28px;
        padding: 0px 10px;
        border-radius: 14px;
    }}
    QPushButton#ghostButton:hover {{
        background: {PAPER};
        color: {INK};
    }}
    QPushButton#filePill {{
        background: #EAE5DC;
        color: #3F3D38;
        border: 1px solid #E2DCD2;
        border-radius: 14px;
        min-height: 28px;
        padding: 0px 12px;
        font-family: "{FONT_MONO}", "{FONT_UI}", monospace;
        font-size: 12px;
    }}
    QPushButton#filePill:hover {{
        background: #DFD9CE;
        color: {INK};
    }}
    QPushButton#linkButton {{
        background: transparent;
        border: none;
        color: {INK};
        min-height: 20px;
        padding: 2px 4px;
        font-size: 12px;
        font-weight: 500;
    }}
    QPushButton#linkButton:hover {{
        color: {COBALT_TEXT};
    }}
    QTableWidget {{
        background: {INSET};
        color: {INK};
        border: 1px solid {BORDER};
        border-radius: 14px;
        gridline-color: #EAE5DC;
        selection-background-color: {LIME_SOFT};
        selection-color: {INK};
        outline: none;
    }}
    QTableWidget::item {{
        padding: 6px 10px;
    }}
    QHeaderView::section {{
        background: #EFECE6;
        color: {MUTED};
        border: none;
        border-bottom: 1px solid {BORDER};
        padding: 6px 10px;
        font-size: 12px;
        font-weight: 600;
    }}
    '''


def paint_icon(painter, name, cx, cy, size, color, stroke=1.7):
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(cx - size / 2, cy - size / 2)
    painter.scale(size / 24.0, size / 24.0)
    pen = QPen(QColor(color), stroke, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)

    def polyline(*pts):
        path = QPainterPath(QPointF(*pts[0]))
        for pt in pts[1:]:
            path.lineTo(QPointF(*pt))
        painter.drawPath(path)

    if name == 'voxime':
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        for i, h in enumerate((8, 15, 22, 14, 7)):
            painter.drawRoundedRect(QRectF(2.2 + i * 4.4, 12 - h / 2, 2.8, h), 1.4, 1.4)
    elif name == 'layers':
        polyline((12, 3), (21, 8), (12, 13), (3, 8), (12, 3))
        polyline((3, 12.5), (12, 17.5), (21, 12.5))
        polyline((3, 16.5), (12, 21.5), (21, 16.5))
    elif name == 'wave':
        for i, h in enumerate((6, 14, 20, 11, 6)):
            x = 3.5 + i * 4.25
            painter.drawLine(QPointF(x, 12 - h / 2), QPointF(x, 12 + h / 2))
    elif name == 'monitor':
        painter.drawRoundedRect(QRectF(2.5, 4, 19, 13), 2, 2)
        polyline((8, 20.5), (16, 20.5))
        polyline((12, 17), (12, 20.5))
    elif name == 'spark':
        path = QPainterPath(QPointF(12, 2.5))
        path.quadTo(13, 11, 21.5, 12)
        path.quadTo(13, 13, 12, 21.5)
        path.quadTo(11, 13, 2.5, 12)
        path.quadTo(11, 11, 12, 2.5)
        painter.drawPath(path)
    elif name == 'sliders':
        for yy, xx in ((6, 9), (12, 16), (18, 8)):
            polyline((3, yy), (xx - 2.3, yy))
            painter.drawEllipse(QPointF(xx, yy), 2.3, 2.3)
            polyline((xx + 2.3, yy), (21, yy))
    elif name == 'mic':
        painter.drawRoundedRect(QRectF(8.5, 2.5, 7, 11.5), 3.5, 3.5)
        painter.drawArc(QRectF(5, 5, 14, 12.5), 180 * 16, 180 * 16)
        polyline((12, 17.5), (12, 21.5))
        polyline((9, 21.5), (15, 21.5))
    elif name == 'eye':
        eye = QPainterPath(QPointF(2, 12))
        eye.cubicTo(7, 4, 17, 4, 22, 12)
        eye.cubicTo(17, 20, 7, 20, 2, 12)
        painter.drawPath(eye)
        painter.drawEllipse(QPointF(12, 12), 2.8, 2.8)
    elif name == 'eye_off':
        eye = QPainterPath(QPointF(2, 12))
        eye.cubicTo(7, 4, 17, 4, 22, 12)
        eye.cubicTo(17, 20, 7, 20, 2, 12)
        painter.drawPath(eye)
        polyline((4, 4), (20, 20))
    elif name == 'plus':
        polyline((5, 12), (19, 12))
        polyline((12, 5), (12, 19))
    elif name == 'trash':
        polyline((4, 6), (20, 6))
        polyline((9, 6), (9, 4), (15, 4), (15, 6))
        painter.drawRoundedRect(QRectF(6, 6, 12, 14), 2, 2)
        polyline((10, 10), (10, 16))
        polyline((14, 10), (14, 16))
    elif name == 'prompt':
        polyline((8, 5), (6, 5), (6, 10), (4, 12), (6, 14), (6, 19), (8, 19))
        polyline((16, 5), (18, 5), (18, 10), (20, 12), (18, 14), (18, 19), (16, 19))
    elif name == 'copy':
        painter.drawRoundedRect(QRectF(9, 9, 11, 11), 2, 2)
        polyline((6, 15), (4.5, 15), (4.5, 4.5), (15, 4.5), (15, 6))
    elif name == 'expand':
        polyline((4, 9), (4, 4), (9, 4))
        polyline((15, 4), (20, 4), (20, 9))
        polyline((4, 15), (4, 20), (9, 20))
        polyline((15, 20), (20, 20), (20, 15))
    elif name == 'check':
        polyline((4.5, 12.5), (9.5, 17.5), (19.5, 7))
    elif name == 'arrow':
        polyline((4, 12), (19.5, 12))
        polyline((14, 6.5), (19.5, 12), (14, 17.5))
    elif name == 'chevron_down':
        polyline((6, 9), (12, 15), (18, 9))
    elif name == 'refresh':
        painter.drawArc(QRectF(4.5, 4.5, 15, 15), 35 * 16, 300 * 16)
        polyline((19.5, 4.5), (19.5, 9.5), (14.5, 9.5))
    elif name == 'win_min':
        polyline((5.5, 12), (18.5, 12))
    elif name == 'win_max':
        painter.drawRoundedRect(QRectF(6, 6, 12, 12), 1.8, 1.8)
    elif name == 'win_restore':
        painter.drawRoundedRect(QRectF(5.5, 8.5, 10, 10), 1.6, 1.6)
        polyline((8.5, 8.5), (8.5, 5.5), (18.5, 5.5), (18.5, 15.5), (15.5, 15.5))
    elif name == 'win_close':
        polyline((6.5, 6.5), (17.5, 17.5))
        polyline((17.5, 6.5), (6.5, 17.5))
    painter.restore()


class IconBadge(QWidget):
    def __init__(self, icon_name, bg=None, fg=INK, *, size=34, radius=17, icon_size=18, parent=None):
        super().__init__(parent)
        self.icon_name = icon_name
        self.bg = bg
        self.fg = fg
        self.radius = radius
        self.icon_size = icon_size
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.bg:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(self.bg))
            painter.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), self.radius, self.radius)
        paint_icon(painter, self.icon_name, self.width() / 2, self.height() / 2, self.icon_size, self.fg, 1.8)
        painter.end()


class IconButton(QPushButton):
    def __init__(self, icon_name, *, checked_icon=None, tooltip='', size=30,
                 icon_size=16, bg='transparent', hover_bg=TRACK, fg=SUBTLE,
                 hover_fg=INK, border=None, checkable=False, parent=None):
        super().__init__(parent)
        self.icon_name = icon_name
        self.checked_icon = checked_icon or icon_name
        self.icon_size = icon_size
        self.bg = bg
        self.hover_bg = hover_bg
        self.fg = fg
        self.hover_fg = hover_fg
        self.border = border
        self._hover_t = 0.0
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(120)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_step)
        self.setCheckable(checkable)
        self.setAutoDefault(False)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(size, size)
        if tooltip:
            self.setToolTip(tooltip)

    def _on_hover_step(self, value):
        self._hover_t = float(value)
        self.update()

    def _animate_hover(self, target):
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_t)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()

    def enterEvent(self, event):
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        base_color = QColor(0, 0, 0, 0) if self.bg == 'transparent' else QColor(self.bg)
        hover_color = QColor(self.hover_bg) if self.isEnabled() else base_color
        fill = lerp_color(base_color.name(QColor.HexArgb), hover_color.name(QColor.HexArgb), self._hover_t)
        painter.setBrush(fill if fill.alpha() > 0 else Qt.NoBrush)
        painter.setPen(QPen(QColor(self.border), 1) if self.border else Qt.NoPen)
        radius = self.height() / 2
        painter.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), radius, radius)
        if not self.isEnabled():
            icon_color = QColor('#B8B1A6')
        else:
            start_fg = INK if self.isChecked() else self.fg
            icon_color = lerp_color(start_fg, self.hover_fg, self._hover_t)
        icon = self.checked_icon if self.isChecked() else self.icon_name
        paint_icon(painter, icon, self.width() / 2, self.height() / 2, self.icon_size, icon_color, 1.7)
        painter.end()


class ToggleSwitch(QAbstractButton):
    def __init__(self, text='', *, parent=None):
        super().__init__(parent)
        self.setText(text)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._pos = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(165)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_step)
        self.toggled.connect(self._animate_to)

    def _on_step(self, value):
        self._pos = float(value)
        self.update()

    def _animate_to(self, checked):
        target = 1.0 if checked else 0.0
        if not self.isVisible():
            self._anim.stop()
            self._pos = target
            self.update()
            return
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(target)
        self._anim.start()

    def setChecked(self, checked):
        super().setChecked(checked)
        if self.signalsBlocked() or not self.isVisible():
            self._anim.stop()
            self._pos = 1.0 if checked else 0.0
            self.update()

    def sizeHint(self):
        if self.text():
            metrics = QFontMetricsF(self.font())
            return QSize(int(44 + 10 + metrics.horizontalAdvance(self.text())), 26)
        return QSize(42, 24)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        enabled = self.isEnabled()
        track_w, track_h = 40, 22
        y = (self.height() - track_h) / 2
        if enabled:
            track_color = lerp_color('#D5CFC6', INK, self._pos)
            thumb_color = lerp_color(WHITE, LIME, self._pos)
        else:
            track_color = QColor('#DDD7CE')
            thumb_color = QColor('#F5F2EC')
        painter.setPen(Qt.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(QRectF(0, y, track_w, track_h), track_h / 2, track_h / 2)
        thumb_x = 3.0 + (track_w - 22.0) * self._pos
        painter.setBrush(thumb_color)
        painter.drawEllipse(QRectF(thumb_x, y + 3, 16, 16))
        if self.text():
            painter.setPen(QColor(INK if enabled else MUTED))
            painter.drawText(QRectF(track_w + 10, 0, self.width() - track_w - 10, self.height()),
                             Qt.AlignVCenter | Qt.AlignLeft, self.text())
        painter.end()


class SegmentedControl(QWidget):
    currentIndexChanged = Signal(int)
    currentTextChanged = Signal(str)

    def __init__(self, *, active_bg=LIME, active_fg=INK, track_bg=TRACK, height=34, parent=None):
        super().__init__(parent)
        self._items = []
        self._index = -1
        self._active_bg = active_bg
        self._active_fg = active_fg
        self._track_bg = track_bg
        self._height = height
        self._pill_rect = QRectF()
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_pill_step)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(3, 3, 3, 3)
        self._layout.setSpacing(2)
        self.setFixedHeight(height)

    def _on_pill_step(self, rect):
        self._pill_rect = rect
        self.update()

    def addItem(self, label, data=None):
        index = len(self._items)
        btn = QPushButton(label)
        btn.setAutoDefault(False)
        btn.setFocusPolicy(Qt.NoFocus)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(self._height - 6)
        btn.clicked.connect(lambda checked=False, i=index: self.setCurrentIndex(i))
        self._layout.addWidget(btn)
        self._items.append((label, data, btn))
        if self._index < 0:
            self._index = 0
        self._refresh_styles()

    def count(self):
        return len(self._items)

    def currentIndex(self):
        return self._index

    def currentData(self):
        if 0 <= self._index < len(self._items):
            return self._items[self._index][1]
        return None

    def currentText(self):
        if 0 <= self._index < len(self._items):
            return self._items[self._index][0]
        return ''

    def findData(self, value):
        for i, (_, data, _) in enumerate(self._items):
            if data == value:
                return i
        return -1

    def _target_rect(self):
        if 0 <= self._index < len(self._items):
            return QRectF(self._items[self._index][2].geometry())
        return QRectF()

    def setCurrentIndex(self, index):
        if not (0 <= index < len(self._items)) or index == self._index:
            return
        start = self._pill_rect if not self._pill_rect.isNull() else self._target_rect()
        self._index = index
        self._refresh_styles()
        target = self._target_rect()
        if self.isVisible() and not start.isNull() and not target.isNull():
            self._anim.stop()
            self._anim.setStartValue(start)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._pill_rect = target
            self.update()
        self.currentIndexChanged.emit(index)
        self.currentTextChanged.emit(self._items[index][0])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._anim.state() != QVariantAnimation.Running:
            self._pill_rect = self._target_rect()

    def showEvent(self, event):
        super().showEvent(event)
        self._pill_rect = self._target_rect()

    def _refresh_styles(self):
        radius = (self._height - 6) // 2
        for i, (_, _, btn) in enumerate(self._items):
            if i == self._index:
                btn.setStyleSheet(
                    f'QPushButton {{ background: transparent; color: {self._active_fg}; '
                    f'border: none; outline: none; border-radius: {radius}px; padding: 0 14px; '
                    f'font-size: 13px; font-weight: 700; }}'
                )
            else:
                btn.setStyleSheet(
                    f'QPushButton {{ background: transparent; color: {SUBTLE}; '
                    f'border: none; outline: none; border-radius: {radius}px; padding: 0 14px; '
                    f'font-size: 13px; font-weight: 500; }}'
                    f'QPushButton:hover {{ color: {INK}; }}'
                )

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._track_bg))
        painter.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), self.height() / 2, self.height() / 2)
        rect = self._pill_rect if not self._pill_rect.isNull() else self._target_rect()
        if not rect.isNull():
            painter.setBrush(QColor(self._active_bg))
            painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.end()


class _NavTabButton(QPushButton):
    def __init__(self, title, icon_name, parent=None):
        super().__init__(title, parent)
        self.icon_name = icon_name
        self._active = False
        self._hovered = False
        self.setAutoDefault(False)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(32)

    def set_active(self, active):
        self._active = active
        self.update()

    def sizeHint(self):
        font = QFont(FONT_UI)
        font.setPixelSize(13)
        font.setWeight(QFont.DemiBold)
        width = QFontMetricsF(font).horizontalAdvance(self.text())
        extra = 22 if self.icon_name else 0
        return QSize(int(width + extra + 26), 32)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        if not self._active and self._hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(17, 17, 17, 14))
            painter.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 16, 16)

        fg = WHITE if self._active else (INK if self._hovered else SUBTLE)
        font = make_font(self.text(), 13, weight=QFont.DemiBold if self._active else QFont.Medium)
        painter.setFont(font)
        metrics = QFontMetricsF(font, painter.device())
        text_w = metrics.horizontalAdvance(self.text())
        icon_w = 15 if self.icon_name else 0
        gap = 6 if self.icon_name else 0
        total_w = icon_w + gap + text_w
        start_x = (self.width() - total_w) / 2
        if self.icon_name:
            paint_icon(painter, self.icon_name, start_x + icon_w / 2, self.height() / 2, 15, fg, 1.65)
            start_x += icon_w + gap
        painter.setPen(QColor(fg))
        baseline = self.height() / 2 + (metrics.ascent() - metrics.descent()) / 2 - 0.5
        painter.drawText(QPointF(start_x, baseline), self.text())
        painter.end()


class _NavPillTrack(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(40)
        self._pill_rect = QRectF()
        self._target_fn = lambda: QRectF()
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(190)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_step)

    def set_target_provider(self, fn):
        self._target_fn = fn

    def _on_step(self, rect):
        self._pill_rect = rect
        self.update()

    def move_pill(self, animate=True):
        target = self._target_fn()
        if target.isNull():
            return
        start = self._pill_rect if not self._pill_rect.isNull() else target
        if animate and self.isVisible() and start != target:
            self._anim.stop()
            self._anim.setStartValue(start)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._anim.stop()
            self._pill_rect = target
            self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._anim.state() != QVariantAnimation.Running:
            self._pill_rect = self._target_fn()

    def showEvent(self, event):
        super().showEvent(event)
        self._pill_rect = self._target_fn()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(TRACK))
        painter.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 20, 20)
        rect = self._pill_rect if not self._pill_rect.isNull() else self._target_fn()
        if not rect.isNull():
            painter.setBrush(QColor(INK))
            painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.end()


class NavTabHost(QWidget):
    currentChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bar = _NavPillTrack()
        self._bar_layout = QHBoxLayout(self.bar)
        self._bar_layout.setContentsMargins(4, 4, 4, 4)
        self._bar_layout.setSpacing(2)
        self._stack = QStackedWidget(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)
        self._buttons = []
        self._visible = []
        self._page_anim = None
        self.bar.set_target_provider(self._active_btn_rect)

    def _active_btn_rect(self):
        idx = self._stack.currentIndex()
        if 0 <= idx < len(self._buttons) and self._visible[idx]:
            return QRectF(self._buttons[idx].geometry())
        return QRectF()

    def addTab(self, widget, title, icon_name=''):
        index = self._stack.addWidget(widget)
        button = _NavTabButton(title, icon_name, self.bar)
        button.clicked.connect(lambda checked=False, i=index: self.setCurrentIndex(i))
        self._bar_layout.addWidget(button)
        self._buttons.append(button)
        self._visible.append(True)
        if index == 0:
            button.set_active(True)
        return index

    def count(self):
        return len(self._buttons)

    def currentIndex(self):
        return self._stack.currentIndex()

    def setCurrentIndex(self, index):
        if not (0 <= index < len(self._buttons)) or not self._visible[index]:
            return
        if self._stack.currentIndex() == index:
            return
        self._stack.setCurrentIndex(index)
        for i, btn in enumerate(self._buttons):
            btn.set_active(i == index)
        self.bar.move_pill(animate=True)
        if self.isVisible():
            self._fade_page(self._stack.currentWidget())
        self.currentChanged.emit(index)

    def _fade_page(self, widget):
        if widget is None:
            return
        if self._page_anim is not None:
            self._page_anim.stop()
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b'opacity', self)
        anim.setDuration(150)
        anim.setStartValue(0.45)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(lambda w=widget: w.setGraphicsEffect(None))
        self._page_anim = anim
        anim.start()

    def isTabVisible(self, index):
        return 0 <= index < len(self._visible) and self._visible[index]

    def setTabVisible(self, index, visible):
        if not (0 <= index < len(self._visible)):
            return
        visible = bool(visible)
        self._visible[index] = visible
        self._buttons[index].setVisible(visible)
        if not visible and self._stack.currentIndex() == index:
            for i, shown in enumerate(self._visible):
                if shown:
                    self.setCurrentIndex(i)
                    break
        self.bar.adjustSize()
        QTimer.singleShot(0, lambda: self.bar.move_pill(animate=False))


class CollapsibleDrawer(QFrame):
    """Smooth vertical height drawer that marks itself visible immediately on expand for test compatibility."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('insetPanel')
        self._expanded = False
        self._anim = QPropertyAnimation(self, b'maximumHeight', self)
        self._anim.setDuration(200)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self._on_finished)
        self.hide()

    def is_expanded(self):
        return self._expanded

    def _on_finished(self):
        if self._expanded:
            self.setMaximumHeight(16777215)
        else:
            self.hide()

    def set_expanded(self, expanded, *, animate=True):
        expanded = bool(expanded)
        self._expanded = expanded
        self._anim.stop()
        if not animate or not self.parentWidget() or not self.parentWidget().isVisible():
            self.setMaximumHeight(16777215 if expanded else 0)
            self.setVisible(expanded)
            return
        if expanded:
            self.setMaximumHeight(0)
            self.show()
            target = max(1, self.sizeHint().height())
            self._anim.setStartValue(0)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            start = max(1, self.height())
            self.setMaximumHeight(start)
            self._anim.setStartValue(start)
            self._anim.setEndValue(0)
            self._anim.start()


class StyledComboBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        paint_icon(painter, 'chevron_down', self.width() - 14, self.height() / 2, 13, MUTED, 1.8)
        painter.end()


class Card(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('card')


class PromptHighlighter(QSyntaxHighlighter):
    _COBALT_PATTERN = re.compile(
        r'\b(?:Inverse Text Normalization|voice|task|hotwords|screen_terms|JSON|selected_text)\b|\{task\}'
    )
    _TEAL_PATTERN = re.compile(r'\b(?:context\.before_cursor|screen_context|context)\b')

    def __init__(self, document):
        super().__init__(document)
        self._cobalt = QTextCharFormat()
        self._cobalt.setForeground(QColor(COBALT_TEXT))
        self._cobalt.setFontWeight(QFont.DemiBold)
        self._teal = QTextCharFormat()
        self._teal.setForeground(QColor(MINT_TEXT))
        self._teal.setFontWeight(QFont.DemiBold)

    def highlightBlock(self, text):
        for pattern, fmt in ((self._TEAL_PATTERN, self._teal), (self._COBALT_PATTERN, self._cobalt)):
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), fmt)


class _LineNumberGutter(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.gutter_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_gutter(event)


class PromptCodeEditor(QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._gutter = _LineNumberGutter(self)
        self._highlighter = PromptHighlighter(self.document())
        font = QFont(FONT_MONO)
        font.setPixelSize(13)
        self.setFont(font)
        self.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.blockCountChanged.connect(self._update_gutter_width)
        self.updateRequest.connect(self._update_gutter)
        self.cursorPositionChanged.connect(self._highlight_current_line)
        self._update_gutter_width()
        self._highlight_current_line()

    def gutter_width(self):
        digits = max(2, len(str(max(1, self.blockCount()))))
        return 18 + self.fontMetrics().horizontalAdvance('9') * digits

    def _update_gutter_width(self):
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def _update_gutter(self, rect, dy):
        if dy:
            self._gutter.scroll(0, dy)
        else:
            self._gutter.update(0, rect.y(), self._gutter.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_gutter_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        rect = self.contentsRect()
        self._gutter.setGeometry(QRect(rect.left(), rect.top(), self.gutter_width(), rect.height()))

    def _highlight_current_line(self):
        selection = QTextEdit.ExtraSelection()
        selection.format.setBackground(QColor(LIME_SOFT))
        selection.format.setProperty(QTextFormat.FullWidthSelection, True)
        selection.cursor = self.textCursor()
        selection.cursor.clearSelection()
        self.setExtraSelections([selection])
        self._gutter.update()

    def paint_gutter(self, event):
        painter = QPainter(self._gutter)
        painter.fillRect(event.rect(), QColor(EDITOR_BG))
        painter.setPen(QPen(QColor('#ECE7DF'), 1))
        painter.drawLine(self._gutter.width() - 1, event.rect().top(),
                         self._gutter.width() - 1, event.rect().bottom())

        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        current_block = self.textCursor().blockNumber()
        font = QFont(FONT_MONO)
        font.setPixelSize(12)
        painter.setFont(font)

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                if number == current_block:
                    painter.fillRect(QRect(0, top, self._gutter.width() - 1, bottom - top), QColor(LIME_SOFT))
                    painter.fillRect(QRect(0, top, 3, bottom - top), QColor(LIME_ACCENT))
                    painter.setPen(QColor(LIME_TEXT))
                else:
                    painter.setPen(QColor('#9A958C'))
                painter.drawText(0, top, self._gutter.width() - 10, self.fontMetrics().height(),
                                 Qt.AlignRight | Qt.AlignVCenter, str(number + 1))
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            number += 1
        painter.end()


class PipelineBanner(QWidget):
    """Combines ③ minimal audio bars (live mic recording) with ② three-stage text flow and editable Stage 1."""

    manual_refine_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(140)
        self.view_mode = 'flow'
        self.activity = 'idle'
        self._levels = deque([0.08] * len(IDLE_BARS), maxlen=len(IDLE_BARS))
        self._display_levels = [0.08] * len(IDLE_BARS)

        self._mix = 1.0
        self._mix_anim = QVariantAnimation(self)
        self._mix_anim.setDuration(210)
        self._mix_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._mix_anim.valueChanged.connect(self._on_mix_step)

        self._bar_timer = QTimer(self, interval=16)
        self._bar_timer.timeout.connect(self._step_bars)

        self.asr_name = '千问 ASR'
        self.llm_name = 'DeepSeek 精校'
        self.asr_enabled = True
        self.llm_enabled = True
        self.route = 'direct'
        self.probe_asr_ms = None
        self.probe_llm_ms = None

        self.is_sample = True
        self.draft_text = '这个怎么这么难额…'
        self.asr_text = '这个怎么这么难啊'
        self.final_text = '这个怎么这么难啊？'
        self.asr_ms = None
        self.llm_ms = None
        self.asr_source = ''
        self.llm_status = ''

        self.draft_input = QLineEdit(self)
        self.draft_input.setObjectName('pipelineDraftInput')
        self.draft_input.setPlaceholderText('点击按听写键试说，或输入文字按回车试精校…')
        self.draft_input.setText(self.draft_text)
        self.draft_input.setStyleSheet(
            f'QLineEdit#pipelineDraftInput {{ background: {INSET}; color: {SUBTLE}; '
            f'border: 1px solid transparent; border-radius: 14px; padding: 0px 14px; '
            f'font-family: "{FONT_UI}"; font-size: 14px; }}'
            f'QLineEdit#pipelineDraftInput:hover {{ border-color: {BORDER}; }}'
            f'QLineEdit#pipelineDraftInput:focus {{ background: {WHITE}; color: {INK}; border: 1.5px solid {INK}; }}'
        )
        self.draft_input.returnPressed.connect(self._trigger_manual_refine)
        self.draft_input.installEventFilter(self)

        self.try_refine_btn = QPushButton('试精校 ▶', self)
        self.try_refine_btn.setAutoDefault(False)
        self.try_refine_btn.setFocusPolicy(Qt.NoFocus)
        self.try_refine_btn.setCursor(Qt.PointingHandCursor)
        self.try_refine_btn.setToolTip('将左侧文字直接发给文字精校模型测试效果')
        self.try_refine_btn.setStyleSheet(
            f'QPushButton {{ background: {PAPER}; color: {INK}; border: 1px solid #E2DDD3; '
            f'border-radius: 11px; min-height: 22px; padding: 0px 9px; font-size: 11px; font-weight: 700; }}'
            f'QPushButton:hover {{ background: {TRACK}; }}'
        )
        self.try_refine_btn.clicked.connect(self._trigger_manual_refine)
        self._layout_flow_controls()

    def eventFilter(self, watched, event):
        if watched is self.draft_input and event.type() == event.Type.FocusIn and self.is_sample:
            self.is_sample = False
            self.draft_input.clear()
            self.update()
        return super().eventFilter(watched, event)

    def _trigger_manual_refine(self):
        text = self.draft_input.text().strip()
        if not text:
            return
        self.is_sample = False
        self.activity = 'refining'
        self.draft_text = text
        self.asr_text = '直接精校手动输入'
        self.asr_ms = None
        self.asr_source = 'manual'
        self.final_text = ''
        self.llm_ms = None
        self.llm_status = ''
        self.set_view_mode('flow')
        self.update()
        self.manual_refine_requested.emit(text)

    @Slot(str, int, str)
    def show_manual_refine_result(self, refined, llm_ms, status):
        self.is_sample = False
        self.activity = 'done'
        self.final_text = refined
        self.llm_ms = llm_ms if llm_ms and llm_ms > 0 else None
        self.llm_status = status
        self._sync_tooltip()
        self.update()

    def _layout_flow_controls(self):
        w = self.width()
        if w <= 0:
            return
        pad_x = 22
        arrow_gap = 40
        card_w = max(120, int((w - pad_x * 2 - arrow_gap * 2) / 3))
        self.draft_input.setGeometry(pad_x, 58, card_w, 58)
        btn_w = 68
        self.try_refine_btn.setGeometry(pad_x + card_w - btn_w, 21, btn_w, 22)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_flow_controls()

    def _sync_child_visibility(self):
        show_inputs = self.view_mode == 'flow' and self._mix >= 0.85
        self.draft_input.setVisible(show_inputs)
        self.try_refine_btn.setVisible(show_inputs)

    def _on_mix_step(self, value):
        self._mix = float(value)
        self._sync_child_visibility()
        self.update()

    def _step_bars(self):
        if self.activity != 'recording':
            self._bar_timer.stop()
            return
        targets = list(self._levels)
        changed = False
        for i, target in enumerate(targets):
            diff = target - self._display_levels[i]
            if abs(diff) > 0.004:
                self._display_levels[i] += diff * 0.34
                changed = True
            else:
                self._display_levels[i] = target
        if changed:
            self.update()

    def set_service_meta(self, *, asr_name, asr_enabled, llm_name, llm_enabled, route):
        self.asr_name = asr_name or '云端转写'
        self.asr_enabled = bool(asr_enabled)
        self.llm_name = llm_name or '文字精校'
        self.llm_enabled = bool(llm_enabled)
        self.route = route or 'auto'
        self.update()

    def set_probe_latency(self, service, ms):
        if service == 'asr':
            self.probe_asr_ms = ms
        elif service == 'llm':
            self.probe_llm_ms = ms
        self.update()

    def set_view_mode(self, mode, *, animate=True):
        if mode not in ('bars', 'flow') or mode == self.view_mode:
            return
        self.view_mode = mode
        target = 1.0 if mode == 'flow' else 0.0
        if animate and self.isVisible():
            self._mix_anim.stop()
            self._mix_anim.setStartValue(self._mix)
            self._mix_anim.setEndValue(target)
            self._mix_anim.start()
        else:
            self._mix_anim.stop()
            self._mix = target
            self._sync_child_visibility()
            self.update()
        self._sync_child_visibility()

    def set_recording(self):
        self.activity = 'recording'
        self.is_sample = False
        self.draft_text = ''
        self.asr_text = ''
        self.final_text = ''
        self.asr_ms = None
        self.llm_ms = None
        self.asr_source = ''
        self.llm_status = ''
        self._levels = deque([0.09] * len(IDLE_BARS), maxlen=len(IDLE_BARS))
        self._display_levels = [0.09] * len(IDLE_BARS)
        self._bar_timer.start()
        self.set_view_mode('bars')
        self.update()

    def push_audio_level(self, rms):
        if self.activity != 'recording':
            return
        level = min(1.0, max(0.08, (max(0.0, float(rms)) * 5.2) ** 0.72))
        prev = self._levels[-1] if self._levels else 0.1
        self._levels.append(0.35 * prev + 0.65 * level)
        if not self._bar_timer.isActive():
            self._bar_timer.start()

    def set_refining(self):
        self.activity = 'refining'
        self._bar_timer.stop()
        self.is_sample = False
        self.set_view_mode('flow')
        self.update()

    def set_idle(self):
        self._bar_timer.stop()
        if self.activity in ('recording', 'refining'):
            self.activity = 'idle'
            self.set_view_mode('flow')
            self.update()

    def update_stage(self, payload):
        stage = payload.get('stage')
        if stage == 'draft':
            self.is_sample = False
            self.draft_text = payload.get('text', '') or self.draft_text
            if not self.draft_input.hasFocus():
                self.draft_input.setText(self.draft_text)
        elif stage == 'asr':
            self.is_sample = False
            self.set_view_mode('flow')
            self.asr_text = payload.get('text', '') or self.asr_text
            self.asr_ms = payload.get('ms')
            self.asr_source = payload.get('source', '')
        elif stage == 'done':
            self.is_sample = False
            self.activity = 'done'
            self._bar_timer.stop()
            self.set_view_mode('flow')
            if payload.get('draft'):
                self.draft_text = payload['draft']
                if not self.draft_input.hasFocus():
                    self.draft_input.setText(self.draft_text)
            self.asr_text = payload.get('asr', '') or self.asr_text or self.draft_text
            self.final_text = payload.get('final', '')
            self.asr_ms = payload.get('asr_ms', self.asr_ms)
            self.llm_ms = payload.get('llm_ms')
            self.asr_source = payload.get('asr_source', self.asr_source)
            self.llm_status = payload.get('llm_status', '')
        self._sync_tooltip()
        self.update()

    def _sync_tooltip(self):
        if self.is_sample:
            self.setToolTip('空闲显示极简音柱；按住听写键时随音量跳动，松键后显示三阶段文字演变')
            return
        parts = []
        if self.draft_text:
            parts.append(f'01 本地草稿：{self.draft_text}')
        if self.asr_text:
            parts.append(f'02 {self.asr_name}：{self.asr_text}')
        if self.final_text:
            parts.append(f'03 {self.llm_name}：{self.final_text}')
        self.setToolTip('\n'.join(parts))

    def _asr_badge_text(self):
        if self.asr_source == 'manual':
            return '跳过'
        if self.route == 'local' or not self.asr_enabled:
            return '已关闭'
        if self.activity == 'refining' and not self.asr_text:
            return '识别中…'
        if self.asr_ms is not None:
            return f'{int(round(self.asr_ms))} ms'
        if self.probe_asr_ms is not None:
            return f'{int(round(self.probe_asr_ms))} ms'
        return '示例' if self.is_sample and self.view_mode == 'flow' else '就绪'

    def _llm_badge_text(self):
        if self.route == 'local' or not self.llm_enabled:
            return '已关闭'
        if self.activity == 'refining' and not self.final_text:
            return '精校中…'
        if self.llm_status == 'direct':
            return '直出'
        if self.llm_status == 'skipped':
            return '跳过'
        if self.llm_ms is not None:
            return f'{int(round(self.llm_ms))} ms'
        if self.probe_llm_ms is not None:
            return f'{int(round(self.probe_llm_ms))} ms'
        return '示例' if self.is_sample and self.view_mode == 'flow' else '就绪'

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        if self._mix <= 0.001:
            self._paint_bars(painter)
        elif self._mix >= 0.999:
            self._paint_flow(painter)
        else:
            painter.save()
            painter.setOpacity(1.0 - self._mix)
            self._paint_bars(painter)
            painter.restore()
            painter.save()
            painter.setOpacity(self._mix)
            self._paint_flow(painter)
            painter.restore()
        painter.end()

    def _paint_bars(self, painter):
        w, h = self.width(), self.height()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(INK))
        painter.drawRoundedRect(QRectF(0, 0, w, h), 22, 22)

        values = self._display_levels if self.activity == 'recording' else list(IDLE_BARS)
        pad_x = 28
        usable_w = max(120, w - pad_x * 2)
        count = len(values)
        step = usable_w / count
        bar_w = max(2.2, min(3.8, step * 0.48))
        center_y = 50.0
        max_bar_h = 52.0

        painter.setPen(QPen(QColor('#262629'), 1))
        painter.drawLine(QPointF(pad_x, center_y), QPointF(w - pad_x, center_y))

        painter.setPen(Qt.NoPen)
        for i, amp in enumerate(values):
            bar_h = max(4.0, amp * max_bar_h)
            x = pad_x + i * step + (step - bar_w) / 2
            if i < count // 3:
                color = MINT
            elif i < (2 * count) // 3:
                color = COBALT
            else:
                color = LIME
            if self.activity == 'recording' and i > count - 10:
                color = MINT
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(QRectF(x, center_y - bar_h / 2, bar_w, bar_h), bar_w / 2, bar_w / 2)

        painter.setPen(QPen(QColor('#232327'), 1))
        painter.drawLine(QPointF(24, 94), QPointF(w - 24, 94))

        stages = [
            ('01', '本地草稿', '录音中' if self.activity == 'recording' else '实时', MINT),
            ('02', self.asr_name, self._asr_badge_text(), COBALT),
            ('03', self.llm_name, self._llm_badge_text(), LIME),
        ]
        col_w = (w - 48) / 3
        font_num = make_font('01', 12, mono=True)
        font_title = make_font('本地草稿', 13, weight=QFont.DemiBold)
        m_num = QFontMetricsF(font_num, painter.device())
        m_title = QFontMetricsF(font_title, painter.device())

        for idx, (num, raw_title, stat, color) in enumerate(stages):
            cx = 24 + col_w * idx + col_w / 2
            cy = 117.0
            font_stat = make_font(stat, 12, mono=True)
            m_stat = QFontMetricsF(font_stat, painter.device())
            fixed_w = 14 + m_num.horizontalAdvance(num) + 8 + 14 + m_stat.horizontalAdvance(stat)
            max_title_w = max(48.0, col_w - fixed_w - 16)
            title = m_title.elidedText(raw_title, Qt.ElideRight, max_title_w)
            total_w = fixed_w + m_title.horizontalAdvance(title)
            x = cx - total_w / 2
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(QPointF(x + 3.5, cy), 3.5, 3.5)
            x += 14
            painter.setFont(font_num)
            painter.setPen(QColor('#8B8983'))
            painter.drawText(QPointF(x, cy + (m_num.ascent() - m_num.descent()) / 2), num)
            x += m_num.horizontalAdvance(num) + 8
            painter.setFont(font_title)
            painter.setPen(QColor(WHITE))
            painter.drawText(QPointF(x, cy + (m_title.ascent() - m_title.descent()) / 2), title)
            x += m_title.horizontalAdvance(title) + 6
            painter.setPen(QColor('#6A6A70'))
            painter.drawText(QPointF(x, cy + (m_title.ascent() - m_title.descent()) / 2), '·')
            x += 8
            painter.setFont(font_stat)
            painter.setPen(QColor(color))
            painter.drawText(QPointF(x, cy + (m_stat.ascent() - m_stat.descent()) / 2), stat)

        if self.activity == 'recording' and self.draft_text:
            pill_rect = QRectF(20, 10, min(520, w - 40), 22)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, 24))
            painter.drawRoundedRect(pill_rect, 11, 11)
            font_live = make_font('草稿', 11)
            painter.setFont(font_live)
            painter.setPen(QColor(MINT))
            snippet = QFontMetricsF(font_live, painter.device()).elidedText(
                f'草稿：{self.draft_text}', Qt.ElideRight, pill_rect.width() - 20)
            painter.drawText(pill_rect.adjusted(10, 0, -10, 0), Qt.AlignVCenter | Qt.AlignLeft, snippet)

    def _paint_flow(self, painter):
        w, h = self.width(), self.height()
        painter.setPen(QPen(QColor('#E6E1D8'), 1))
        painter.setBrush(QColor(WHITE))
        painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 22, 22)

        pad_x = 22
        arrow_gap = 40
        card_w = (w - pad_x * 2 - arrow_gap * 2) / 3

        stages = [
            ('01', '本地草稿', '实时' if not self.is_sample else '示例', MINT, INK,
             self.draft_text or ('正在听写…' if self.activity == 'refining' else '等待语音输入'), INSET, SUBTLE, False),
            ('02', self.asr_name, self._asr_badge_text(), '#B9D6FF', INK,
             self.asr_text or ('等待云端转写…' if self.activity == 'refining' else '—'), INSET, INK, False),
            ('03', self.llm_name, self._llm_badge_text(), LIME, INK,
             self.final_text or ('等待文字精校…' if self.activity == 'refining' else '—'), '#F5FADF', INK, True),
        ]

        font_num = make_font('01', 12, mono=True)
        font_head = make_font('本地草稿', 14, weight=QFont.Bold)
        m_num = QFontMetricsF(font_num, painter.device())
        m_head = QFontMetricsF(font_head, painter.device())

        for idx, (num, raw_title, badge, badge_bg, badge_fg, text, box_bg, text_color, emphasize) in enumerate(stages):
            x = pad_x + idx * (card_w + arrow_gap)
            head_cy = 32.0

            font_badge = make_font(badge, 11, weight=QFont.DemiBold, mono=True)
            m_badge = QFontMetricsF(font_badge, painter.device())
            badge_w = max(46.0, m_badge.horizontalAdvance(badge) + 18)
            badge_x = x + card_w - badge_w
            if idx == 0:
                badge_x = x + card_w - 68 - 6 - badge_w
            badge_rect = QRectF(badge_x, head_cy - 11, badge_w, 22)

            painter.setFont(font_num)
            painter.setPen(QColor(MUTED))
            painter.drawText(QPointF(x + 2, head_cy + (m_num.ascent() - m_num.descent()) / 2), num)

            title_x = x + 26
            max_title_w = max(36.0, badge_x - title_x - 8)
            title = m_head.elidedText(raw_title, Qt.ElideRight, max_title_w)
            painter.setFont(font_head)
            painter.setPen(QColor(INK))
            painter.drawText(QPointF(title_x, head_cy + (m_head.ascent() - m_head.descent()) / 2), title)

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(badge_bg))
            painter.drawRoundedRect(badge_rect, 11, 11)
            painter.setFont(font_badge)
            painter.setPen(QColor(badge_fg))
            painter.drawText(badge_rect, Qt.AlignCenter, badge)

            box_rect = QRectF(x, 58, card_w, 58)
            if idx > 0 or not self.draft_input.isVisible():
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(box_bg))
                painter.drawRoundedRect(box_rect, 14, 14)

                font_body = make_font(text, 14, weight=QFont.DemiBold if emphasize else QFont.Normal)
                m_body = QFontMetricsF(font_body, painter.device())
                painter.setFont(font_body)
                painter.setPen(QColor(text_color))
                text_margin_r = 34 if (emphasize and self.final_text) else 14
                elided = m_body.elidedText(text, Qt.ElideRight, box_rect.width() - 14 - text_margin_r)
                painter.drawText(box_rect.adjusted(14, 0, -text_margin_r, 0), Qt.AlignVCenter | Qt.AlignLeft, elided)

            if emphasize and self.final_text:
                paint_icon(painter, 'check', box_rect.right() - 18, box_rect.center().y(), 16, INK, 1.9)

            if idx < 2:
                cx = x + card_w + arrow_gap / 2
                cy = box_rect.center().y()
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(PAPER))
                painter.drawEllipse(QPointF(cx, cy), 14, 14)
                paint_icon(painter, 'arrow', cx, cy, 14, INK, 1.7)
