import json
import sys
from pathlib import Path
from threading import Event
from queue import Queue
from unittest.mock import Mock

import httpx
import pytest
from PySide6.QtCore import QObject
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voice_pc import config_store as store, main
from voice_pc.config import Settings, ROOT
from voice_pc.direct_client import DirectClient, choose_tier, test_llm_connection as probe_llm, test_asr_connection as probe_asr


def test_schema_and_templates():
    assert json.loads((ROOT / 'config.schema.json').read_text('utf-8')) == store.export_json_schema()
    assert store.read_model(ROOT / 'config.example.json', store.AppConfig) == store.AppConfig()
    schema = store.export_json_schema()
    for model in [schema, *schema['$defs'].values()]:
        for field in model['properties'].values():
            assert field['title'] and field['description']
    secrets = store.read_model(ROOT / 'secrets.example.json', store.AppSecrets)
    assert not any(secrets.asr.values()) and not any(secrets.llm.values())


def test_atomic_write_retries_transient_permission_error(tmp_path, monkeypatch):
    real_replace = store.os.replace
    attempts = []

    def flaky_replace(src, dst):
        attempts.append((src, dst))
        if len(attempts) < 3:
            raise PermissionError('temporarily locked')
        return real_replace(src, dst)

    monkeypatch.setattr(store.os, 'replace', flaky_replace)
    monkeypatch.setattr(store.time, 'sleep', lambda _: None)
    target = tmp_path / 'config.json'
    store.atomic_write_json(target, {'ok': True})
    assert len(attempts) == 3 and json.loads(target.read_text('utf-8')) == {'ok': True}


def test_migration_and_persistence(tmp_path):
    env = tmp_path / '.env'
    env.write_text('VOICE_ROUTE=direct\nLLM_MODEL=custom\nLLM_API_KEY=private-llm\nDASHSCOPE_API_KEY=private-asr\n'
                   'FALLBACK_ASR_API_KEY=private-compatible\nHUB_AUTH_TOKEN=private-hub\nWEBDAV_PASSWORD=private-sync\n'
                   'PC_ASR_AUTH_TOKEN=private-local\nHIDE_NATIVE_HUD=true\nSCREEN_OCR_ENABLED=true\nMIC_DEVICE=桌面\n', 'utf-8-sig')
    settings = Settings(root=tmp_path)
    assert settings.voice_route == 'direct' and settings.llm_api_key == 'private-llm'
    assert settings.hide_native_hud and settings.screen_ocr_enabled and settings.mic_device == '桌面'
    assert settings.llm_model == 'custom' and settings.fallback_asr_api_key == 'private-compatible'
    assert 'private-' not in (tmp_path / 'config.json').read_text('utf-8')
    assert (tmp_path / 'secrets.json').read_text('utf-8').count('private-') == 6
    assert env.is_file()
    env.write_text('LLM_MODEL=unused')
    assert Settings(root=tmp_path).llm_model == 'custom'
    state = store.RuntimeState(clipboard_sync_etag='test-version', clipboard_sync_hash='test-hash')
    store.save_runtime_state(tmp_path, state)
    assert store.load_runtime_state(tmp_path) == state
    assert not list(tmp_path.glob('*.tmp'))


def test_no_credentials_in_model_url():
    with pytest.raises(ValueError):
        store.LlmProfile(base_url='https://user:example@example.invalid/v1')
    with pytest.raises(ValueError):
        store.AppConfig.model_validate({'llm_api_key': 'invalid'})


def test_rules_and_custom_profiles(caplog):
    settings = Settings(_env_file=None, llm_api_key='example')
    rules = settings.app.refine
    rules.medium_min_units = 5
    rules.filler_pattern = '['
    assert choose_tier('嗯', 'dictation', {}, rules) == 'medium'
    assert 'filler_pattern' in caplog.text
    rules.filler_pattern = ''
    rules.prompts.dictation_system = '自定义规则'
    rules.prompts.tiers.medium = '自定义任务'
    rules.corrections = {'代号': '别名'}
    settings.app.llm.profiles['custom'] = store.LlmProfile(base_url='https://example.invalid/v1', model='custom', temperature=0.4)
    settings.app.llm.active = 'custom'
    settings.secrets.llm['custom'] = 'custom-test'

    def send(request):
        assert request.headers['authorization'] == 'Bearer custom-test'
        body = json.loads(request.content)
        assert body['temperature'] == 0.4 and body['model'] == 'custom'
        system, user = body['messages']
        assert system['content'] == '自定义规则'
        data = json.loads(user['content'])
        assert data['task'] == '自定义任务' and data['corrections'] == rules.corrections
        return httpx.Response(200, json={'choices': [{'message': {'content': '这是个代号'}}]})

    with httpx.Client(transport=httpx.MockTransport(send)) as http:
        client = DirectClient(settings, client=http)
        assert client.refine('这是个代号', 'dictation', {}, []) == ('这是个别名', 'ok', 'medium')
        settings.app.llm.enabled = False
        assert not client.llm_configured


def test_connection_probes():
    settings = Settings(_env_file=None)
    def send(request):
        if 'dashscope' in request.url.host:
            assert 'audio/wav' in request.content.decode()
            return httpx.Response(200, json={'output': {'text': ''}})
        return httpx.Response(401, text='do-not-echo')
    with httpx.Client(transport=httpx.MockTransport(send)) as client:
        assert probe_asr(settings.active_asr_profile(), 'do-not-echo', client)[0]
        ok, message = probe_llm(settings.active_llm_profile(), 'do-not-echo', client)
        assert not ok and '401' in message and 'do-not-echo' not in message


def test_automatic_reload_and_session_boundary(tmp_path):
    app = QApplication.instance() or QApplication([])
    control = main.Controller.__new__(main.Controller)
    QObject.__init__(control)
    control.root = tmp_path
    control.settings = Settings(root=tmp_path)
    control.state = 'recording'
    control.dialog = control.pending_settings = control.native_target = None
    control.hide_native_hud = control.clipboard_sync_enabled = False
    control.cancelled, control.queue, control.number = Event(), Queue(), 1
    for name in ('tray', 'direct', 'refresh', 'audio', 'keys', 'inline_timer', 'hud'):
        setattr(control, name, Mock())
    control._watch_settings()
    config, keys = store.load_config_bundle(tmp_path)
    config.route = 'direct'
    keys.llm['deepseek_official'] = 'new-key'
    store.save_config_bundle(tmp_path, config, keys)
    QTest.qWait(650)
    assert control.pending_settings.voice_route == 'direct' and control.settings.voice_route == 'auto'
    control.finish()
    assert control.settings.voice_route == 'direct' and control.direct.settings.llm_api_key == 'new-key'
    (tmp_path / 'config.json').write_text('{bad')
    QTest.qWait(650)
    assert control.settings.voice_route == 'direct'
    assert 'JSON' in control.tray.showMessage.call_args.args[1]
    config.route = 'local'
    store.save_config_bundle(tmp_path, config, keys)
    QTest.qWait(650)
    assert control.settings.voice_route == 'local'
    assert app is not None


def test_ready_signal(tmp_path):
    main.signal_ready(None)
    main.signal_ready(str(tmp_path / 'ready'))
    assert (tmp_path / 'ready').exists()
    assert not main.serve_asr(Settings(_env_file=None, voice_route='direct'))
    assert main.serve_asr(Settings(_env_file=None, voice_route='hub', pc_asr_auth_token='example'))
