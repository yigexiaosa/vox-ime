import json
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voice_pc.config import Settings
from voice_pc.direct_client import DirectClient, choose_tier, collapsed, units
from voice_pc.hub_client import HubClient
from voice_pc.main import Controller

AUDIO = ('short.wav', b'synthetic audio', 'audio/wav')


def config(**kwargs):
    options = dict(hub_url='', dashscope_api_key='', fallback_asr_api_key='', llm_api_key='')
    options.update(kwargs)
    return Settings(_env_file=None, **options)


def test_no_hub(monkeypatch):
    factory = Mock(side_effect=AssertionError('unexpected HTTP client'))
    monkeypatch.setattr(httpx, 'Client', factory)
    hub = HubClient(config())
    assert not hub.configured and hub.client is None
    assert hub.health() == {'status': 'offline'} and hub.history() == []
    assert hub.update_manual_terms(['one']) is None and hub.hotwords(True) is None
    assert hub.finalize('草稿', '', {}, AUDIO)['text'] == '草稿'
    hub.close()
    factory.assert_not_called()


def test_dashscope():
    def send(request):
        assert request.headers['Authorization'] == 'Bearer synthetic'
        body = json.loads(request.content)
        assert body['parameters']['asr_options']['enable_itn'] is False
        prompt, user = body['input']['messages']
        assert '热词、VoxIME' in prompt['content'][0]['text']
        assert user['content'][0]['audio'].startswith('data:audio/wav;base64,')
        return httpx.Response(200, json={'output': {'choices': [{'message': {'content': [{'text': '好呀。。。'}]}}]}})

    with httpx.Client(transport=httpx.MockTransport(send)) as http:
        client = DirectClient(config(dashscope_api_key='synthetic'), client=http)
        result = client.finalize('草稿', '', {'screen_terms': ['VoxIME']}, AUDIO, ['热词'])
        assert result['asr_source'] == 'dashscope' and result['text'] == '好呀'
        assert result['llm_status'] == 'direct'
        client.close()
        assert not http.is_closed


def test_will_refine():
    with httpx.Client() as http:
        client = DirectClient(config(llm_api_key='synthetic'), client=http)
        assert not client.will_refine('好的', 'dictation')
        assert not client.will_refine('明天下午开会', 'raw')
        assert client.will_refine('明天下午开会', 'dictation')
        assert client.will_refine('你好', 'rewrite', {'selected_text': '原文'})
        assert not DirectClient(config(), client=http).will_refine('明天下午开会', 'dictation')


def test_openai_asr_fallback():
    calls = []

    def send(request):
        calls.append(request.url.path)
        if len(calls) == 1:
            return httpx.Response(503)
        assert request.url.path == '/v1/audio/transcriptions'
        assert request.headers['Authorization'] == 'Bearer mock-asr'
        assert all(part in request.content for part in (b'name="file"', b'synthetic audio', b'whisper', b'VoxIME'))
        return httpx.Response(200, json={'text': '你好'})

    with httpx.Client(transport=httpx.MockTransport(send)) as http:
        settings = config(dashscope_api_key='synthetic', fallback_asr_api_key='mock-asr',
                          fallback_asr_base_url='https://test.invalid/v1/', fallback_asr_model='whisper')
        assert DirectClient(settings, client=http).transcribe(AUDIO, ['VoxIME']) == ('你好', 'cloud')
        assert len(calls) == 2


@pytest.mark.parametrize('size,tier', [(3, 'direct'), (4, 'light'), (12, 'light'), (13, 'medium'),
                                       (40, 'medium'), (41, 'restructure')])
def test_tiers(size, tier):
    assert choose_tier(('春夏秋冬' * 11)[:size], 'dictation', {}, 3) == tier


@pytest.mark.parametrize('phrase,tier', [('那个开会', 'medium'), ('你好好好', 'medium'),
                                         ('改成明天', 'restructure'), ('第一点', 'restructure')])
def test_early_tier(phrase, tier):
    assert choose_tier(phrase, 'dictation', {}, 3) == tier


