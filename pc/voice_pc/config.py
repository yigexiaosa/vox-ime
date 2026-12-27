from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]
OFFLINE = ROOT / 'models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17'


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / '.env', extra='ignore')
    voice_route: Literal['auto', 'hub', 'direct', 'local'] = 'auto'
    dashscope_api_key: str = ''
    dashscope_asr_model: str = 'qwen3-asr-flash'
    dashscope_asr_url: str = 'https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation'
    fallback_asr_base_url: str = ''
    fallback_asr_api_key: str = ''
    fallback_asr_model: str = ''
    llm_base_url: str = 'https://api.deepseek.com/v1'
    llm_model: str = 'deepseek-chat'
    llm_api_key: str = ''
    llm_disable_thinking: bool = True
    punctuation_style: Literal['auto', 'casual', 'formal'] = 'auto'
    direct_max_units: int = 3
    hub_url: str = ''
    hub_auth_token: str = ''
    webdav_url: str = ''
    webdav_user: str = ''
    webdav_password: str = ''
    clipboard_sync_enabled: bool = False
    clipboard_sync_interval_sec: float = 2.0
    clipboard_sync_max_chars: int = 100000
    clipboard_sync_blocked_apps: str = ''
    weasel_dir: str = ''
    weasel_native_bridge: bool = True
    hide_native_hud: bool = False
    rime_sync_dir: str = ''
    rime_device_id: str = 'pc_windows'
    pc_asr_auth_token: str = ''
    pc_asr_host: str = '127.0.0.1'
    pc_asr_port: int = 8766
    asr_provider: Literal['auto', 'cpu', 'cuda'] = 'cpu'
    hotkey: Literal['right_alt', 'right_ctrl', 'f8', 'caps_lock', 'mouse_x2'] = 'right_alt'
    hotkey_mode: Literal['hold', 'toggle'] = 'hold'
    release_debounce_ms: int = 150
    undo_hotkey: str = 'ctrl+alt+z'
    cloud_asr_finalize: bool = True
    screen_ocr_enabled: bool = False
    screen_ocr_max_chars: int = 1200
    screen_ocr_max_side: int = 1300
    screen_ocr_device: Literal['auto', 'cuda', 'cpu'] = 'auto'
    screen_ocr_cuda_mem_limit_mb: int = 512
    screen_ocr_cuda_max_vram_percent: float = 70.0
    screen_ocr_cuda_recovery_sec: float = 120.0
    screen_ocr_vram_poll_sec: float = 5.0
    screen_ocr_idle_unload_sec: int = 120
    screen_ocr_max_boxes: int = 32
    screen_ocr_blocked_apps: str = ('KeePass.exe,KeePassXC.exe,1Password.exe,Bitwarden.exe,'
                                    'CredentialUIBroker.exe,LockApp.exe,mstsc.exe')
    pre_roll_ms: int = 400
    mic_device: str = ''
