import base64
import io
import json
import logging
import re
import wave
from time import monotonic
from urllib.parse import urlsplit

import httpx

from .config_store import RefineConfig

_INVISIBLE = re.compile('[\u200b\u2060\ufeff\ufffc]')
_UNITS = re.compile(r"[\u3400-\u9fff]|[A-Za-z0-9]+(?:[.\-_'][A-Za-z0-9]+)*")
_COLLAPSE_UNITS = re.compile(r"[\u3400-\u9fff]|[0-9]|[A-Za-z]+(?:['\-_][A-Za-z]+)*")
_DIGITS = '零一二三四五六七八九'
_VERSION = re.compile(rf'(?<=[A-Za-z]) *([{_DIGITS}])点([{_DIGITS}])(?![{_DIGITS}十百刻分秒])')
_DEFAULTS = RefineConfig()


def visible(text: str) -> str:
    return _INVISIBLE.sub('', text).strip()


def units(text: str) -> int:
    return len(_UNITS.findall(text))


def _collapse_units(text: str) -> int:
    return len(_COLLAPSE_UNITS.findall(text))


def collapsed(spoken: str, polished: str, min_units=8, min_ratio=0.5) -> bool:
    original = _collapse_units(spoken)
    return original >= min_units and _collapse_units(polished) < original * min_ratio


def spoken_versions_to_digits(text: str) -> str:
    def normalize(match):
        return f' {_DIGITS.index(match[1])}.{_DIGITS.index(match[2])}'
    return _VERSION.sub(normalize, text)


def is_chat_app(app_name: str, chat_apps=None) -> bool:
    executable = re.split(r'[/\\]', app_name.strip().casefold())[-1].removesuffix('.exe')
    apps = _DEFAULTS.chat_apps if chat_apps is None else chat_apps
    return executable in {app.strip().casefold().removesuffix('.exe') for app in apps}


def apply_punctuation_style(text: str, style: str, app_name: str = '', chat_apps=None) -> str:
    if style == 'casual' or (style == 'auto' and is_chat_app(app_name, chat_apps)):
        return text.removesuffix('。')
    return text


_SIMPLE = re.compile(r'[\u3400-\u9fff0-9，。！？、：；,.!?:;\s]+')


def _unwrap_llm_output(result: str, base_text: str) -> str:
    text = visible(result)
    if not text or base_text.startswith(('{', '```')):
        return text
    fence = re.fullmatch(r'```(?:json|text|markdown)?\s*(.*?)\s*```', text, flags=re.S | re.I)
    if fence and '```' not in fence[1]:
        text = visible(fence[1])
    if text.startswith('{') and text.endswith('}'):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return text
        if isinstance(parsed, dict):
            for key in ('voice', 'text', 'result', 'output', 'content', 'selected_text'):
                if isinstance(parsed.get(key), str):
                    return visible(parsed[key])
            if len(parsed) == 1:
                value = next(iter(parsed.values()))
                if isinstance(value, str):
                    return visible(value)
    return text


def apply_corrections(text, corrections):
    words = sorted(filter(None, corrections), key=len, reverse=True)
    if not words:
        return text
    return re.sub('|'.join(map(re.escape, words)), lambda match: corrections[match[0]], text)


def matches_rule(rules, name, text):
    pattern = getattr(rules, name)
    try:
        return pattern and re.search(pattern, text)
    except (re.error, OverflowError):
        logging.warning('Invalid %s, using default', name)
        return re.search(getattr(_DEFAULTS, name), text)


def choose_tier(text, mode, context, direct_max_units=3, rules=None):
    if mode in ('raw', 'rewrite'):
        return mode
    if isinstance(direct_max_units, RefineConfig):
        rules = direct_max_units
    if rules is not None:
        direct_max_units = rules.direct_max_units
    rules = rules or _DEFAULTS
    count = units(text)
    if (count >= rules.restructure_min_units or matches_rule(rules, 'correction_pattern', text)
            or matches_rule(rules, 'discourse_pattern', text)):
        return 'restructure'
    if (count >= rules.medium_min_units or matches_rule(rules, 'filler_pattern', text)
            or matches_rule(rules, 'stutter_pattern', text)):
        return 'medium'
    clauses = [part for part in re.split(r'[，,。！？!?；;：:\n]+', text) if part.strip()]
    if (mode == 'dictation' and 0 < count <= direct_max_units and _SIMPLE.fullmatch(text)
            and len(clauses) <= 2 and not context.get('selected_text')):
        return 'direct'
    return 'light'


def format_asr_terms(stable_terms, screen_terms=(), *, max_stable=96, max_stable_chars=450,
                     max_screen=24, max_chars=600) -> str:
    # 固定为屏幕词留出空间，避免屏幕内容改变时连带截短个人词库。
    terms = []
    seen = set()
    used = 0
    for source, count_limit, char_limit in (
        (stable_terms, max_stable, min(max_stable_chars, max_chars)),
        (screen_terms, max_screen, max_chars),
    ):
        start = len(terms)
        for term in source:
            if not term or term in seen:
                continue
            added = len(term) + int(bool(terms))
            if len(terms) - start >= count_limit or used + added > char_limit:
                break
            terms.append(term)
            seen.add(term)
            used += added
    return '、'.join(terms)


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


