import os
import re
from threading import Thread
from time import monotonic
from typing import get_args
from uuid import uuid4

from PySide6.QtCore import Qt, QUrl, Signal, Slot, QSignalBlocker
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
                               QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
                               QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .audio_capture import input_devices
from .clipboard_sync import test_webdav_connection
from .config import Settings
from .config_store import (AppConfig, AppSecrets, AsrProfile, LlmProfile, RefineConfig,
                           error_message, load_config_bundle)
from .direct_client import DirectClient, test_asr_connection, test_llm_connection
from .hud import render_tray_icon
from .settings_widgets import (BORDER, COBALT, COBALT_SOFT, COBALT_TEXT, ERROR_RED, INK, LIME,
                               LIME_ACCENT, LIME_SOFT, LIME_TEXT, MINT, MINT_SOFT, MINT_TEXT, MUTED,
                               PAPER, SUBTLE, SYNC_GREEN, TRACK, WHITE, Card, CollapsibleDrawer,
                               IconBadge, IconButton, NavTabHost, PipelineBanner, PromptCodeEditor,
                               SegmentedControl, StyledComboBox, ToggleSwitch, build_stylesheet,
                               style_frameless_window)

LABELS = {
    'direct': '直连', 'local': '仅本机',
    'dashscope': '百炼千问', 'openai_compatible': 'OpenAI 兼容', 'hold': '按住说话',
    'toggle': '按一次开始，再按一次停止', 'casual': '日常聊天', 'formal': '正式',
    'right_alt': '右 Alt', 'right_ctrl': '右 Ctrl', 'f8': 'F8', 'caps_lock': 'Caps Lock',
    'mouse_x2': '鼠标侧键 X2', 'cpu': 'CPU', 'cuda': 'CUDA',
}

PROVIDER_KEY_URLS = {
    'dashscope_qwen': 'https://bailian.console.aliyun.com/',
    'deepseek_official': 'https://platform.deepseek.com/api_keys',
}

PROBE_MS_RE = re.compile(r'(\d+)\s*毫秒')


def button(text, action, *, object_name=None):
    control = QPushButton(text)
    control.setAutoDefault(False)
    control.setFocusPolicy(Qt.NoFocus)
    control.setCursor(Qt.PointingHandCursor)
    if object_name:
        control.setObjectName(object_name)
    control.clicked.connect(action)
    return control


def horizontal(*controls, spacing=8):
    container = QWidget()
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    for control in controls:
        layout.addWidget(control)
    return container


def password_field():
    field = QLineEdit()
    field.setEchoMode(QLineEdit.Password)
    field.setProperty('mono', True)
    toggle = IconButton('eye', checked_icon='eye_off', checkable=True, tooltip='显示或隐藏密钥', size=32, icon_size=16)
    toggle.toggled.connect(lambda visible: field.setEchoMode(QLineEdit.Normal if visible else QLineEdit.Password))
    return field, toggle


def set_value(widget, value):
    with QSignalBlocker(widget):
        if isinstance(widget, (QCheckBox, ToggleSwitch)):
            widget.setChecked(bool(value))
        elif isinstance(widget, SegmentedControl):
            index = widget.findData(value)
            if index < 0 and widget.count() > 0:
                index = 0
            if index >= 0:
                widget.setCurrentIndex(index)
        elif isinstance(widget, QComboBox):
            index = widget.findData(value)
            if index < 0 and widget.isEditable():
                widget.setEditText(str(value))
            else:
                widget.setCurrentIndex(index)
        elif isinstance(widget, QPlainTextEdit):
            widget.setPlainText('\n'.join(value) if isinstance(value, list) else str(value))
        else:
            widget.setText(str(value))


def get_value(widget):
    if isinstance(widget, (QCheckBox, ToggleSwitch)):
        return widget.isChecked()
    if isinstance(widget, SegmentedControl):
        return widget.currentData()
    if isinstance(widget, QComboBox):
        if widget.isEditable() and widget.currentText() != widget.itemText(widget.currentIndex()):
            return widget.currentText()
        return widget.currentData()
    if isinstance(widget, QPlainTextEdit):
        value = widget.toPlainText()
        if widget.property('lines'):
            return [line.strip() for line in value.splitlines() if line.strip()]
        return value
    return widget.text()


def make_label(text, object_name=None):
    label = QLabel(text)
    if object_name:
        label.setObjectName(object_name)
    return label


def form_field(form, model, field, changed, *, secret=False, reveals=None):
    info = model.model_fields[field]
    annotation = info.annotation
    options = get_args(annotation)
    if secret:
        widget, toggle = password_field()
        if reveals is not None:
            reveals.append(toggle)
        form.addRow(make_label(info.title, 'fieldLabel'), horizontal(widget, toggle, spacing=6))
        widget.textChanged.connect(changed)
    elif annotation is bool:
        widget = ToggleSwitch(info.title)
        form.addRow('', widget)
        widget.toggled.connect(changed)
    elif field == 'mic_device' or (options and annotation != list[str]):
        widget = StyledComboBox()
        if field == 'mic_device':
            widget.setEditable(True)
            widget.addItem('系统默认', '')
            for _, name in input_devices():
                widget.addItem(name, name)
        else:
            for item in options:
                widget.addItem(LABELS.get(item, item), item)
        widget.currentTextChanged.connect(changed)
        form.addRow(make_label(info.title, 'fieldLabel'), widget)
    elif field.endswith('_system') or annotation == list[str]:
        widget = PromptCodeEditor() if field.endswith('_system') else QPlainTextEdit()
        widget.setProperty('lines', annotation == list[str])
        widget.setMinimumHeight(210 if field == 'dictation_system' else 108)
        widget.textChanged.connect(changed)
        form.addRow(make_label(info.title, 'fieldLabel'), widget)
    else:
        widget = QLineEdit()
        if field in ('model', 'url', 'base_url', 'webdav_url', 'hub_url', 'host', 'undo_hotkey') or 'pattern' in field:
            widget.setProperty('mono', True)
        widget.textChanged.connect(changed)
        form.addRow(make_label(info.title, 'fieldLabel'), widget)
    widget.setToolTip(info.description)
    widget.setObjectName(field)
    return widget


