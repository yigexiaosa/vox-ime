import base64
import time

import httpx


def _extract_dashscope_text(payload):
    output = payload.get('output') if isinstance(payload, dict) else None
    if not isinstance(output, dict):
        return ''
    choices = output.get('choices')
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        message = choices[0].get('message')
        content = message.get('content') if isinstance(message, dict) else None
        if isinstance(content, list):
            content = ''.join(part['text'] for part in content
                              if isinstance(part, dict) and isinstance(part.get('text'), str))
        if isinstance(content, str) and content.strip():
            return content.strip().rstrip('。')
    text = output.get('text')
    return text.strip().rstrip('。') if isinstance(text, str) else ''


class AsrRouter:
    def __init__(self, settings, client: httpx.AsyncClient):
        self.settings = settings
        self.client = client
        self.online = False
        self.next_probe = 0

    async def pc_online(self):
        if not self.settings.pc_asr_url.strip():
            return False
        if time.monotonic() >= self.next_probe:
            try:
                response = await self.client.get(self.settings.pc_asr_url.rstrip('/') + '/health', timeout=0.6)
                self.online = response.is_success and response.json().get('status') == 'ok'
            except (httpx.HTTPError, ValueError, AttributeError):
                self.online = False
            self.next_probe = time.monotonic() + 5
        return self.online

    async def _dashscope_transcribe(self, audio_bytes, content_type, hotwords):
        config = self.settings
        mime = (content_type or '').partition(';')[0].strip().lower() or 'audio/wav'
        audio = f'data:{mime};base64,{base64.b64encode(audio_bytes).decode("ascii")}'
        terms = '、'.join(hotwords[:120])[:600]
        prompt = f'中英混说语音识别，优先准确识别以下专名和术语：{terms}' if terms else ''
        response = await self.client.post(
            config.dashscope_asr_url, headers={'Authorization': f'Bearer {config.dashscope_api_key}'},
            timeout=httpx.Timeout(15, connect=2.0),
            json={
                'model': config.dashscope_asr_model,
                'input': {'messages': [
                    {'role': 'system', 'content': [{'text': prompt}]},
                    {'role': 'user', 'content': [{'audio': audio}]},
                ]},
                'parameters': {'asr_options': {'enable_itn': False}},
            },
        )
        return _extract_dashscope_text(response.raise_for_status().json())

    async def transcribe(self, audio_bytes, filename, content_type, hotwords):
        config = self.settings
        if config.dashscope_api_key:
            try:
                text = await self._dashscope_transcribe(audio_bytes, content_type, hotwords)
                if text:
                    return text, 'dashscope'
            except (httpx.HTTPError, ValueError):
                pass
        targets = []
        if config.pc_asr_auth_token and await self.pc_online():
            targets.append(('pc', config.pc_asr_url.rstrip('/') + '/v1/transcribe',
                            config.pc_asr_auth_token, {}))
        if config.fallback_asr_base_url and config.fallback_asr_api_key and config.fallback_asr_model:
            targets.append(('cloud', config.fallback_asr_base_url.rstrip('/') + '/audio/transcriptions',
                            config.fallback_asr_api_key, {'model': config.fallback_asr_model,
                            'prompt': '、'.join(hotwords)[:500]}))
        for source, url, key, data in targets:
            try:
                response = await self.client.post(url, headers={'Authorization': f'Bearer {key}'},
                    files={'audio' if source == 'pc' else 'file': (filename, audio_bytes, content_type)},
                    data=data, timeout=15)
                response.raise_for_status()
                text = response.json()['text'].strip()
                if text:
                    return text, source
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
                if source == 'pc':
                    self.online = False
        return None, 'draft_fallback'