def _configured(url, model, key):
    return bool(url and model and (key or urlsplit(url).hostname in ('localhost', '127.0.0.1', '::1')))


def _options(profile, key):
    return dict(headers={'Authorization': f'Bearer {key}'} if key else {},
                timeout=httpx.Timeout(profile.timeout_sec, connect=profile.connect_timeout_sec))


def _transcribe(client, profile, key, audio, terms):
    filename, content, mime = audio
    if profile.kind == 'dashscope':
        mime = (mime or '').partition(';')[0].strip().lower() or 'audio/wav'
        data = f'data:{mime};base64,{base64.b64encode(content).decode("ascii")}'
        prompt = profile.prompt_prefix + terms if terms else ''
        response = client.post(profile.url, **_options(profile, key), json={
            'model': profile.model,
            'input': {'messages': [
                {'role': 'system', 'content': [{'text': prompt}]},
                {'role': 'user', 'content': [{'audio': data}]},
            ]},
            'parameters': {'asr_options': {'enable_itn': profile.enable_itn}},
        })
        payload = response.raise_for_status().json()
        if not isinstance(payload, dict) or not isinstance(payload.get('output'), dict):
            raise ValueError('Invalid ASR response')
        return _extract_dashscope_text(payload)
    response = client.post(profile.url.rstrip('/') + '/audio/transcriptions', **_options(profile, key),
                           files={'file': (filename, content, mime)}, data={'model': profile.model, 'prompt': terms})
    return response.raise_for_status().json()['text'].strip()


def _complete(client, profile, key, messages):
    body = {'model': profile.model, 'messages': messages, 'temperature': profile.temperature}
    if profile.disable_thinking:
        body['thinking'] = {'type': 'disabled'}
    url = profile.base_url.rstrip('/') + '/chat/completions'
    response = client.post(url, **_options(profile, key), json=body)
    if response.status_code in (400, 422) and 'thinking' in body:
        del body['thinking']
        response = client.post(url, **_options(profile, key), json=body)
    result = response.raise_for_status().json()['choices'][0]['message']['content']
    return visible(re.sub(r'<think>.*?(?:</think>|\Z)', '', result, flags=re.S | re.I))


def _probe(profile, key, client, *, asr):
    if not _configured(profile.url if asr else profile.base_url, profile.model, key):
        return False, '请先填写地址、模型和密钥'
    start = monotonic()
    http = client or httpx.Client(trust_env=False)
    try:
        if asr:
            buffer = io.BytesIO()
            with wave.open(buffer, 'wb') as wav:
                wav.setparams((1, 2, 16000, 0, 'NONE', ''))
                wav.writeframes(bytes(32000))
            _transcribe(http, profile, key, ('test.wav', buffer.getvalue(), 'audio/wav'), '')
        elif not _complete(http, profile, key, [{'role': 'user', 'content': '请只回复 OK'}]):
            return False, '模型返回空内容'
        return True, f'连接成功 · {(monotonic()-start)*1000:.0f} 毫秒'
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code in (401, 403):
            return False, f'密钥无效或无权限 · HTTP {code}'
        if code == 404:
            return False, '接口或模型不存在 · 请检查地址与模型名'
        if code == 400:
            return False, '参数或模型名不被接受 · HTTP 400'
        if code == 429:
            return False, '请求频率超限或余额不足 · HTTP 429'
        return False, f'请求失败 · HTTP {code}'
    except httpx.TimeoutException:
        return False, '请求超时'
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, KeyError, IndexError, AttributeError):
        return False, '连接失败或响应格式不兼容'
    finally:
        if client is None:
            http.close()


def test_asr_connection(profile, api_key, client=None):
    return _probe(profile, api_key, client, asr=True)


def test_llm_connection(profile, api_key, client=None):
    return _probe(profile, api_key, client, asr=False)