def make_card(parent_layout, title, *, subtitle=None, tag=None):
    card = Card()
    outer = QVBoxLayout(card)
    outer.setContentsMargins(22, 18, 22, 18)
    outer.setSpacing(12)
    header = QHBoxLayout()
    header.setContentsMargins(0, 0, 0, 0)
    header.setSpacing(8)
    header.addWidget(make_label(title, 'cardTitle'))
    if tag:
        header.addWidget(make_label(tag, 'monoTag'))
    header.addStretch()
    outer.addLayout(header)
    if subtitle:
        note = make_label(subtitle, 'mutedNote')
        note.setWordWrap(True)
        outer.addWidget(note)
    form = QFormLayout()
    form.setContentsMargins(0, 2, 0, 0)
    form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.WrapLongRows)
    form.setHorizontalSpacing(14)
    form.setVerticalSpacing(10)
    outer.addLayout(form)
    parent_layout.addWidget(card)
    return form


class ProfileEditor(Card):
    changed = Signal()
    choices_changed = Signal()
    tested = Signal(str, bool, str)

    def __init__(self, service, enabled_switch):
        super().__init__()
        self.service = service
        self.model = AsrProfile if service == 'asr' else LlmProfile
        self.enabled_switch = enabled_switch
        self.active = ''
        self.profiles = {}
        self.keys = {}
        self.fields = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(7)
        if service == 'asr':
            header.addWidget(IconBadge('mic', bg=COBALT, fg=INK, size=34, radius=17, icon_size=17))
            header.addWidget(make_label('语音转文字', 'cardTitle'))
            header.addWidget(make_label('ASR', 'monoTag'))
        else:
            header.addWidget(IconBadge('spark', bg=MINT, fg=INK, size=34, radius=12, icon_size=17))
            header.addWidget(make_label('文字精校', 'cardTitle'))
            header.addWidget(make_label('LLM', 'monoTag'))

        self.selector = StyledComboBox()
        self.selector.setObjectName('presetSelector')
        self.selector.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.selector.setMinimumWidth(115)
        self.selector.setMaximumWidth(235)
        self.selector.currentIndexChanged.connect(self.switch)
        header.addWidget(self.selector, 1)

        add_btn = IconButton('plus', tooltip='新增预设', size=28, icon_size=14, bg=PAPER)
        add_btn.clicked.connect(self.add_profile)
        header.addWidget(add_btn)

        self.remove = IconButton('trash', tooltip='删除当前预设', size=28, icon_size=14, bg=PAPER)
        self.remove.clicked.connect(self.delete_profile)
        header.addWidget(self.remove)

        header.addWidget(enabled_switch)
        root.addLayout(header)

        model_info = self.model.model_fields['model']
        root.addWidget(make_label('模型', 'fieldLabel'))
        model_edit = QLineEdit()
        model_edit.setProperty('mono', True)
        model_edit.setToolTip(model_info.description)
        model_edit.setObjectName('model')
        model_edit.textChanged.connect(lambda: self.changed.emit())
        self.fields['model'] = model_edit
        root.addWidget(model_edit)

        key_header = QHBoxLayout()
        key_header.setContentsMargins(0, 2, 0, 0)
        key_header.addWidget(make_label('API Key', 'fieldLabel'))
        key_header.addStretch()
        self.get_key_btn = button('获取密钥 ↗', self._open_key_console, object_name='linkButton')
        key_header.addWidget(self.get_key_btn)
        root.addLayout(key_header)

        self.key, self.reveal = password_field()
        self.key.setPlaceholderText('仅保存在本机 secrets.json')
        self.key.textChanged.connect(lambda: self.changed.emit())
        root.addWidget(horizontal(self.key, self.reveal, spacing=6))

        self.more_panel = CollapsibleDrawer()
        more_form = QFormLayout(self.more_panel)
        more_form.setContentsMargins(14, 12, 14, 12)
        more_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        more_form.setHorizontalSpacing(10)
        more_form.setVerticalSpacing(8)
        more_names = ['name', 'kind', 'url'] if service == 'asr' else ['name', 'base_url', 'disable_thinking']
        for name in more_names:
            self.fields[name] = form_field(more_form, self.model, name, lambda: self.changed.emit())
        self.fields['name'].editingFinished.connect(self.rename)
        root.addWidget(self.more_panel)

        self.advanced = CollapsibleDrawer()
        adv_form = QFormLayout(self.advanced)
        adv_form.setContentsMargins(14, 12, 14, 12)
        adv_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        adv_form.setHorizontalSpacing(10)
        adv_form.setVerticalSpacing(8)
        used = {'model', *more_names}
        for name in (n for n in self.model.model_fields if n not in used):
            self.fields[name] = form_field(adv_form, self.model, name, lambda: self.changed.emit())
        root.addWidget(self.advanced)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet('background: #ECE7DF; border: none;')
        root.addWidget(divider)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 2, 0, 0)
        footer.setSpacing(8)
        self.more_btn = button('更多设置 ⌄', self._toggle_more, object_name='ghostButton')
        footer.addWidget(self.more_btn)
        footer.addStretch()

        self.status_dot = QLabel('●')
        self.status_dot.setStyleSheet(f'color: {SYNC_GREEN}; font-size: 10px;')
        footer.addWidget(self.status_dot)
        self.result = QLabel('待测试')
        self.result.setStyleSheet(f'color: {MUTED}; font-size: 12px;')
        footer.addWidget(self.result)

        self.test_button = button('测试连接', self.probe)
        self.test_button.setToolTip('发送一秒静音测试语音转写' if service == 'asr' else '发送短句测试精校模型')
        footer.addWidget(self.test_button)
        root.addLayout(footer)

        self.tested.connect(self.show_result)

    def _toggle_more(self):
        expanded = not self.more_panel.is_expanded()
        self.more_panel.set_expanded(expanded, animate=True)
        self.more_btn.setText('收起设置 ⌃' if expanded else '更多设置 ⌄')

    def _open_key_console(self):
        url = PROVIDER_KEY_URLS.get(self.active)
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def _refresh_idle_status(self):
        url_field = 'url' if self.service == 'asr' else 'base_url'
        has_endpoint = bool(self.fields[url_field].text().strip()) and bool(self.fields['model'].text().strip())
        has_key = bool(self.key.text().strip())
        if has_endpoint and has_key:
            self.status_dot.setStyleSheet(f'color: {SYNC_GREEN}; font-size: 10px;')
            self.result.setStyleSheet(f'color: {MUTED}; font-size: 12px;')
            self.result.setText('已配置')
        else:
            self.status_dot.setStyleSheet('color: #C5BFB5; font-size: 10px;')
            self.result.setStyleSheet(f'color: {MUTED}; font-size: 12px;')
            self.result.setText('待配置')

    def load(self, data, keys):
        self.profiles = data['profiles']
        self.keys = keys
        self.active = ''
        self.select(data['active'])

    def select(self, active):
        with QSignalBlocker(self.selector):
            self.selector.clear()
            for ident, profile in self.profiles.items():
                self.selector.addItem(profile['name'], ident)
            self.selector.setCurrentIndex(self.selector.findData(active))
        self.active = active
        self.remove.setEnabled(len(self.profiles) > 1)
        self.selector.setToolTip(active)
        self.get_key_btn.setVisible(active in PROVIDER_KEY_URLS)
        for name, widget in self.fields.items():
            set_value(widget, self.profiles[active][name])
        self.reveal.setChecked(False)
        set_value(self.key, self.keys.get(active, ''))
        self._refresh_idle_status()

    def flush(self):
        if self.active:
            self.profiles[self.active] = {name: get_value(widget) for name, widget in self.fields.items()}
            self.keys[self.active] = self.key.text()

    def rename(self):
        self.flush()
        self.selector.setItemText(self.selector.currentIndex(), self.fields['name'].text())
        self.choices_changed.emit()

    def switch(self):
        active = self.selector.currentData()
        if active and active != self.active:
            self.flush()
            self.select(active)
            self.changed.emit()
            self.choices_changed.emit()

    def add_profile(self):
        self.flush()
        ident = f'{self.service}_{uuid4().hex[:10]}'
        self.profiles[ident] = self.model(name=f'自定义 {len(self.profiles) + 1}').model_dump()
        self.select(ident)
        if not self.more_panel.is_expanded():
            self._toggle_more()
        self.changed.emit()
        self.choices_changed.emit()
        self.fields['name'].setFocus()
        self.fields['name'].selectAll()

    def delete_profile(self):
        if len(self.profiles) > 1:
            self.profiles.pop(self.active)
            self.keys.pop(self.active, None)
            self.select(next(iter(self.profiles)))
            self.changed.emit()
            self.choices_changed.emit()

    def probe(self):
        self.flush()
        ident = self.active
        try:
            profile = self.model.model_validate(self.profiles[ident])
        except ValueError as error:
            self.show_result(ident, False, error_message(error))
            return
        key = self.keys[ident]
        test = test_asr_connection if self.service == 'asr' else test_llm_connection
        self.test_button.setEnabled(False)
        self.status_dot.setStyleSheet(f'color: {COBALT}; font-size: 10px;')
        self.result.setStyleSheet(f'color: {MUTED}; font-size: 12px;')
        self.result.setText('测试中…')

        def run():
            try:
                ok, message = test(profile, key)
            except Exception:
                ok, message = False, '测试失败，请检查服务配置'
            self.tested.emit(ident, ok, message)

        Thread(target=run, name='ModelConnectionTest', daemon=True).start()

    @Slot(str, bool, str)
    def show_result(self, ident, ok, message):
        self.test_button.setEnabled(True)
        if self.active == ident:
            self.status_dot.setStyleSheet(f'color: {SYNC_GREEN if ok else ERROR_RED}; font-size: 10px;')
            self.result.setStyleSheet(f'color: {SYNC_GREEN if ok else ERROR_RED}; font-size: 12px;')
            self.result.setText(message)


