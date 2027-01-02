import sys
from pathlib import Path
from threading import current_thread, main_thread
from time import monotonic
from unittest.mock import Mock

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QSystemTrayIcon, QTableWidgetItem

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voice_pc import settings_dialog as ui
from voice_pc.config import Settings
from voice_pc.config_store import save_config_bundle, load_config_bundle
from voice_pc.hud import TrayController


@pytest.fixture
def dialog(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ui, 'input_devices', lambda: [(3, '测试麦克风')])
    def apply(config, secrets, *, save):
        assert save
        save_config_bundle(tmp_path, config, secrets)
    window = ui.SettingsDialog(tmp_path, apply, Mock())
    window.show()
    app.processEvents()
    yield window
    window.close()
    window.deleteLater()
    app.processEvents()


def test_open_settings(dialog, monkeypatch):
    monkeypatch.setattr('voice_pc.hud.input_devices', lambda: [])
    opened = Mock()
    tray = TrayController(Mock(), Mock(), Mock(), Mock(), open_settings=opened)
    try:
        tray.activated.emit(QSystemTrayIcon.Trigger)
        assert opened.call_count == 1
        menu_labels = [a.text() for a in tray.menu.actions() if a.text()]
        assert '打开设置' in menu_labels and '复制上次原稿' in menu_labels and '复制上次定稿' in menu_labels and '退出' in menu_labels
        assert '隐藏原生悬浮窗' not in menu_labels and '剪贴板文字同步' not in menu_labels
        tray.open_settings_action.trigger()
        assert opened.call_count == 2
    finally:
        tray.hide()
    assert 'route' not in dialog.fields
    assert 'sync.hub_url' not in dialog.fields and 'local_asr_server.enabled' not in dialog.fields
    assert not dialog.tabs.isTabVisible(3) and not dialog.tabs.isTabVisible(4)
    dialog.advanced.click()
    assert dialog.tabs.isTabVisible(3) and dialog.tabs.isTabVisible(4)
    assert dialog.editors['llm'].advanced.isVisible()
    dialog.fields['input.mic_device'].setCurrentIndex(1)
    dialog.fields['input.live_asr.vad_onset_frames'].setText('6')
    dialog.fields['secrets.webdav_password'].setText('hidden-password')
    dialog.add_row()
    dialog.delete_rows()
    assert dialog.corrections.rowCount() == 0
    dialog.add_row()
    dialog.corrections.setItem(0, 0, QTableWidgetItem('旧词'))
    dialog.corrections.setItem(0, 1, QTableWidgetItem('新词'))
    dialog.save()
    config, secrets = load_config_bundle(dialog.root)
    assert config.ui.show_advanced_settings and config.input.live_asr.vad_onset_frames == 6
    assert config.route == 'direct' and config.input.mic_device == '测试麦克风'
    dialog.fields['asr.enabled'].setChecked(False)
    dialog.fields['llm.enabled'].setChecked(False)
    dialog.save()
    config, _ = load_config_bundle(dialog.root)
    assert config.route == 'local'
    assert config.refine.corrections == {'旧词': '新词'}
    assert secrets.webdav_password == 'hidden-password'
    assert 'hidden-password' not in (dialog.root / 'config.json').read_text('utf-8')


@pytest.mark.parametrize('service', ['llm', 'asr'])
def test_profiles(dialog, service):
    editor = dialog.editors[service]
    original = editor.active
    editor.key.setText('hidden-original')
    editor.add_profile()
    custom = editor.active
    assert original != custom and editor.key.text() == ''
    editor.fields['name'].setText('服务 B')
    editor.fields['model'].setText('example-model')
    editor.fields['url' if service == 'asr' else 'base_url'].setText('https://example.invalid/v1')
    editor.key.setText('hidden-custom')
    editor.reveal.click()
    editor.selector.setCurrentIndex(0)
    assert editor.key.text() == 'hidden-original' and editor.key.echoMode() == QLineEdit.Password
    editor.selector.setCurrentIndex(editor.selector.findData(custom))
    assert editor.key.text() == 'hidden-custom'
    dialog.save()
    config, secrets = load_config_bundle(dialog.root)
    assert getattr(config, service).active == custom
    assert getattr(config, service).profiles[custom].model == 'example-model'
    assert getattr(secrets, service)[custom] == 'hidden-custom'
    assert getattr(secrets, service)[original] == 'hidden-original'
    assert 'hidden-' not in (dialog.root / 'config.json').read_text('utf-8')
    editor.delete_profile()
    dialog.save()
    _, secrets = load_config_bundle(dialog.root)
    assert custom not in getattr(secrets, service)


def test_edit_conflict(dialog):
    settings = Settings(root=dialog.root)
    settings.app.asr.enabled = False
    dialog.external_update(settings)
    assert not dialog.fields['asr.enabled'].isChecked()
    dialog.fields['input.undo_hotkey'].setText('ctrl+z')
    dialog.external_update(Settings(root=dialog.root))
    dialog.save()
    assert dialog.conflict and Settings(root=dialog.root).undo_hotkey == 'ctrl+alt+z'
    dialog.reload()
    assert not dialog.dirty and not dialog.conflict


def wait_until(predicate, timeout_ms=3000):
    deadline = monotonic() + timeout_ms / 1000.0
    while not predicate() and monotonic() < deadline:
        QTest.qWait(20)
    assert predicate()


@pytest.mark.parametrize('service', ['llm', 'asr'])
def test_background_probe(dialog, monkeypatch, service):
    def probe(profile, key):
        assert current_thread() != main_thread()
        return True, '连接成功 · 184 毫秒'
    monkeypatch.setattr(ui, f'test_{service}_connection', probe)
    editor = dialog.editors[service]
    editor.test_button.click()
    wait_until(lambda: editor.test_button.isEnabled() and editor.result.text() == '连接成功 · 184 毫秒')
    if service == 'asr':
        assert dialog.pipeline.probe_asr_ms == 184
    else:
        assert dialog.pipeline.probe_llm_ms == 184