@pytest.mark.parametrize('code', [400, 422])
def test_llm_compatibility(code):
    calls = []

    def send(request):
        assert request.url.path == '/v1/chat/completions'
        body = json.loads(request.content)
        calls.append(body)
        data = json.loads(body['messages'][1]['content'])
        assert list(data) == ['hotwords', 'corrections', 'task', 'context', 'voice']
        assert data['task'] not in body['messages'][0]['content']
        assert data['voice'] == '明天下午见' and data['hotwords'] == ['VoxIME']
        assert '。' not in body['messages'][0]['content']
        assert 'Inverse Text Normalization' in body['messages'][0]['content'].splitlines()
        assert '只输出 voice 对应的校对文本，绝对不要复述、拼接或输出 context.before_cursor 或 screen_context 中的已有文字' in body['messages'][0]['content'].splitlines()
        if len(calls) == 1:
            assert body['thinking'] == {'type': 'disabled'}
            return httpx.Response(code)
        assert 'thinking' not in body
        text = '<think>忽略</think>```json\n{"text":"明天下午见。"}\n```'
        return httpx.Response(200, json={'choices': [{'message': {'content': text}}]})

    with httpx.Client(transport=httpx.MockTransport(send)) as http:
        client = DirectClient(config(llm_api_key='synthetic'), client=http)
        result = client.finalize('', '明天下午见。', {'app_name': 'WeChat.exe'}, hotwords=['VoxIME'])
        assert len(calls) == 2 and result['text'] == '明天下午见' and result['polish_tier'] == 'light'


def test_dictation_prefix_across_tiers():
    prefixes = []
    tasks = []

    def send(request):
        system, user = json.loads(request.content)['messages']
        data = json.loads(user['content'])
        assert data['hotwords'] == ['VoxIME']
        assert data['context']['screen_terms'] == [data['voice']]
        prefixes.append((system, user['content'].split('"task":', 1)[0]))
        tasks.append(data['task'])
        return httpx.Response(200, json={'choices': [{'message': {'content': data['voice']}}]})

    with httpx.Client(transport=httpx.MockTransport(send)) as http:
        client = DirectClient(config(llm_api_key='synthetic'), client=http)
        for voice in ['明天下午开会', '嗯明天开会', '改成明天开会']:
            client.finalize('', voice, {'screen_terms': [voice]}, hotwords=['VoxIME'])
    assert len(set(tasks)) == 3 and prefixes[0] == prefixes[1] == prefixes[2]


def test_collapse_guard_counts_phone_digits_individually():
    assert not collapsed('幺三八零零一三八零零零', '13800138000')
    assert not collapsed('我的手机号是一三八零零一三八零零零', '我的手机号是13800138000。')
    assert collapsed('幺三八零零一三八零零零', '138')
    assert collapsed('13800138000', '138')
    assert units('13800138000') == 1


def test_guard_and_rewrite():
    send = Mock(side_effect=[httpx.Response(200, json={'choices': [{'message': {'content': '好'}}]}),
                             httpx.Response(503), httpx.Response(200, json={'choices': [{'message': {'content': '新文'}}]})])
    with httpx.Client(transport=httpx.MockTransport(send)) as http:
        client = DirectClient(config(llm_api_key='synthetic'), client=http)
        original = '明天上午九点讨论项目方案'
        assert client.refine(original, 'dictation', {}, []) == (original, 'guarded', 'light')
        for expected, status in [('', 'fallback'), ('新文', 'ok')]:
            result = client.finalize('', '改写', {'selected_text': '原文'})
            assert (result['text'], result['llm_status'], result['polish_tier']) == (expected, status, 'rewrite')


@pytest.fixture
def controller(tmp_path):
    app = QApplication.instance() or QApplication([])
    obj = Controller.__new__(Controller)
    QObject.__init__(obj)
    obj.hotwords_path = tmp_path / 'hotwords.txt'
    obj._watch_hotwords_file = Mock()
    obj.settings = config()
    obj.hub = Mock(configured=True)
    obj.direct = Mock(configured=True)
    obj.direct.finalize.return_value = {'text': '直连'}
    obj.tray = Mock()
    yield obj
    assert app is not None


@pytest.mark.parametrize('route,hub,offline,expected,called', [
    ('local', True, False, '本机', False), ('direct', True, False, '直连', False),
    ('auto', False, False, '直连', False), ('auto', True, True, '直连', True),
    ('auto', True, False, '中枢', True), ('hub', True, True, '本机', True),
])
def test_route(controller, route, hub, offline, expected, called):
    controller.settings.voice_route = route
    controller.hub.configured = hub
    controller.hub.finalize.return_value = {'text': '本机' if offline else '中枢', 'llm_status': 'offline' if offline else 'ok'}
    result = controller._finalize_voice('草稿', '本机', {}, AUDIO)
    assert result['text'] == expected
    assert controller.hub.finalize.called == called
    assert controller.direct.finalize.called == (expected == '直连')


@pytest.mark.parametrize('route', ['direct', 'local'])
def test_offline_words(controller, route, monkeypatch):
    controller.settings.voice_route = route
    opened = Mock()
    monkeypatch.setattr('voice_pc.main.os.startfile', opened)
    controller.edit_hotwords()
    opened.assert_called_once_with(str(controller.hotwords_path))
    assert controller.hotwords_path.is_file()
    controller.hub.get_vocabulary.assert_not_called()