class SettingsDialog(QDialog):
    _RESIZE_MARGIN = 6
    webdav_tested = Signal(bool, str)
    manual_refined = Signal(str, int, str)

    def __init__(self, root, apply_settings, edit_hotwords, *, refresh_hotwords=None):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowSystemMenuHint
                         | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint)
        self.root = root
        self.apply_settings = apply_settings
        self.edit_hotwords = edit_hotwords
        self.refresh_hotwords = refresh_hotwords
        self.fields = {}
        self._secret_reveals = []
        self.dirty = self.conflict = False
        self.setWindowTitle('VoxIME 设置')
        self.setWindowIcon(render_tray_icon('normal', sizes=(16, 24, 32, 48, 64, 128)))
        self.setMouseTracking(True)
        self.setMinimumSize(820, 600)
        self._size_to_screen()
        self.setStyleSheet(build_stylesheet())

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(28, 16, 28, 18)
        root_layout.setSpacing(14)

        self.tabs = NavTabHost(self)
        self.pages = []
        page_defs = [
            ('模型', 'layers'),
            ('输入', 'wave'),
            ('同步', 'monitor'),
            ('校对', 'spark'),
            ('参数', 'sliders'),
        ]
        for title, icon in page_defs:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setFrameShape(QFrame.NoFrame)
            content = QWidget()
            content.setObjectName('scrollContent')
            vbox = QVBoxLayout(content)
            vbox.setContentsMargins(2, 2, 6, 8)
            vbox.setSpacing(13)
            scroll.setWidget(content)
            self.pages.append(vbox)
            self.tabs.addTab(scroll, title, icon)

        self._top_widget = QWidget(self)
        top_bar = QHBoxLayout(self._top_widget)
        top_bar.setContentsMargins(0, 0, 0, 2)
        top_bar.setSpacing(10)
        top_bar.addWidget(IconBadge('voxime', bg=None, fg=INK, size=30, icon_size=24))
        brand = QLabel('VoxIME')
        brand.setStyleSheet(f'color: {INK}; font-size: 20px; font-weight: 800;')
        top_bar.addWidget(brand)
        top_bar.addStretch()
        top_bar.addWidget(self.tabs.bar)
        top_bar.addStretch()
        adv_label = QLabel('高级设置')
        adv_label.setStyleSheet(f'color: {SUBTLE}; font-size: 13px; font-weight: 500;')
        top_bar.addWidget(adv_label)
        self.advanced = ToggleSwitch()
        self.advanced.setToolTip('展开提示词和底层参数')
        self.advanced.toggled.connect(self.show_advanced)
        self.advanced.toggled.connect(self.mark_dirty)
        self.fields['ui.show_advanced_settings'] = self.advanced
        top_bar.addWidget(self.advanced)

        win_sep = QFrame()
        win_sep.setFixedSize(1, 18)
        win_sep.setStyleSheet('background: #DCD6CC; border: none;')
        top_bar.addWidget(win_sep)

        min_btn = IconButton('win_min', tooltip='最小化', size=28, icon_size=14, bg='transparent', hover_bg=TRACK)
        min_btn.clicked.connect(self.showMinimized)
        top_bar.addWidget(min_btn)

        self._max_btn = IconButton('win_max', checked_icon='win_restore', checkable=True,
                                   tooltip='最大化或还原', size=28, icon_size=13, bg='transparent', hover_bg=TRACK)
        self._max_btn.clicked.connect(self._toggle_maximize)
        top_bar.addWidget(self._max_btn)

        close_btn = IconButton('win_close', tooltip='关闭', size=28, icon_size=13,
                               bg='transparent', hover_bg='#E0433A', fg=SUBTLE, hover_fg=WHITE)
        close_btn.clicked.connect(self.close)
        top_bar.addWidget(close_btn)

        root_layout.addWidget(self._top_widget)

        root_layout.addWidget(self.tabs, 1)

        self.defaults = AppConfig()
        self._build_models()
        self._build_input()
        self._build_rules()
        self._build_advanced()
        for page in self.pages:
            page.addStretch()

        bottom_bar = QHBoxLayout()
        bottom_bar.setContentsMargins(0, 2, 0, 0)
        bottom_bar.setSpacing(10)
        self.config_pill = button('● config.json · 已同步', lambda checked=False: self.open_file(self.root / 'config.json'), object_name='filePill')
        self.secrets_pill = button('● secrets.json · 已同步', lambda checked=False: self.open_file(self.root / 'secrets.json'), object_name='filePill')
        bottom_bar.addWidget(self.config_pill)
        bottom_bar.addWidget(self.secrets_pill)
        bottom_bar.addWidget(button('常用词', self.edit_hotwords, object_name='filePill'))
        reload_btn = IconButton('refresh', tooltip='从文件重新加载', size=30, icon_size=15, bg='#EAE5DC')
        reload_btn.clicked.connect(self.reload)
        bottom_bar.addWidget(reload_btn)
        bottom_bar.addStretch()

        floating = QFrame()
        floating.setObjectName('floatingBar')
        fl = QHBoxLayout(floating)
        fl.setContentsMargins(16, 6, 8, 6)
        fl.setSpacing(12)
        self.status_dot = QLabel('●')
        self.status_dot.setStyleSheet(f'color: {LIME_ACCENT}; font-size: 9px;')
        self.status_dot.hide()
        fl.addWidget(self.status_dot)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setStyleSheet(f'color: {SUBTLE}; font-size: 12px;')
        self.status.setMaximumWidth(260)
        self.status.hide()
        fl.addWidget(self.status)
        self.status_sep = QFrame()
        self.status_sep.setFixedSize(1, 18)
        self.status_sep.setStyleSheet('background: #E8E3DA; border: none;')
        self.status_sep.hide()
        fl.addWidget(self.status_sep)
        fl.addWidget(button('取消', self.reject, object_name='ghostButton'))
        save_btn = button('✓  保存并应用', self.save, object_name='primarySave')
        fl.addWidget(save_btn)
        bottom_bar.addWidget(floating)
        root_layout.addLayout(bottom_bar)

        self.reload()

    def showEvent(self, event):
        super().showEvent(event)
        style_frameless_window(self)
        self._max_btn.setChecked(self.isMaximized())

    def _toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._max_btn.setChecked(self.isMaximized())

    def _resize_edges(self, pos):
        if self.isMaximized():
            return Qt.Edges()
        m = self._RESIZE_MARGIN
        edges = Qt.Edges()
        if pos.x() <= m:
            edges |= Qt.LeftEdge
        elif pos.x() >= self.width() - m:
            edges |= Qt.RightEdge
        if pos.y() <= m:
            edges |= Qt.TopEdge
        elif pos.y() >= self.height() - m:
            edges |= Qt.BottomEdge
        return edges

    def _in_drag_zone(self, pos):
        if not self._top_widget.geometry().adjusted(-28, -16, 28, 6).contains(pos.toPoint()):
            return False
        child = self.childAt(pos.toPoint())
        return child is None or child is self._top_widget or isinstance(child, (QLabel, IconBadge))

    def mouseMoveEvent(self, event):
        edges = self._resize_edges(event.position())
        if edges in (Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeFDiagCursor)
        elif edges in (Qt.RightEdge | Qt.TopEdge, Qt.LeftEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeBDiagCursor)
        elif edges & (Qt.LeftEdge | Qt.RightEdge):
            self.setCursor(Qt.SizeHorCursor)
        elif edges & (Qt.TopEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeVerCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.windowHandle() is not None:
            edges = self._resize_edges(event.position())
            if edges:
                self.windowHandle().startSystemResize(edges)
                return
            if self._in_drag_zone(event.position()):
                self.windowHandle().startSystemMove()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self._in_drag_zone(event.position()):
            self._toggle_maximize()
            return
        super().mouseDoubleClickEvent(event)

    def _size_to_screen(self):
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            self.resize(min(1060, max(860, avail.width() - 80)),
                        min(676, max(600, avail.height() - 80)))
        else:
            self.resize(1060, 676)

    def add_fields(self, form, prefix, names=None):
        target = self.defaults
        if prefix == 'secrets':
            target = AppSecrets()
        elif prefix:
            for part in prefix.split('.'):
                target = getattr(target, part)
        for name in names or type(target).model_fields:
            path = f'{prefix}.{name}' if prefix else name
            self.fields[path] = form_field(form, type(target), name, self.mark_dirty,
                                           secret=prefix == 'secrets', reveals=self._secret_reveals)

    def _build_models(self):
        page = self.pages[0]
        self.pipeline = PipelineBanner(self)
        self.pipeline.manual_refine_requested.connect(self._run_manual_refine)
        self.manual_refined.connect(self.pipeline.show_manual_refine_result)
        page.addWidget(self.pipeline)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(18)
        self.editors = {}
        for service in ('asr', 'llm'):
            switch = ToggleSwitch()
            switch.setToolTip(type(getattr(self.defaults, service)).model_fields['enabled'].description)
            switch.toggled.connect(self.mark_dirty)
            switch.toggled.connect(self._sync_pipeline_meta)
            self.fields[f'{service}.enabled'] = switch
            editor = self.editors[service] = ProfileEditor(service, switch)
            editor.changed.connect(self.mark_dirty)
            editor.choices_changed.connect(self._sync_pipeline_meta)
            editor.tested.connect(lambda ident, ok, msg, svc=service: self._on_probe_tested(svc, ok, msg))
            cards_row.addWidget(editor, 1, Qt.AlignTop)
        page.addLayout(cards_row)
        self.editors['asr'].choices_changed.connect(self.update_fallback)

    def _collect_draft_bundle(self):
        data = {k: v for k, v in self.data.items()}
        for service, editor in self.editors.items():
            editor.flush()
            data[service]['active'] = editor.active
        data['asr']['fallback'] = self.fallback.currentData()
        for path, widget in self.fields.items():
            target = data
            *parents, key = path.split('.')
            for name in parents:
                target = target[name]
            target[key] = get_value(widget)
        data['route'] = 'direct' if (data['asr']['enabled'] or data['llm']['enabled']) else 'local'
        corrections = {}
        for row in range(self.corrections.rowCount()):
            key, value = [(self.corrections.item(row, col) or QTableWidgetItem()).text() for col in range(2)]
            if key.strip() and key not in corrections:
                corrections[key] = value
        data['refine']['corrections'] = corrections
        app = AppConfig.model_validate({k: v for k, v in data.items() if k != 'secrets'})
        secrets = AppSecrets.model_validate(data['secrets'])
        return app, secrets

    def _run_manual_refine(self, text):
        try:
            app, secrets = self._collect_draft_bundle()
        except ValueError as error:
            self.pipeline.show_manual_refine_result(error_message(error), 0, '配置无效')
            return
        preview_settings = Settings(app=app, secrets=secrets)

        def run():
            client = DirectClient(preview_settings)
            start = monotonic()
            try:
                if not client.llm_configured:
                    self.manual_refined.emit('请先启用文字精校并填写模型与 API Key', 0, '未配置')
                    return
                refined, status, _ = client.refine(text, 'dictation', {'app_name': 'VoxIME', 'before_cursor': '', 'selected_text': ''}, [])
                elapsed = max(1, int(round((monotonic() - start) * 1000)))
                self.manual_refined.emit(refined or text, elapsed, status)
            except Exception:
                self.manual_refined.emit('精校测试失败，请检查模型配置', 0, '失败')
            finally:
                client.close()

        Thread(target=run, name='ManualRefineTest', daemon=True).start()

    def _on_probe_tested(self, service, ok, message):
        if ok:
            match = PROBE_MS_RE.search(message)
            if match:
                self.pipeline.set_probe_latency(service, int(match.group(1)))

    def _sync_pipeline_meta(self):
        asr_editor = self.editors['asr']
        llm_editor = self.editors['llm']
        asr_on = self.fields['asr.enabled'].isChecked()
        llm_on = self.fields['llm.enabled'].isChecked()
        self.pipeline.set_service_meta(
            asr_name=asr_editor.selector.currentText() or '云端转写',
            asr_enabled=asr_on,
            llm_name=llm_editor.selector.currentText() or '文字精校',
            llm_enabled=llm_on,
            route='direct' if (asr_on or llm_on) else 'local',
        )

    def _build_input(self):
        page1 = self.pages[1]
        form = make_card(page1, '录音与快捷键', tag='INPUT')
        self.add_fields(form, 'input', ['mic_device', 'hotkey', 'hotkey_mode', 'undo_hotkey'])
        form = make_card(page1, '原生输入与启动', tag='DISPLAY')
        self.add_fields(form, 'input', ['weasel_native_bridge'])
        self.add_fields(form, 'ui', ['hide_native_hud', 'autostart'])

        page2 = self.pages[2]
        form = make_card(page2, '屏幕上下文', tag='OCR',
                         subtitle='识屏完全在本机运行，仅识别出的文字与术语可能随校对请求发送。')
        self.add_fields(form, 'ocr', ['enabled'])

        sync_card = Card()
        sl = QVBoxLayout(sync_card)
        sl.setContentsMargins(22, 18, 22, 18)
        sl.setSpacing(12)
        shead = QHBoxLayout()
        shead.setSpacing(8)
        shead.addWidget(make_label('WebDAV 同步', 'cardTitle'))
        shead.addWidget(make_label('SYNC', 'monoTag'))
        shead.addStretch()
        sl.addLayout(shead)
        note = make_label('用于跨设备同步个人词库与剪贴板文字。', 'mutedNote')
        sl.addWidget(note)
        form = QFormLayout()
        form.setContentsMargins(0, 2, 0, 0)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        self.add_fields(form, 'sync', ['webdav_url', 'webdav_user'])
        self.add_fields(form, 'secrets', ['webdav_password'])
        self.add_fields(form, 'sync', ['clipboard_sync_enabled'])
        rime_edit = QLineEdit()
        rime_edit.setPlaceholderText(r'留空自动使用 %APPDATA%\Rime\sync')
        rime_edit.setToolTip(self.defaults.sync.__class__.model_fields['rime_sync_dir'].description)
        rime_edit.setObjectName('rime_sync_dir')
        rime_edit.textChanged.connect(self.mark_dirty)
        self.fields['sync.rime_sync_dir'] = rime_edit
        browse_btn = button('选择目录', self._browse_rime_dir)
        form.addRow(make_label('Rime 同步目录', 'fieldLabel'), horizontal(rime_edit, browse_btn, spacing=8))
        sl.addLayout(form)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet('background: #ECE7DF; border: none;')
        sl.addWidget(divider)

        sfooter = QHBoxLayout()
        sfooter.setSpacing(8)
        sfooter.addWidget(button('编辑常用词', self.edit_hotwords))
        if self.refresh_hotwords is not None:
            sfooter.addWidget(button('刷新词库', self._trigger_refresh_hotwords))
        sfooter.addStretch()
        self.webdav_dot = QLabel('●')
        self.webdav_dot.setStyleSheet('color: #C5BFB5; font-size: 10px;')
        sfooter.addWidget(self.webdav_dot)
        self.webdav_result = QLabel('待测试')
        self.webdav_result.setStyleSheet(f'color: {MUTED}; font-size: 12px;')
        sfooter.addWidget(self.webdav_result)
        self.webdav_test_button = button('测试连接', self.probe_webdav)
        self.webdav_test_button.setToolTip('发送 PROPFIND 请求验证 WebDAV 地址与凭据')
        sfooter.addWidget(self.webdav_test_button)
        sl.addLayout(sfooter)
        page2.addWidget(sync_card)
        self.webdav_tested.connect(self._show_webdav_result)

    def _browse_rime_dir(self):
        current = self.fields['sync.rime_sync_dir'].text().strip() or os.path.join(os.environ.get('APPDATA', ''), 'Rime', 'sync')
        chosen = QFileDialog.getExistingDirectory(self, '选择 Rime 同步目录', current)
        if chosen:
            self.fields['sync.rime_sync_dir'].setText(chosen)

    def probe_webdav(self):
        url = self.fields['sync.webdav_url'].text().strip()
        user = self.fields['sync.webdav_user'].text().strip()
        password = self.fields['secrets.webdav_password'].text()
        self.webdav_test_button.setEnabled(False)
        self.webdav_dot.setStyleSheet(f'color: {COBALT}; font-size: 10px;')
        self.webdav_result.setStyleSheet(f'color: {MUTED}; font-size: 12px;')
        self.webdav_result.setText('测试中…')

        def run():
            try:
                ok, message = test_webdav_connection(url, user, password)
            except Exception:
                ok, message = False, '测试失败，请检查 WebDAV 配置'
            self.webdav_tested.emit(ok, message)

        Thread(target=run, name='WebDavConnectionTest', daemon=True).start()

    @Slot(bool, str)
    def _show_webdav_result(self, ok, message):
        self.webdav_test_button.setEnabled(True)
        color = SYNC_GREEN if ok else ERROR_RED
        self.webdav_dot.setStyleSheet(f'color: {color}; font-size: 10px;')
        self.webdav_result.setStyleSheet(f'color: {color}; font-size: 12px;')
        self.webdav_result.setText(message)

    def _refresh_webdav_idle_status(self):
        configured = bool(self.fields['sync.webdav_url'].text().strip()
                          and self.fields['sync.webdav_user'].text().strip()
                          and self.fields['secrets.webdav_password'].text().strip())
        self.webdav_dot.setStyleSheet(f'color: {SYNC_GREEN if configured else "#C5BFB5"}; font-size: 10px;')
        self.webdav_result.setStyleSheet(f'color: {MUTED}; font-size: 12px;')
        self.webdav_result.setText('已配置' if configured else '待配置')

    def _trigger_refresh_hotwords(self):
        if self.refresh_hotwords is not None:
            self.refresh_hotwords()
            self._set_status('已刷新本地词库', SYNC_GREEN)

    def _build_rules(self):
        page = self.pages[3]

        prompt_card = Card()
        pl = QVBoxLayout(prompt_card)
        pl.setContentsMargins(20, 14, 20, 14)
        pl.setSpacing(10)
        phead = QHBoxLayout()
        phead.setSpacing(10)
        phead.addWidget(IconBadge('prompt', bg=None, fg=INK, size=26, icon_size=20))
        phead.addWidget(make_label('系统提示词', 'cardTitle'))

        self.prompt_switcher = SegmentedControl(active_bg=INK, active_fg=WHITE, track_bg='#EFECE6', height=34)
        self.prompt_switcher.addItem('听写校对', 'dictation')
        self.prompt_switcher.addItem('选区改写', 'rewrite')
        phead.addWidget(self.prompt_switcher)
        phead.addStretch()

        phead.addWidget(button('恢复默认', self.restore_rules, object_name='ghostButton'))
        copy_btn = IconButton('copy', tooltip='复制当前提示词', size=30, icon_size=15, bg=PAPER)
        copy_btn.clicked.connect(self._copy_active_prompt)
        phead.addWidget(copy_btn)
        self.expand_prompt_btn = IconButton('expand', checkable=True, tooltip='展开或收起编辑区高度',
                                            size=30, icon_size=15, bg=PAPER)
        self.expand_prompt_btn.toggled.connect(self._toggle_prompt_height)
        phead.addWidget(self.expand_prompt_btn)
        pl.addLayout(phead)

        self.prompt_stack = QStackedWidget()
        for key in ('dictation_system', 'rewrite_system'):
            editor = PromptCodeEditor()
            editor.setMinimumHeight(204)
            editor.setToolTip(type(self.defaults.refine.prompts).model_fields[key].description)
            editor.setObjectName(key)
            editor.textChanged.connect(self.mark_dirty)
            self.fields[f'refine.prompts.{key}'] = editor
            self.prompt_stack.addWidget(editor)
        self.prompt_switcher.currentIndexChanged.connect(self.prompt_stack.setCurrentIndex)
        pl.addWidget(self.prompt_stack)
        page.addWidget(prompt_card)

        bottom_cards = QHBoxLayout()
        bottom_cards.setSpacing(18)

        tier_card = Card()
        tl = QVBoxLayout(tier_card)
        tl.setContentsMargins(20, 14, 20, 14)
        tl.setSpacing(10)
        thead = QHBoxLayout()
        thead.addWidget(make_label('校对分档', 'cardTitle'))
        thead.addStretch()
        self.edit_tiers_btn = button('编辑阈值与规则 ⌄', self._toggle_tier_details, object_name='ghostButton')
        thead.addWidget(self.edit_tiers_btn)
        tl.addLayout(thead)

        pills_row = QHBoxLayout()
        pills_row.setSpacing(10)
        self._tier_badges = {}
        tier_specs = [
            ('short', '短句', '修正错字，保留原话', COBALT_SOFT, COBALT_TEXT),
            ('medium', '中句', '去掉重复，保留语气', MINT_SOFT, MINT_TEXT),
            ('long', '长句', '理顺语序，保留要点', LIME_SOFT, LIME_TEXT),
        ]
        for ident, name, desc, bg, fg in tier_specs:
            col = QVBoxLayout()
            col.setSpacing(6)
            badge = QLabel()
            badge.setAlignment(Qt.AlignCenter)
            badge.setFixedHeight(36)
            badge.setStyleSheet(
                f'background: {bg}; color: {fg}; border-radius: 18px; '
                f'font-size: 13px; font-weight: 700; padding: 0 12px;'
            )
            self._tier_badges[ident] = (name, badge)
            col.addWidget(badge)
            cap = make_label(desc, 'mutedNote')
            cap.setAlignment(Qt.AlignCenter)
            col.addWidget(cap)
            pills_row.addLayout(col, 1)
        tl.addLayout(pills_row)

        self.direct_summary = make_label('', 'mutedNote')
        tl.addWidget(self.direct_summary)

        self.tier_details = CollapsibleDrawer()
        detail_form = QFormLayout(self.tier_details)
        detail_form.setContentsMargins(14, 12, 14, 12)
        detail_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        detail_form.setVerticalSpacing(8)
        self.add_fields(detail_form, 'refine.prompts.tiers')
        rules = [name for name in RefineConfig.model_fields if name not in ('prompts', 'corrections')
                 and not name.startswith(('max_', 'asr_', 'compatible_'))]
        self.add_fields(detail_form, 'refine', rules)
        for threshold in ('refine.direct_max_units', 'refine.medium_min_units', 'refine.restructure_min_units'):
            self.fields[threshold].textChanged.connect(self._update_tier_summary)
        tl.addWidget(self.tier_details)
        bottom_cards.addWidget(tier_card, 6, Qt.AlignTop)

        corr_card = Card()
        cl = QVBoxLayout(corr_card)
        cl.setContentsMargins(20, 14, 20, 14)
        cl.setSpacing(8)
        chead = QHBoxLayout()
        chead.addWidget(make_label('固定纠错', 'cardTitle'))
        chead.addStretch()
        chead.addWidget(button('+ 添加规则', self.add_row, object_name='ghostButton'))
        del_btn = IconButton('trash', tooltip='删除选中纠错行', size=28, icon_size=14, bg=PAPER)
        del_btn.clicked.connect(self.delete_rows)
        chead.addWidget(del_btn)
        cl.addLayout(chead)

        self.corrections = QTableWidget(0, 2)
        self.corrections.setHorizontalHeaderLabels(['识别结果', '替换为'])
        self.corrections.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.corrections.verticalHeader().setVisible(False)
        self.corrections.setMinimumHeight(112)
        self.corrections.itemChanged.connect(self.mark_dirty)
        cl.addWidget(self.corrections, 1)
        cl.addWidget(make_label('识别到左侧词语时，自动替换为右侧文本', 'mutedNote'))
        bottom_cards.addWidget(corr_card, 4, Qt.AlignTop)

        page.addLayout(bottom_cards)

    def _copy_active_prompt(self):
        widget = self.prompt_stack.currentWidget()
        if isinstance(widget, QPlainTextEdit):
            QApplication.clipboard().setText(widget.toPlainText())
            self._set_status('已复制提示词', SYNC_GREEN)

    def _toggle_prompt_height(self, expanded):
        height = 380 if expanded else 236
        for i in range(self.prompt_stack.count()):
            self.prompt_stack.widget(i).setMinimumHeight(height)

    def _toggle_tier_details(self):
        expanded = not self.tier_details.is_expanded()
        self.tier_details.set_expanded(expanded, animate=True)
        self.edit_tiers_btn.setText('收起规则 ⌃' if expanded else '编辑阈值与规则 ⌄')

    def _update_tier_summary(self):
        def parse(key, fallback):
            try:
                return int(self.fields[key].text().strip())
            except (ValueError, KeyError):
                return fallback

        direct = parse('refine.direct_max_units', 3)
        med = parse('refine.medium_min_units', 13)
        restructure = parse('refine.restructure_min_units', 41)
        short_start = direct + 1
        short_end = max(short_start, med - 1)
        med_end = max(med, restructure - 1)
        self._tier_badges['short'][1].setText(f'短句   {short_start}–{short_end}')
        self._tier_badges['medium'][1].setText(f'中句   {med}–{med_end}')
        self._tier_badges['long'][1].setText(f'长句   ≥ {restructure}')
        if direct > 0:
            self.direct_summary.setText(f'不超过 {direct} 个单位的简单短句直接上屏')
        else:
            self.direct_summary.setText('所有听写句子均进入模型校对')

    def _build_advanced(self):
        page = self.pages[4]
        form = make_card(page, '识别与校对预算', tag='BUDGET')
        self.fallback = StyledComboBox()
        self.fallback.currentIndexChanged.connect(self.mark_dirty)
        form.addRow(make_label('备用识别预设', 'fieldLabel'), self.fallback)
        self.add_fields(form, 'refine', [n for n in RefineConfig.model_fields if n.startswith(('max_', 'asr_', 'compatible_'))])
        self.add_fields(make_card(page, '本地 SenseVoice · 重启生效', tag='LOCAL ASR'), 'asr.local')
        self.add_fields(make_card(page, '录音与按键细节', tag='TIMING'), 'input',
                        ['pre_roll_ms', 'max_record_sec', 'release_debounce_ms', 'min_hold_sec', 'weasel_dir'])
        self.add_fields(make_card(page, '实时识别与语音检测', tag='VAD'), 'input.live_asr')
        self.add_fields(make_card(page, '识屏与显存', tag='OCR ENGINE'), 'ocr',
                        [n for n in type(self.defaults.ocr).model_fields if n != 'enabled'])
        self.add_fields(make_card(page, '同步选项', tag='SYNC'), 'sync',
                        ['clipboard_sync_interval_sec', 'clipboard_sync_max_chars', 'clipboard_sync_blocked_apps', 'rime_device_id'])

    def _set_status(self, text, dot_color=None):
        self.status.setText(text)
        has_text = bool(text)
        self.status.setVisible(has_text)
        self.status_sep.setVisible(has_text)
        if has_text and dot_color:
            self.status_dot.setStyleSheet(f'color: {dot_color}; font-size: 9px;')
            self.status_dot.show()
        else:
            self.status_dot.hide()

    def show_advanced(self, show):
        for index in (3, 4):
            self.tabs.setTabVisible(index, show)
        for editor in self.editors.values():
            editor.advanced.set_expanded(show, animate=self.isVisible())

    def update_fallback(self):
        current = self.fallback.currentData()
        with QSignalBlocker(self.fallback):
            self.fallback.clear()
            self.fallback.addItem('关闭备用', '')
            for ident, profile in self.editors['asr'].profiles.items():
                self.fallback.addItem(profile['name'], ident)
            self.fallback.setCurrentIndex(max(0, self.fallback.findData(current)))

    def _refresh_file_pills(self):
        if self.conflict:
            suffix = '有外部更改'
        elif self.dirty:
            suffix = '待保存'
        else:
            suffix = '已同步'
        self.config_pill.setText(f'● config.json · {suffix}')
        self.secrets_pill.setText(f'● secrets.json · {suffix}')

    def mark_dirty(self):
        self.dirty = True
        self._refresh_file_pills()
        if not self.conflict:
            self._set_status('有未保存的更改', LIME_ACCENT)

    def open_file(self, path):
        try:
            os.startfile(str(path))
        except OSError:
            self._set_status('无法打开文件，请检查默认编辑器', ERROR_RED)

    def add_row(self):
        index = self.corrections.rowCount()
        self.corrections.insertRow(index)
        self.corrections.setCurrentCell(index, 0)
        self.mark_dirty()

    def delete_rows(self):
        for index in sorted({item.row() for item in self.corrections.selectedIndexes()}, reverse=True):
            self.corrections.removeRow(index)
        self.mark_dirty()

    def restore_rules(self):
        self.populate_fields({'refine': RefineConfig().model_dump()}, prefix='refine.')
        self._update_tier_summary()
        self.mark_dirty()

    def populate_fields(self, data, prefix=''):
        for path, widget in self.fields.items():
            if path.startswith(prefix):
                value = data
                for name in path.split('.'):
                    value = value[name]
                set_value(widget, value)

    def populate(self, app, secrets):
        self.data = app.model_dump(by_alias=True)
        self.data['secrets'] = secrets.model_dump()
        for service, editor in self.editors.items():
            editor.load(self.data[service], self.data['secrets'][service])
        for toggle in self._secret_reveals:
            toggle.setChecked(False)
        self.update_fallback()
        set_value(self.fallback, app.asr.fallback)
        self.populate_fields(self.data)
        self._update_tier_summary()
        self._sync_pipeline_meta()
        self._refresh_webdav_idle_status()
        self.show_advanced(self.advanced.isChecked())
        with QSignalBlocker(self.corrections):
            self.corrections.setRowCount(len(app.refine.corrections))
            for row, pair in enumerate(app.refine.corrections.items()):
                for column, text in enumerate(pair):
                    self.corrections.setItem(row, column, QTableWidgetItem(text))
        self.dirty = self.conflict = False
        self._refresh_file_pills()
        self._set_status('')

    def reload(self):
        try:
            self.populate(*load_config_bundle(self.root))
        except (ValueError, OSError) as error:
            self.conflict = True
            self._refresh_file_pills()
            self._set_status(error_message(error), ERROR_RED)

    def external_update(self, settings):
        if self.dirty:
            self.conflict = True
            self._refresh_file_pills()
            self._set_status('配置文件已更改，请先重新加载', ERROR_RED)
        else:
            self.populate(settings.app, settings.secrets)

    def save(self):
        if self.conflict:
            self._set_status('请先从文件重新加载，避免覆盖外部修改', ERROR_RED)
            return
        for service, editor in self.editors.items():
            editor.flush()
            self.data[service]['active'] = editor.active
        self.data['asr']['fallback'] = self.fallback.currentData()
        for path, widget in self.fields.items():
            target = self.data
            *parents, key = path.split('.')
            for name in parents:
                target = target[name]
            target[key] = get_value(widget)
        self.data['route'] = 'direct' if (self.data['asr']['enabled'] or self.data['llm']['enabled']) else 'local'
        corrections = {}
        for row in range(self.corrections.rowCount()):
            key, value = [(self.corrections.item(row, col) or QTableWidgetItem()).text() for col in range(2)]
            if not key.strip() or key in corrections:
                self._set_status(f'纠错表第 {row + 1} 行的原词为空或重复', ERROR_RED)
                return
            corrections[key] = value
        self.data['refine']['corrections'] = corrections
        try:
            app = AppConfig.model_validate({k: v for k, v in self.data.items() if k != 'secrets'})
            secrets = AppSecrets.model_validate(self.data['secrets'])
            message = self.apply_settings(app, secrets, save=True)
            self.populate(app, secrets)
            self._set_status(message or '已保存并应用', SYNC_GREEN)
        except (OSError, ValueError) as error:
            self._set_status(error_message(error), ERROR_RED)

    @Slot(float)
    def on_audio_level(self, rms):
        self.pipeline.push_audio_level(rms)

    @Slot()
    def on_pipeline_recording(self):
        self.pipeline.set_recording()

    @Slot()
    def on_pipeline_refining(self):
        self.pipeline.set_refining()

    @Slot(object)
    def on_pipeline_stage(self, payload):
        if isinstance(payload, dict):
            self.pipeline.update_stage(payload)

    @Slot()
    def on_pipeline_idle(self):
        self.pipeline.set_idle()
