from pathlib import Path

from .config_store import (AppConfig, AppSecrets, InputConfig, OcrConfig, SyncConfig,
                           UiConfig, load_config_bundle, migrate_legacy_env)

ROOT = Path(__file__).resolve().parents[1]
OFFLINE = ROOT / 'models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17'

_FLAT = {
    'voice_route': 'route', 'asr_provider': 'asr.local.provider', 'cloud_asr_finalize': 'asr.enabled',
    'dashscope_asr_model': 'asr.profiles.dashscope_qwen.model',
    'dashscope_asr_url': 'asr.profiles.dashscope_qwen.url',
    'fallback_asr_base_url': 'asr.profiles.openai_whisper.url',
    'fallback_asr_model': 'asr.profiles.openai_whisper.model',
    'llm_base_url': 'llm.profiles.deepseek_official.base_url', 'llm_model': 'llm.profiles.deepseek_official.model',
    'llm_disable_thinking': 'llm.profiles.deepseek_official.disable_thinking',
    'direct_max_units': 'refine.direct_max_units', 'punctuation_style': 'refine.punctuation_style',
    'pc_asr_host': 'local_asr_server.host', 'pc_asr_port': 'local_asr_server.port',
    **{name: f'input.{name}' for name in InputConfig.model_fields},
    **{name: f'sync.{name}' for name in SyncConfig.model_fields},
    **{name: f'ui.{name}' for name in UiConfig.model_fields},
    **{f'screen_ocr_{name}': f'ocr.{name}' for name in OcrConfig.model_fields},
}
_KEYS = {'dashscope_api_key': 'asr.dashscope_qwen', 'fallback_asr_api_key': 'asr.openai_whisper',
         'llm_api_key': 'llm.deepseek_official', 'webdav_password': 'webdav_password',
         'hub_auth_token': 'hub_auth_token', 'pc_asr_auth_token': 'pc_asr_auth_token'}


def _from_flat(values):
    app = AppConfig().model_dump(by_alias=True)
    secrets = AppSecrets().model_dump()
    for name, value in values.items():
        path = _FLAT.get(name) or _KEYS.get(name)
        if path:
            target = secrets if name in _KEYS else app
            *parents, key = path.split('.')
            for parent in parents:
                target = target[parent]
            target[key] = value
    return AppConfig.model_validate(app), AppSecrets.model_validate(secrets)


class Settings:
    def __init__(self, *, root=ROOT, app=None, secrets=None, _env_file=..., **values):
        if app is not None:
            self.app, self.secrets = app, secrets or AppSecrets()
        elif _env_file is None or values:
            self.app, self.secrets = _from_flat(values)
        elif _env_file is not ...:
            self.app, self.secrets = migrate_legacy_env(Path(_env_file))
        else:
            self.app, self.secrets = load_config_bundle(root)

    def __getattr__(self, name):
        if name in _KEYS:
            if name == 'llm_api_key':
                return self.llm_api_key_for(self.app.llm.active)
            value = self.secrets
            path = _KEYS[name]
        elif name in _FLAT:
            if name in ('llm_model', 'llm_base_url', 'llm_disable_thinking'):
                return getattr(self.active_llm_profile(), name[4:])
            value = self.app
            path = _FLAT[name]
        else:
            raise AttributeError(name)
        for key in path.split('.'):
            value = value.get(key) if isinstance(value, dict) else getattr(value, key)
            if value is None:
                return ''
        return value

    def active_asr_profile(self):
        return self.app.asr.profiles[self.app.asr.active]

    def fallback_asr_profile(self):
        return self.app.asr.profiles.get(self.app.asr.fallback)

    def active_llm_profile(self):
        return self.app.llm.profiles[self.app.llm.active]

    def asr_api_key(self, profile_id):
        return self.secrets.asr.get(profile_id, '')

    def llm_api_key_for(self, profile_id):
        return self.secrets.llm.get(profile_id, '')
