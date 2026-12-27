import io
import json
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf


HOTWORDS_HEADER = (
    '# 每行一个常用词，重要的放在前面。忽略空行、重复词和以 # 开头的注释。\n'
    '# 保存为 UTF-8，最多读取前 1000 个词。使用中枢时清空词条也会清空远端手填词库。\n'
)


def parse_hotwords(text: str) -> list[str]:
    lines = (line.strip() for line in text.lstrip('\ufeff').splitlines())
    return list(dict.fromkeys(line for line in lines if line and not line.startswith('#')))[:1000]


def ensure_hotwords_file(path: Path, initial_terms=()) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open('x', encoding='utf-8') as stream:
            stream.write(HOTWORDS_HEADER)
            stream.writelines(f'{term}\n' for term in initial_terms)
    except FileExistsError:
        pass
    return path


def encode_audio(samples: np.ndarray, rate: int = 16000) -> tuple[str, bytes, str]:
    buf = io.BytesIO()
    try:
        sf.write(buf, samples, rate, format='OGG', subtype='OPUS')
        return 'voice.ogg', buf.getvalue(), 'audio/ogg'
    except (sf.LibsndfileError, RuntimeError, ValueError):
        buf = io.BytesIO()
        sf.write(buf, samples, rate, format='WAV', subtype='PCM_16')
        return 'voice.wav', buf.getvalue(), 'audio/wav'


class HubClient:
    def __init__(self, settings):
        self.configured = bool(settings.hub_url.strip())
        self.client = None
        if not self.configured:
            return
        self.client = httpx.Client(base_url=settings.hub_url.strip(), trust_env=False,
            headers={'Authorization': f'Bearer {settings.hub_auth_token}'}, timeout=httpx.Timeout(2, connect=0.8))

    def close(self):
        if self.client is not None:
            self.client.close()

    def get(self, path, fallback):
        if self.client is None:
            return fallback
        try:
            return self.client.get(path).raise_for_status().json()
        except (httpx.HTTPError, ValueError):
            return fallback

    def health(self):
        return self.get('/health', {'status': 'offline'})

    def get_vocabulary(self) -> dict | None:
        data = self.get('/v1/hotwords', None)
        return data if isinstance(data, dict) else None

    def update_manual_terms(self, terms: list[str]) -> dict | None:
        if self.client is None:
            return None
        vocabulary = self.get_vocabulary()
        if not vocabulary or not isinstance(vocabulary.get('corrections'), dict):
            return None
        body = {'manual_terms': terms, 'corrections': vocabulary['corrections']}
        try:
            result = self.client.put('/v1/hotwords', json=body).raise_for_status().json()
        except (httpx.HTTPError, ValueError):
            return None
        return result if isinstance(result, dict) else None

    def hotwords(self, refresh=False):
        if self.client is None:
            return None
        if refresh:
            try:
                self.client.post('/v1/hotwords/refresh-rime').raise_for_status()
            except httpx.HTTPError:
                return None
        data = self.get_vocabulary()
        return data.get('terms') if data else None

    def history(self):
        return self.get('/v1/history?limit=10', [])

    def finalize(self, draft, asr, context, audio=None):
        fallback = {'text': asr or draft, 'asr_text': asr or draft,
                    'asr_source': 'local_offline', 'llm_status': 'offline'}
        if self.client is None:
            return fallback
        fields = {'draft_text': draft, 'asr_text': asr, 'context': context}
        if audio is not None:
            fields['context'] = json.dumps(context, ensure_ascii=False)
            body = {'data': fields, 'files': {'audio': audio}}
        else:
            body = {'json': fields}
        try:
            response = self.client.post('/v1/voice/finalize', timeout=httpx.Timeout(22, connect=1.5), **body)
            result = response.raise_for_status().json()
            if result.get('text'):
                return result
        except (httpx.HTTPError, ValueError, AttributeError):
            pass
        return fallback
