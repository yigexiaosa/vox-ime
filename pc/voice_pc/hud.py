from math import sin

import win32con
import win32gui
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QMenu,
                               QProgressBar, QSystemTrayIcon, QVBoxLayout, QWidget)

from .audio_capture import input_devices

REFINING_FRAMES = '⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'
TRAY_PALETTES = {
    'normal': ('#163932', '#71ebbf'),
    'degraded': ('#473412', '#ffd166'),
    'error': ('#4d1c24', '#ff7b89'),
}
IDLE_BARS = (6.0, 13.0, 19.0, 10.0, 5.0)
BAR_WEIGHTS = (0.55, 0.85, 1.0, 0.85, 0.55)


def microphone_icon(bg='#163932', fg='#71ebbf'):
    return render_tray_icon((bg, fg))


def render_tray_icon(tone='normal', *, bars=IDLE_BARS, bar_alpha=1.0, line_alpha=0.0,
                     spinner_alpha=0.0, spinner_angle=0.0, spinner_span=240.0, spinner_radius=15.0) -> QIcon:
    bg, fg = TRAY_PALETTES[tone] if isinstance(tone, str) else tone

    def stroke(alpha, width=5.0):
        color = QColor(fg)
        color.setAlphaF(alpha)
        return QPen(color, width, Qt.SolidLine, Qt.RoundCap)

    image = QPixmap(64, 64)
    image.fill(Qt.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(bg))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(0, 0, 64, 64)
        painter.setBrush(Qt.NoBrush)
        if line_alpha > 0.01:
            painter.setPen(stroke(line_alpha))
            painter.drawLine(QPointF(14, 32), QPointF(50, 32))
        if bar_alpha > 0.01:
            painter.setPen(stroke(bar_alpha))
            for index, height in enumerate(bars):
                if height <= 0.4 and line_alpha >= 0.5:
                    continue
                x = 14 + index * 9
                painter.drawLine(QPointF(x, 32 - height), QPointF(x, 32 + height))
        if spinner_alpha > 0.01:
            radius = spinner_radius
            ring = QRectF(32 - radius, 32 - radius, radius * 2, radius * 2)
            painter.setPen(stroke(0.22 * spinner_alpha))
            painter.drawEllipse(ring)
            painter.setPen(stroke(spinner_alpha, 5.5))
            painter.drawArc(ring, int(-spinner_angle * 16), int(-spinner_span * 16))
    return QIcon(image)


class Hud(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(408)
        shell = QVBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName('card')
        shell.addWidget(card)
        self.setStyleSheet('''
            QFrame#card {background:rgba(19,28,34,244);border:1px solid #3f5056;border-radius:20px;}
            QLabel {color:#deebe9;font:10pt 'Microsoft YaHei UI';}
            QLabel#state {color:#75e7c1;font-weight:600;}
            QLabel#badge {color:#aabbbd;}
            QProgressBar {background:#405050;border:0;border-radius:2px;}
            QProgressBar::chunk {background:#75e7c1;border-radius:2px;}
        ''')
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 13, 18, 16)
        header = QHBoxLayout()
        self.state = QLabel()
        self.state.setObjectName('state')
        self.badge = QLabel()
        self.badge.setObjectName('badge')
        self.level = QProgressBar()
        self.level.setTextVisible(False)
        self.level.setFixedSize(74, 5)
        header.addWidget(self.state)
        header.addWidget(self.level)
        header.addStretch()
        header.addWidget(self.badge)
        layout.addLayout(header)
        self.text = QLabel()
        self.text.setTextFormat(Qt.PlainText)
        self.text.setWordWrap(True)
        self.text.setStyleSheet("font:12pt 'Microsoft YaHei UI';color:#ffffff")
        layout.addWidget(self.text)
        self.phase = 0
        self.refining = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.dismiss = QTimer(self, singleShot=True)
        self.dismiss.timeout.connect(self.hide)
        handle = int(self.winId())
        style = win32gui.GetWindowLong(handle, win32con.GWL_EXSTYLE)
        win32gui.SetWindowLong(handle, win32con.GWL_EXSTYLE, style | 0x08000000)

    def tick(self):
        self.phase += 1
        if self.refining:
            self.state.setText(REFINING_FRAMES[self.phase % len(REFINING_FRAMES)] + '  整句校对')
            self.level.setValue(int(50 + 45 * sin(self.phase / 4)))
        else:
            self.state.setText(('●' if self.phase % 12 < 7 else '◉') + '  正在听')

    def set_inline_mode(self, enabled: bool):
        self.text.setVisible(not enabled)
        self.adjustSize()

    def show_at(self, position):
        self.set_inline_mode(False)
        self.dismiss.stop()
        self.refining = False
        self.level.setValue(0)
        self.badge.setText('听写')
        self.text.setText('请说话…')
        self.tick()
        self.timer.start(90)
        self.adjustSize()
        self.position_near(position)
        self.show()

    def position_near(self, position):
        x, y = position
        screen = QApplication.primaryScreen()
        for candidate in QApplication.screens():
            bounds = candidate.geometry()
            ratio = candidate.devicePixelRatio()
            if (bounds.x() <= x < bounds.x() + bounds.width() * ratio and
                    bounds.y() <= y < bounds.y() + bounds.height() * ratio):
                screen = candidate
                x = bounds.x() + int((x - bounds.x()) / ratio)
                y = bounds.y() + int((y - bounds.y()) / ratio)
                break
        area = screen.availableGeometry()
        self.move(max(area.left(), min(x, area.right() - self.width())),
                  max(area.top(), min(y + 16, area.bottom() - 170)))

    def preview(self, text):
        if text:
            self.text.setText(('…' if len(text) > 70 else '') + text[-70:])
            self.adjustSize()

    def message(self, text):
        self.text.setVisible(True)
        self.timer.stop()
        self.state.setText('语音输入')
        self.level.setValue(0)
        self.preview(text)
        self.show()
        self.dismiss.start(2300)

    def hide(self):
        self.timer.stop()
        super().hide()


