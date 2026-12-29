from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]


class HubSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / '.env', extra='ignore')
    data_dir: Path = ROOT / 'data'
    hub_host: str = '127.0.0.1'
    hub_port: int = 8765
    webdav_host: str = '127.0.0.1'
    webdav_port: int = 8767
    webdav_user: str = 'voice'
    webdav_password: str = ''
    hub_auth_token: str = ''
    pc_asr_url: str = ''
    pc_asr_auth_token: str = ''
    llm_base_url: str = 'https://api.deepseek.com/v1'
    llm_model: str = 'deepseek-flash'
    llm_api_key: str = ''
    llm_disable_thinking: bool = True
    punctuation_style: Literal['auto', 'casual', 'formal'] = 'auto'
    direct_max_units: int = 3
    dashscope_api_key: str = ''
    dashscope_asr_model: str = 'qwen3-asr-flash'
    dashscope_asr_url: str = 'https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation'
    fallback_asr_base_url: str = ''
    fallback_asr_api_key: str = ''
    fallback_asr_model: str = ''

    def prepare_webdav(self):
        root = self.data_dir / 'webdav'
        for directory in ('rime', 'clipboard'):
            (root / directory).mkdir(parents=True, exist_ok=True)
        return root