class DirectClient:
    def __init__(self, settings, *, client=None):
        self.settings = settings
        self._owns_client = client is None
        self.client = client if client is not None else httpx.Client(trust_env=False)

    def _asr_candidates(self):
        config = self.settings.app.asr
        for name in dict.fromkeys([config.active, config.fallback]):
            if not name:
                continue
            profile = config.profiles[name]
            key = self.settings.asr_api_key(name)
            if _configured(profile.url, profile.model, key):
                yield profile, key

    @property
    def asr_configured(self):
        return next(self._asr_candidates(), None) is not None

    @property
    def llm_configured(self):
        profile = self.settings.active_llm_profile()
        return self.settings.app.llm.enabled and _configured(profile.base_url, profile.model, self.settings.llm_api_key)

    @property
    def configured(self):
        return self.asr_configured or self.llm_configured

    def close(self):
        if self._owns_client:
            self.client.close()

    def transcribe(self, audio, hotwords, screen_terms=()):
        rules = self.settings.app.refine
        for profile, key in self._asr_candidates():
            dashscope = profile.kind == 'dashscope'
            terms = format_asr_terms(hotwords, screen_terms, max_stable=rules.asr_max_stable,
                                     max_stable_chars=rules.asr_max_stable_chars, max_screen=rules.asr_max_screen,
                                     max_chars=rules.asr_max_chars if dashscope else rules.compatible_max_chars)
            try:
                text = _transcribe(self.client, profile, key, audio, terms)
                if any(ch.isalnum() for ch in text):
                    return text, 'dashscope' if dashscope else 'cloud'
            except (httpx.HTTPError, httpx.InvalidURL, ValueError, AttributeError, TypeError, KeyError):
                continue
        return None, 'local_offline'

    def will_refine(self, text, mode, context=None) -> bool:
        if mode == 'raw' or not self.llm_configured:
            return False
        spoken = spoken_versions_to_digits(visible(text))
        return choose_tier(spoken, mode, context or {}, self.settings.app.refine) != 'direct'

    def finalize(self, draft, asr, context, audio=None, hotwords=()):
        cloud, source = None, 'local'
        if audio and self.asr_configured:
            cloud, source = self.transcribe(audio, hotwords, context.get('screen_terms', ()))
        spoken = visible(cloud or asr or draft)
        mode = 'rewrite' if visible(context.get('selected_text', '')) else 'dictation'
        if spoken:
            text, status, tier = self.refine(spoken, mode, context, hotwords)
        else:
            text, status, tier = '', 'skipped', 'raw'
        return {'text': text, 'asr_text': spoken, 'asr_source': source, 'llm_status': status,
                'polish_tier': tier, 'route_used': 'direct', 'mode': mode}

    def refine(self, base_text, mode, context, hotwords):
        text, status, tier = self._refine(base_text, mode, context, {'terms': hotwords, 'corrections': {}})
        if mode == 'rewrite' and status != 'ok':
            return '', 'fallback', tier
        return text, status, tier

    def complete(self, messages):
        return _complete(self.client, self.settings.active_llm_profile(), self.settings.llm_api_key, messages)

    def _refine(self, base_text, mode, context, vocabulary):
        config = self.settings
        rules = config.app.refine
        base_text = visible(base_text)
        if mode == 'raw':
            return base_text, 'skipped', 'raw'
        base_text = spoken_versions_to_digits(base_text)
        context = dict(context)
        for key in ('before_cursor', 'selected_text'):
            context[key] = visible(context.get(key, ''))
        screen_text = visible(context.pop('screen_context', ''))[:config.screen_ocr_max_chars]
        if screen_text:
            context['screen_context'] = screen_text
        screen_terms = list(dict.fromkeys(
            term[:rules.max_term_chars] for raw in context.pop('screen_terms', []) if (term := visible(raw))
        ))[:rules.max_screen_terms]
        if screen_terms:
            context['screen_terms'] = screen_terms
        tier = choose_tier(base_text, mode, context, rules)
        app = context.get('app_name', '')
        style = config.punctuation_style
        if style == 'auto':
            style = 'casual' if is_chat_app(app, rules.chat_apps) else 'formal'
        corrections = {**vocabulary['corrections'], **rules.corrections}

        def finish(text):
            return apply_punctuation_style(apply_corrections(text, corrections), style, app)

        fallback = finish(base_text) or base_text
        if tier == 'direct':
            return fallback, 'direct', tier
        if not self.llm_configured:
            return fallback, 'unconfigured', tier
        prompts = rules.prompts
        instruction = (prompts.rewrite_system.replace('{task}', prompts.tiers.rewrite)
                       if tier == 'rewrite' else prompts.dictation_system)
        hotwords = list(dict.fromkeys([
            *vocabulary.get('manual_terms', []), *vocabulary.get('rime_terms', []),
            *vocabulary.get('terms', []),
        ]))[:rules.max_hotwords]
        voice_for_llm = base_text.removesuffix('。') or base_text
        payload = {'hotwords': hotwords, 'corrections': corrections}
        if tier != 'rewrite':
            payload['task'] = getattr(prompts.tiers, tier)
        payload['context'] = context
        payload['voice'] = voice_for_llm
        messages = [{'role': 'system', 'content': instruction},
                    {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]
        try:
            result = _unwrap_llm_output(self.complete(messages), base_text)
            if (tier != 'rewrite' and rules.collapse_enabled and
                    collapsed(base_text, result, rules.collapse_min_units, rules.collapse_min_ratio)):
                return fallback, 'guarded', tier
            final = finish(result)
            if final:
                return final, 'ok', tier
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError, AttributeError, IndexError):
            pass
        return fallback, 'fallback', tier