class TrayController(QSystemTrayIcon):
    def __init__(self, refresh, copy, select_mic, quit_app, *, hide_hud=False, on_toggle_hud=None,
                 edit_hotwords=None, clipboard_sync=False, on_toggle_clipboard_sync=None):
        static_icons = {tone: render_tray_icon(tone) for tone in TRAY_PALETTES}
        super().__init__(static_icons['normal'])
        self._static_icons = static_icons
        self._activity = 'idle'
        self._health = {'mic': None, 'hub': None}
        self._flash_tone = None
        self._bars = list(IDLE_BARS)
        self._bar_alpha = 1.0
        self._line_alpha = 0.0
        self._spinner_alpha = 0.0
        self._spinner_angle = 0.0
        self._spinner_span = 240.0
        self._spinner_radius = 15.0
        self._noise_floor = 0.0
        self._level_target = self._level_smooth = self._wave_phase = 0.0
        self._morph_from = None
        self._morph_step = self._morph_total = 0
        self._last_frame = None
        self._anim_timer = QTimer(self, interval=65)
        self._anim_timer.timeout.connect(self._step_animation)
        self._flash_timer = QTimer(self, singleShot=True)
        self._flash_timer.timeout.connect(self._clear_flash)
        self.menu = QMenu()
        self.status = self.menu.addAction('正在连接中枢…')
        self.status.setEnabled(False)
        self.menu.addAction('刷新词库', refresh)
        if edit_hotwords is not None:
            self.menu.addAction('编辑常用词', edit_hotwords)
        self.hide_hud_action = self.menu.addAction('隐藏原生悬浮窗')
        self.hide_hud_action.setCheckable(True)
        self.hide_hud_action.setChecked(hide_hud)
        if on_toggle_hud is not None:
            self.hide_hud_action.toggled.connect(on_toggle_hud)
        if on_toggle_clipboard_sync is not None:
            self.clipboard_sync_action = self.menu.addAction('剪贴板文字同步')
            self.clipboard_sync_action.setCheckable(True)
            self.clipboard_sync_action.setChecked(clipboard_sync)
            self.clipboard_sync_action.toggled.connect(on_toggle_clipboard_sync)
        self.menu.addSeparator()
        self.menu.addAction('复制上次原稿', lambda: copy(False))
        self.menu.addAction('复制上次定稿', lambda: copy(True))
        self.history = self.menu.addMenu('最近输入')
        devices = self.menu.addMenu('选择麦克风')
        for index, name in [(None, '系统默认')] + input_devices():
            devices.addAction(name, lambda checked=False, device=index: select_mic(device))
        self.menu.addSeparator()
        self.menu.addAction('退出', quit_app)
        self.setContextMenu(self.menu)
        self.show()

    def current_tone(self) -> str:
        tones = (self._flash_tone, *self._health.values())
        if 'error' in tones:
            return 'error'
        return 'degraded' if 'degraded' in tones else 'normal'

    def set_health(self, source: str, tone: str | None):
        self._health[source] = tone
        self._render_current(force=True)

    def flash(self, tone: str, duration_ms: int = 2600):
        self._flash_tone = tone
        self._flash_timer.start(duration_ms)
        self._render_current(force=True)

    def _clear_flash(self):
        self._flash_tone = None
        self._render_current(force=True)

    def set_noise_floor(self, rms: float):
        self._noise_floor = max(0.0, float(rms))

    def set_level(self, rms: float):
        if self._activity == 'recording':
            gate = max(0.008, self._noise_floor * 2.2)
            level = max(0.0, (rms - gate) / 0.14)
            self._level_target = min(1.0, level ** 0.7)

    def set_activity(self, state: str):
        if state == 'recording':
            self._flash_tone = None
            self._flash_timer.stop()
            self._level_target = self._level_smooth = 0.0
        if state == self._activity == 'idle' and not self._anim_timer.isActive():
            self._render_current(force=True)
            return
        self._morph_from = (tuple(self._bars), self._bar_alpha, self._line_alpha, self._spinner_alpha,
                            self._spinner_radius if self._spinner_alpha > 0.01 else 9.0,
                            self._spinner_span if self._spinner_alpha > 0.01 else 60.0)
        self._activity = state
        self._morph_step = 0
        self._morph_total = 4 if state == 'refining' else 3
        self._anim_timer.start()
        self._step_animation()

    def _recording_frame(self):
        if self._level_target > self._level_smooth:
            self._level_smooth += 0.55 * (self._level_target - self._level_smooth)
        else:
            self._level_smooth *= 0.62
        if self._level_smooth < 0.02:
            self._level_smooth = 0.0
        self._wave_phase += 0.65
        bars = [0.0] * 5
        if self._level_smooth:
            bars = [max(1.5, 19.0 * self._level_smooth * weight * (0.72 + 0.28 * sin(self._wave_phase + i * 1.15)))
                    for i, weight in enumerate(BAR_WEIGHTS)]
        return bars, 1.0, max(0.0, 1.0 - self._level_smooth * 3.5), 0.0, 9.0, 60.0

    def _step_animation(self):
        if self._morph_step < self._morph_total:
            self._morph_step += 1
        if self._activity == 'recording':
            target = self._recording_frame()
        elif self._activity == 'refining':
            self._spinner_angle = (self._spinner_angle + 26.0) % 360.0
            target = [0.0] * 5, 0.0, 0.0, 1.0, 15.0, 240.0
        else:
            if self._spinner_alpha > 0.01 and self._morph_step < self._morph_total:
                self._spinner_angle = (self._spinner_angle + 26.0) % 360.0
            target = list(IDLE_BARS), 1.0, 0.0, 0.0, 9.0, 60.0
        if self._morph_step < self._morph_total:
            t = self._morph_step / self._morph_total
            progress = t * t * (3.0 - 2.0 * t)

            def blend(start, end):
                return start + (end - start) * progress

            bars = [blend(a, b) for a, b in zip(self._morph_from[0], target[0])]
            target = (bars, *(blend(a, b) for a, b in zip(self._morph_from[1:], target[1:])))
        else:
            self._morph_from = None
            if self._activity == 'idle':
                self._anim_timer.stop()
        (self._bars, self._bar_alpha, self._line_alpha, self._spinner_alpha,
         self._spinner_radius, self._spinner_span) = target
        self._render_current()

    def _render_current(self, force=False):
        tone = self.current_tone()
        if self._activity == 'idle' and not self._anim_timer.isActive():
            key = ('static', tone)
            if force or key != self._last_frame:
                self._last_frame = key
                self.setIcon(self._static_icons[tone])
            return
        key = (tone, tuple(round(bar, 1) for bar in self._bars), round(self._bar_alpha, 2),
               round(self._line_alpha, 2), round(self._spinner_alpha, 2), int(self._spinner_angle),
               int(self._spinner_span), round(self._spinner_radius, 1))
        if not force and key == self._last_frame:
            return
        self._last_frame = key
        self.setIcon(render_tray_icon(tone, bars=self._bars, bar_alpha=self._bar_alpha,
                                      line_alpha=self._line_alpha, spinner_alpha=self._spinner_alpha,
                                      spinner_angle=self._spinner_angle, spinner_span=self._spinner_span,
                                      spinner_radius=self._spinner_radius))

    def hide(self):
        self._anim_timer.stop()
        self._flash_timer.stop()
        super().hide()

    def set_status(self, text):
        self.setToolTip(text)
        self.status.setText(text)

    def set_history(self, items):
        self.history.clear()
        for item in items:
            text = item['text']
            self.history.addAction(text[:32].replace('&', '&&'),
                                   lambda checked=False, value=text: QApplication.clipboard().setText(value))
