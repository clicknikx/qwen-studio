"""Paths and persistent settings (data/settings.json)."""
import json
import os
import threading
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = APP_ROOT / 'data'
DATA_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS_FILE = DATA_DIR / 'settings.json'
HISTORY_FILE = DATA_DIR / 'history.json'

COMFY_ROOT = Path(os.environ.get('COMFY_ROOT', r'A:\ComfyUI'))
COMFY_OUTPUT = COMFY_ROOT / 'output'
COMFY_INPUT = COMFY_ROOT / 'input'
COMFY_MODELS = COMFY_ROOT / 'models'
COMFY_HOST = os.environ.get('COMFY_HOST', '127.0.0.1:8188')
COMFY_URL = f'http://{COMFY_HOST}'
COMFY_WS_URL = f'ws://{COMFY_HOST}/ws'
VENV_PYTHON = COMFY_ROOT / 'venv' / 'Scripts' / 'python.exe'

COMFY_OUTPUT.mkdir(parents=True, exist_ok=True)
COMFY_INPUT.mkdir(parents=True, exist_ok=True)
TRASH_DIR = COMFY_OUTPUT / '_qwenstudio_trash'

LUTHEOS_BASE_URL = os.environ.get('LUTHEOS_BASE_URL', 'https://lutheos.com/v1')

DEFAULTS = {
    # model files (ComfyUI/models/...)
    'unet': 'qwen-image-2.1-UC-fp8.safetensors',
    'unet_weight_dtype': 'default',
    'text_encoder': 'qwen3vl_8b_int8_convrot.safetensors',
    'vae': 'qwen_image_2.1_vae_bf16.safetensors',
    # KV cache for edit workflows (QwenImage21Cache)
    'cache_device': 'auto',
    'cache_dtype': 'default',
    # sampling defaults
    'sampler': 'euler',
    'scheduler': 'simple',
    'default_steps': 25,
    # Lutheos agent
    'lutheos_api_key': '',
    'lutheos_model': 'glm-5.3-flash',
    'lutheos_vision_model': 'glm-5.3-flash',
    'agent_auto_enhance': False,
    'agent_max_steps': 12,
}

_lock = threading.Lock()


def load_settings() -> dict:
    data = dict(DEFAULTS)
    if SETTINGS_FILE.exists():
        try:
            data.update(json.loads(SETTINGS_FILE.read_text(encoding='utf-8')))
        except Exception:
            pass
    if not data.get('lutheos_api_key') and os.environ.get('LUTHEOS_API_KEY'):
        data['lutheos_api_key'] = os.environ['LUTHEOS_API_KEY']
    return data


def save_settings(update: dict) -> dict:
    with _lock:
        current = load_settings()
        for k, v in update.items():
            if k in DEFAULTS:
                current[k] = v
        SETTINGS_FILE.write_text(json.dumps(current, indent=2), encoding='utf-8')
        return current


def public_settings() -> dict:
    """Settings safe to send to the browser: the API key is never returned, only whether it is set."""
    s = load_settings()
    key = s.pop('lutheos_api_key', '') or ''
    s['lutheos_key_set'] = bool(key)
    s['lutheos_key_hint'] = (key[:5] + '…' + key[-4:]) if len(key) > 12 else ('set' if key else '')
    return s
