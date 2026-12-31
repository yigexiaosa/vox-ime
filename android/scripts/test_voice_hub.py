import base64
import json
import socket
import subprocess
import sys
import tempfile
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'hub'))
from app.config import HubSettings
from app.main import create_app

calls = Counter()


def verify_wav(body):
    assert body['model'] == 'qwen3-asr-flash'
    assert body['parameters']['asr_options']['enable_itn'] is False
    audio = body['input']['messages'][1]['content'][0]['audio']
    assert audio.startswith('data:audio/wav;base64,')
    wav = base64.b64decode(audio.split(',', 1)[1], validate=True)
    assert wav.startswith(b'RIFF') and wav[8:12] == b'WAVE' and len(wav) == 50


def choices(content):
    return {'choices': [{'message': {'content': content}}]}


def fake_upstream(request):
    body = json.loads(request.content)
    if request.url.path.endswith('/generation'):
        verify_wav(body)
        calls['hub-asr'] += 1
        return httpx.Response(200, json={'output': choices([{'text': '中枢识别结果'}])})
    assert request.url.path.endswith('/chat/completions')
    calls['hub-llm'] += 1
    data = json.loads(body['messages'][1]['content'])
    return httpx.Response(200, json=choices('原文已改写' if data['context']['selected_text'] == '原文' else '中枢校对完成'))


class Providers(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, payload, status=200):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        auth = {'/compatible-mode/v1/models': 'Bearer q-test', '/v1/models': 'Bearer d-test'}
        assert self.headers['Authorization'] == auth[self.path]
        self.reply({'data': []})

    def do_POST(self):
        assert self.headers['Content-Type'] == 'application/json'
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/api/v1/services/aigc/multimodal-generation/generation':
            assert self.headers['Authorization'] == 'Bearer q-test'
            verify_wav(body)
            system, user = body['input']['messages']
            assert system == {'role': 'system', 'content': [{'text': '中英混说语音识别，保持中英文与标点自然准确。'}]}
            assert user['role'] == 'user'
            calls['direct-asr'] += 1
            variants = [choices([{'text': '直连'}, {'text': '转写结果。。'}]), choices('直连转写结果'), {'text': '直连转写结果。。'}]
            self.reply({'output': variants[calls['direct-asr'] - 1]})
            return
        assert self.path == '/v1/chat/completions' and self.headers['Authorization'] == 'Bearer d-test'
        assert body['model'] == 'deepseek-flash' and body['temperature'] == 0.1
        data = json.loads(body['messages'][1]['content'])
        assert data['voice'] == '直连转写结果'
        prompt = body['messages'][0]['content']
        if data['context']['selected_text']:
            assert list(data) == ['context', 'voice']
        else:
            assert list(data) == ['task', 'context', 'voice']
            assert data['task'] == '只改明确的同音错字、专名大小写和明显不自然的标点，尽量保留原话'
            assert 'Inverse Text Normalization' in prompt and 'screen_terms' in prompt
            assert 'context.before_cursor' in prompt and 'screen_context' in prompt
            assert data['task'] not in prompt
        assert all(word in prompt for word in ('语音转文字', '标点', '换行'))
        assert not any(word in prompt for word in ('。', '使用完整书面标点', '省略句末句号', 'Gemini', '三点不对四点'))
        if 'thinking' in body:
            assert body['thinking'] == {'type': 'disabled'}
            calls['retry'] += 1
            self.reply({}, 400)
            return
        calls['direct-llm'] += 1
        self.reply(choices('直连改写完成' if data['context']['selected_text'] == '原文' else '直连校对完成'))


def main():
    build = ROOT / 'android' / 'build'
    with tempfile.TemporaryDirectory(dir=build) as temp, socket.socket() as listener, socket.socket() as unavailable, \
            ThreadingHTTPServer(('127.0.0.1', 0), Providers) as providers:
        config = HubSettings(_env_file=None, data_dir=Path(temp), hub_auth_token='hub-test',
                             dashscope_api_key='synthetic', llm_api_key='synthetic', pc_asr_auth_token='',
                             fallback_asr_api_key='', llm_base_url='https://test.invalid/v1')
        app = create_app(config, httpx.MockTransport(fake_upstream))

        @app.middleware('http')
        async def count_requests(request, call_next):
            calls['hub'] += 1
            return await call_next(request)

        listener.bind(('127.0.0.1', 0))
        unavailable.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level='error', loop='asyncio', http='h11'))
        hub_thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        provider_thread = threading.Thread(target=providers.serve_forever, daemon=True)
        provider_thread.start()
        hub_thread.start()
        try:
            for _ in range(100):
                if server.started or not hub_thread.is_alive():
                    break
                hub_thread.join(0.05)
            assert server.started
            subprocess.run([sys.argv[1], '-cp', str(build / 'tests'), 'com.crossime.companion.VoicePipelineTest',
                            str(listener.getsockname()[1]), str(providers.server_port), str(unavailable.getsockname()[1])],
                           check=True, timeout=45)
            assert calls == {'hub': 5, 'hub-asr': 2, 'hub-llm': 3, 'direct-asr': 3, 'direct-llm': 3, 'retry': 3}, calls
        finally:
            server.should_exit = True
            providers.shutdown()
            provider_thread.join(5)
            hub_thread.join(5)


if __name__ == '__main__':
    main()