def test_pipeline_banner_live_flow(dialog):
    banner = dialog.pipeline
    assert banner.view_mode == 'flow' and banner.activity == 'idle'
    dialog.on_pipeline_recording()
    assert banner.view_mode == 'bars' and banner.activity == 'recording'
    dialog.on_audio_level(0.32)
    assert banner._levels[-1] > 0.2
    dialog.on_pipeline_stage({'stage': 'draft', 'text': '这个怎么这么难额'})
    assert banner.draft_text == '这个怎么这么难额' and banner.view_mode == 'bars'
    dialog.on_pipeline_refining()
    assert banner.view_mode == 'flow' and banner.activity == 'refining'
    dialog.on_pipeline_stage({'stage': 'asr', 'text': '这个怎么这么难啊', 'ms': 168.4, 'source': 'dashscope'})
    assert banner.asr_text == '这个怎么这么难啊' and round(banner.asr_ms) == 168
    dialog.on_pipeline_stage({
        'stage': 'done',
        'draft': '这个怎么这么难额',
        'asr': '这个怎么这么难啊',
        'final': '这个怎么这么难啊？',
        'asr_ms': 168.4,
        'llm_ms': 236.2,
        'asr_source': 'dashscope',
        'llm_status': 'ok',
    })
    assert banner.activity == 'done' and banner.view_mode == 'flow'
    assert banner.final_text == '这个怎么这么难啊？' and round(banner.llm_ms) == 236
    banner.set_view_mode('bars')
    assert banner.view_mode == 'bars'


def test_prompt_switcher_and_tier_summary(dialog):
    dialog.advanced.click()
    dialog.tabs.setCurrentIndex(3)
    assert dialog.prompt_stack.currentIndex() == 0
    dialog.prompt_switcher.setCurrentIndex(1)
    assert dialog.prompt_stack.currentIndex() == 1
    dialog.fields['refine.direct_max_units'].setText('5')
    dialog.fields['refine.medium_min_units'].setText('15')
    dialog.fields['refine.restructure_min_units'].setText('50')
    assert '6–14' in dialog._tier_badges['short'][1].text()
    assert '15–49' in dialog._tier_badges['medium'][1].text()
    assert '≥ 50' in dialog._tier_badges['long'][1].text()
    assert '不超过 5 个单位' in dialog.direct_summary.text()
    dialog.restore_rules()
    text = dialog.fields['refine.prompts.dictation_system'].toPlainText()
    assert len(text.splitlines()) == 8 and '。' not in text
    assert 'Inverse Text Normalization' in text
    assert '不超过 3 个单位' in dialog.direct_summary.text()


def test_tray_icon_callback_and_independent_drawer(dialog, monkeypatch):
    monkeypatch.setattr('voice_pc.hud.input_devices', lambda: [])
    icons = []
    tray = TrayController(Mock(), Mock(), Mock(), Mock(), on_icon_changed=icons.append)
    try:
        tray.set_activity('recording')
        tray.set_level(0.25)
        tray.set_activity('refining')
        tray.set_activity('idle')
        assert len(icons) >= 3
    finally:
        tray.hide()
    left_before = dialog.editors['asr'].sizeHint().height()
    dialog.editors['llm'].more_btn.click()
    assert dialog.editors['llm'].more_panel.is_expanded()
    assert not dialog.editors['asr'].more_panel.is_expanded()
    assert dialog.editors['asr'].sizeHint().height() == left_before


def test_webdav_background_probe(dialog, monkeypatch):
    def probe(url, user, password):
        assert current_thread() != main_thread()
        assert url == 'http://sync.invalid/dav' and user == 'alice' and password == 'secret'
        return True, '连接成功 · 42 毫秒'

    monkeypatch.setattr(ui, 'test_webdav_connection', probe)
    dialog.fields['sync.webdav_url'].setText('http://sync.invalid/dav')
    dialog.fields['sync.webdav_user'].setText('alice')
    dialog.fields['secrets.webdav_password'].setText('secret')
    dialog.webdav_test_button.click()
    wait_until(lambda: dialog.webdav_test_button.isEnabled() and dialog.webdav_result.text() == '连接成功 · 42 毫秒')


def test_file_pills_reflect_dirty_and_conflict(dialog):
    assert '已同步' in dialog.config_pill.text() and '已同步' in dialog.secrets_pill.text()
    dialog.fields['input.undo_hotkey'].setText('ctrl+shift+z')
    assert '待保存' in dialog.config_pill.text() and '待保存' in dialog.secrets_pill.text()
    dialog.external_update(Settings(root=dialog.root))
    assert '有外部更改' in dialog.config_pill.text()
    dialog.reload()
    assert '已同步' in dialog.config_pill.text()


def test_manual_refine_in_pipeline_banner(dialog, monkeypatch):
    def fake_refine(self, text, mode, payload, hotwords):
        assert text == '这个怎么这么难额' and mode == 'dictation'
        return '这个怎么这么难啊？', 'ok', 'light'

    monkeypatch.setattr(ui.DirectClient, 'refine', fake_refine)
    dialog.editors['llm'].key.setText('demo-key')
    dialog.pipeline.draft_input.setText('这个怎么这么难额')
    dialog.pipeline.try_refine_btn.click()
    wait_until(lambda: dialog.pipeline.final_text == '这个怎么这么难啊？')
    assert dialog.pipeline.llm_status == 'ok' and dialog.pipeline.asr_source == 'manual'
