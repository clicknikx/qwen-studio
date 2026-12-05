"""ComfyUI engine: builds the official Qwen-Image 2.1 graph, runs a job queue and keeps the gallery."""
import asyncio
import base64
import json
import math
import os
import random
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiohttp
from PIL import Image, ImageFilter, ImageOps

from . import config as C
from .presets import ASPECTS, QUALITY_STEPS, TRANSPARENT_EDIT_SUFFIX, TRANSPARENT_T2I_WRAP

MAX_REFS = 10
SAVE_NODE = '9'
SAVE_PREFIX = 'QwenStudio'


# --------------------------------------------------------------------------------------
# Event hub (browser websockets)
# --------------------------------------------------------------------------------------
class Hub:
    def __init__(self):
        self.clients = set()

    async def send(self, msg: dict):
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_json(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


hub = Hub()


# --------------------------------------------------------------------------------------
# ComfyUI process / HTTP helpers
# --------------------------------------------------------------------------------------
def comfy_online() -> bool:
    try:
        with urllib.request.urlopen(f'{C.COMFY_URL}/system_stats', timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


_launch_lock = threading.Lock()


def ensure_comfy(wait: int = 90) -> bool:
    if comfy_online():
        return True
    with _launch_lock:
        if comfy_online():
            return True
        if not C.VENV_PYTHON.exists():
            print('[QwenStudio] ComfyUI venv not found:', C.VENV_PYTHON)
            return False
        print('[QwenStudio] Starting ComfyUI engine…')
        host, port = C.COMFY_HOST.split(':')
        subprocess.Popen(
            [str(C.VENV_PYTHON), 'main.py', '--listen', host, '--port', port, '--preview-method', 'auto'],
            cwd=str(C.COMFY_ROOT),
            creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NEW_CONSOLE) if os.name == 'nt' else 0,
        )
        for _ in range(wait):
            time.sleep(1)
            if comfy_online():
                print('[QwenStudio] ComfyUI online.')
                return True
    print('[QwenStudio] ComfyUI did not come online in time.')
    return False


async def comfy_get(path: str):
    async with aiohttp.ClientSession() as s:
        async with s.get(f'{C.COMFY_URL}{path}', timeout=aiohttp.ClientTimeout(total=10)) as r:
            r.raise_for_status()
            return await r.json()


async def comfy_post(path: str, payload: Optional[dict] = None):
    async with aiohttp.ClientSession() as s:
        async with s.post(f'{C.COMFY_URL}{path}', json=payload or {}, timeout=aiohttp.ClientTimeout(total=30)) as r:
            text = await r.text()
            if r.status != 200:
                raise RuntimeError(f'ComfyUI {path} → {r.status}: {text[:2000]}')
            try:
                return json.loads(text) if text else {}
            except Exception:
                return {}


def list_models() -> dict:
    def files(sub, exts=('.safetensors', '.gguf', '.ckpt', '.pt', '.sft')):
        d = C.COMFY_MODELS / sub
        if not d.exists():
            return []
        return sorted(p.name for p in d.iterdir() if p.suffix.lower() in exts)
    return {
        'unet': files('diffusion_models') + [f for f in files('unet') if f not in files('diffusion_models')],
        'text_encoder': files('text_encoders') + [f for f in files('clip') if f not in files('text_encoders')],
        'vae': files('vae'),
        'unet_weight_dtype': ['default', 'fp8_e4m3fn', 'fp8_e4m3fn_fast', 'fp8_e5m2'],
        'cache_device': ['auto', 'gpu', 'cpu', 'off'],
        'cache_dtype': ['default', 'int8', 'int4'],
        'sampler': ['euler', 'euler_ancestral', 'heun', 'dpmpp_2m', 'dpmpp_2m_sde', 'res_multistep', 'uni_pc', 'lcm', 'er_sde'],
        'scheduler': ['simple', 'normal', 'karras', 'exponential', 'sgm_uniform', 'beta', 'linear_quadratic', 'kl_optimal'],
    }


# --------------------------------------------------------------------------------------
# Images / uploads
# --------------------------------------------------------------------------------------
def save_upload(raw: bytes, original_name: str = 'image.png', prefix: str = 'ref') -> dict:
    name = f'{prefix}_{uuid.uuid4().hex[:12]}.png'
    path = C.COMFY_INPUT / name
    tmp = C.COMFY_INPUT / (name + '.tmp')
    tmp.write_bytes(raw)
    try:
        with Image.open(tmp) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode not in ('RGB', 'RGBA'):
                im = im.convert('RGBA' if ('A' in im.getbands() or 'transparency' in im.info) else 'RGB')
            im.save(path, 'PNG')
        tmp.unlink(missing_ok=True)
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise ValueError(f'Not a readable image: {e}')
    return image_info(name, 'input', original_name)


def image_info(filename: str, kind: str = 'input', original_name: str = '') -> dict:
    path = (C.COMFY_INPUT if kind == 'input' else C.COMFY_OUTPUT) / filename
    w = h = 0
    alpha = False
    try:
        with Image.open(path) as im:
            w, h = im.size
            if im.mode == 'RGBA':
                lo, _ = im.getchannel('A').getextrema()
                alpha = lo < 250
    except Exception:
        pass
    return {'filename': filename, 'kind': kind, 'url': f'/api/image/{filename}?type={kind}',
            'width': w, 'height': h, 'has_alpha': alpha, 'original_name': original_name or filename}


def output_to_input(filename: str) -> dict:
    """Copy a gallery image into ComfyUI/input so it can be used as a reference."""
    src = C.COMFY_OUTPUT / Path(filename).name
    if not src.exists():
        src = C.COMFY_INPUT / Path(filename).name
        if src.exists():
            return image_info(src.name, 'input')
        raise FileNotFoundError(filename)
    name = f'ref_{uuid.uuid4().hex[:12]}.png'
    shutil.copyfile(src, C.COMFY_INPUT / name)
    return image_info(name, 'input', filename)


def resolve_ref(ref: str) -> str:
    """Accept an input filename, an output (gallery) filename or a gallery id → input filename."""
    ref = (ref or '').strip()
    if not ref:
        raise ValueError('empty reference')
    if ref.startswith('/api/image/'):
        ref = ref.split('/api/image/')[1].split('?')[0]
    name = Path(ref).name
    if (C.COMFY_INPUT / name).exists():
        return name
    entry = gallery.get(ref)
    if entry:
        name = entry['filename']
    if (C.COMFY_OUTPUT / name).exists():
        return output_to_input(name)['filename']
    raise FileNotFoundError(f'Reference not found: {ref}')


def size_from_aspect(aspect: str, megapixels: float) -> tuple:
    a, b = ASPECTS.get(aspect, (1, 1))
    px = max(0.1, min(4.2, float(megapixels))) * 1024 * 1024
    w = round(math.sqrt(px * a / b) / 32) * 32
    h = round(math.sqrt(px * b / a) / 32) * 32
    return max(256, min(3072, w)), max(256, min(3072, h))


def edit_canvas(filename: str, resolution: int) -> tuple:
    with Image.open(C.COMFY_INPUT / filename) as im:
        iw, ih = im.size
    if resolution and resolution > 0:
        ratio = iw / ih
        w = round(math.sqrt(resolution * resolution * ratio) / 32) * 32
        h = round(math.sqrt(resolution * resolution / ratio) / 32) * 32
    else:
        w, h = round(iw / 32) * 32, round(ih / 32) * 32
    return max(32, w), max(32, h)


# --------------------------------------------------------------------------------------
# Request normalisation + graph
# --------------------------------------------------------------------------------------
def normalize(req: dict) -> dict:
    s = C.load_settings()
    p: Dict[str, Any] = {}
    p['prompt'] = (req.get('prompt') or '').strip()
    p['negative_prompt'] = (req.get('negative_prompt') or '').strip()
    p['transparent'] = bool(req.get('transparent'))
    p['task'] = req.get('task') or ''
    refs = [r for r in (req.get('references') or req.get('reference_images') or []) if r]
    if req.get('reference_image'):
        refs.insert(0, req['reference_image'])
    refs = [resolve_ref(r) for r in refs][:MAX_REFS]
    p['references'] = refs
    p['mask'] = resolve_ref(req['mask']) if req.get('mask') else ''
    if p['mask'] and not refs:
        raise ValueError('A mask needs a target image (reference 1).')
    if p['mask'] and len(refs) >= MAX_REFS:
        p['references'] = refs = refs[:MAX_REFS - 1]
    p['keep_unmasked'] = bool(req.get('keep_unmasked', bool(p['mask'])))
    p['mask_feather'] = int(req.get('mask_feather', 8))
    p['mode'] = 'edit' if refs else 'create'
    if not p['prompt']:
        if p['mode'] == 'edit' and p['transparent']:
            p['prompt'] = 'Remove the background, and output a PNG image'
        else:
            raise ValueError('Prompt is empty.')

    q = req.get('quality')
    steps = req.get('steps')
    if steps in (None, '', 0):
        steps = QUALITY_STEPS.get(str(q).lower(), s.get('default_steps', 25)) if q else s.get('default_steps', 25)
    p['steps'] = max(1, min(150, int(steps)))
    p['cfg'] = max(1.0, min(20.0, float(req.get('cfg') or 1.0)))
    seed = req.get('seed')
    p['seed'] = int(seed) if seed not in (None, '', -1, '-1') and int(seed) >= 0 else random.randint(1, 2 ** 48)
    p['sampler'] = req.get('sampler') or s['sampler']
    p['scheduler'] = req.get('scheduler') or s['scheduler']
    p['aspect_ratio'] = req.get('aspect_ratio') or '1:1'
    p['megapixels'] = float(req.get('megapixels') or 1.0)
    p['custom_size'] = bool(req.get('custom_size'))
    p['ref_resolution'] = max(0, min(2048, int(req.get('ref_resolution', 1024) or 0)))
    if req.get('width') and req.get('height') and p['aspect_ratio'] == 'custom':
        w, h = int(req['width']), int(req['height'])
        p['width'], p['height'] = max(256, round(w / 32) * 32), max(256, round(h / 32) * 32)
    else:
        p['width'], p['height'] = size_from_aspect(p['aspect_ratio'], p['megapixels'])
    if p['mode'] == 'edit' and not p['custom_size']:
        p['width'], p['height'] = edit_canvas(refs[0], p['ref_resolution'])
    p['count'] = max(1, min(16, int(req.get('count') or 1)))
    p['model'] = {k: req.get(k) or s[k] for k in ('unet', 'unet_weight_dtype', 'text_encoder', 'vae', 'cache_device', 'cache_dtype')}

    # final prompt actually sent to the model
    fp = p['prompt']
    if p['transparent']:
        if p['mode'] == 'create' and 'rgba' not in fp.lower():
            fp = TRANSPARENT_T2I_WRAP.format(prompt=fp.rstrip('. '))
        elif p['mode'] == 'edit' and 'png' not in fp.lower() and 'transparent' not in fp.lower():
            fp = fp.rstrip() + TRANSPARENT_EDIT_SUFFIX
    if p['mask']:
        # Official layout: original image + separate mask as the first two inputs.
        # The mask becomes <image2>, so the user's <image2>… shift up by one.
        fp = re.sub(r'<image(\d+)>', lambda m: f'<image{int(m.group(1)) + 1}>' if int(m.group(1)) >= 2 else m.group(0), fp)
        fp = (f'<image2> is a mask for <image1>. In the white area of the mask: {fp.rstrip(". ")}. '
              f'Keep everything outside the masked area of <image1> unchanged.')
    p['final_prompt'] = fp
    return p


def build_graph(p: dict, seed: int) -> dict:
    m = p['model']
    refs = list(p['references'])
    images = (refs[:1] + [p['mask']] + refs[1:]) if p['mask'] else refs
    g = {
        '1': {'class_type': 'UNETLoader', 'inputs': {'unet_name': m['unet'], 'weight_dtype': m['unet_weight_dtype']}},
        '2': {'class_type': 'CLIPLoader', 'inputs': {'clip_name': m['text_encoder'], 'type': 'qwen_image', 'device': 'default'}},
        '3': {'class_type': 'VAELoader', 'inputs': {'vae_name': m['vae']}},
        '4': {'class_type': 'TextEncodeQwenImage21', 'inputs': {
            'clip': ['2', 0], 'prompt': p['final_prompt'], 'negative_prompt': p['negative_prompt'],
            'resolution': p['ref_resolution']}},
        '7': {'class_type': 'KSampler', 'inputs': {
            'seed': seed, 'steps': p['steps'], 'cfg': p['cfg'], 'sampler_name': p['sampler'],
            'scheduler': p['scheduler'], 'denoise': 1.0, 'model': ['1', 0],
            'positive': ['4', 0], 'negative': ['4', 1], 'latent_image': ['5', 0]}},
        '8': {'class_type': 'VAEDecode', 'inputs': {'samples': ['7', 0], 'vae': ['3', 0]}},
        SAVE_NODE: {'class_type': 'SaveImage', 'inputs': {'filename_prefix': SAVE_PREFIX, 'images': ['8', 0]}},
    }
    if images:
        g['4']['inputs']['vae'] = ['3', 0]
        for i, name in enumerate(images, start=1):
            g[f'L{i}'] = {'class_type': 'LoadImage', 'inputs': {'image': name}}
            # LoadImage splits alpha into a mask; re-join so RGBA references keep transparency
            g[f'J{i}'] = {'class_type': 'JoinImageWithAlpha', 'inputs': {'image': [f'L{i}', 0], 'alpha': [f'L{i}', 1]}}
            g['4']['inputs'][f'images.image_{i}'] = [f'J{i}', 0]
        g['6'] = {'class_type': 'QwenImage21Cache', 'inputs': {'model': ['1', 0], 'device': m['cache_device'], 'dtype': m['cache_dtype']}}
        g['7']['inputs']['model'] = ['6', 0]
    if images and not p['custom_size']:
        g['7']['inputs']['latent_image'] = ['4', 2]
    else:
        g['5'] = {'class_type': 'EmptyLatentImage', 'inputs': {'width': p['width'], 'height': p['height'], 'batch_size': 1}}
    return g


def postprocess(filename: str, p: dict) -> dict:
    """Flatten alpha for opaque images; paste masked edits back into the untouched original."""
    path = C.COMFY_OUTPUT / filename
    with Image.open(path) as im:
        im.load()
        out = im.convert('RGBA')
    if p['mask'] and p['keep_unmasked']:
        with Image.open(C.COMFY_INPUT / p['references'][0]) as base:
            base = base.convert('RGBA').resize(out.size, Image.LANCZOS)
        with Image.open(C.COMFY_INPUT / p['mask']) as mk:
            mk = mk.convert('L').resize(out.size, Image.LANCZOS)
        if p['mask_feather'] > 0:
            mk = mk.filter(ImageFilter.GaussianBlur(p['mask_feather']))
        out = Image.composite(out, base, mk)
    has_alpha = out.getchannel('A').getextrema()[0] < 250
    if p['transparent'] and has_alpha:
        out.save(path, 'PNG')
    else:
        out.convert('RGB').save(path, 'PNG')
        has_alpha = False
    return {'width': out.size[0], 'height': out.size[1], 'has_alpha': has_alpha}


# --------------------------------------------------------------------------------------
# Gallery (data/history.json)
# --------------------------------------------------------------------------------------
class Gallery:
    def __init__(self):
        self.lock = threading.Lock()
        self.items: List[dict] = []
        self.load()

    def load(self):
        if C.HISTORY_FILE.exists():
            try:
                self.items = json.loads(C.HISTORY_FILE.read_text(encoding='utf-8'))
            except Exception:
                self.items = []
        known = {i['filename'] for i in self.items}
        legacy = []
        for f in C.COMFY_OUTPUT.glob(f'{SAVE_PREFIX}_*.png'):
            if f.name not in known:
                info = image_info(f.name, 'output')
                legacy.append({'id': 'g_' + f.stem.lower(), 'filename': f.name, 'created': f.stat().st_mtime,
                               'prompt': '', 'mode': 'legacy', 'favorite': False,
                               'width': info['width'], 'height': info['height'], 'has_alpha': info['has_alpha']})
        if legacy:
            self.items.extend(legacy)
        self.items.sort(key=lambda x: x.get('created', 0), reverse=True)
        self.items = [i for i in self.items if (C.COMFY_OUTPUT / i['filename']).exists()]
        self.save()

    def save(self):
        tmp = C.HISTORY_FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.items, indent=1), encoding='utf-8')
        os.replace(tmp, C.HISTORY_FILE)

    def add(self, entry: dict):
        with self.lock:
            self.items.insert(0, entry)
            self.save()

    def get(self, key: str) -> Optional[dict]:
        key = Path(key).name
        for i in self.items:
            if i['id'] == key or i['filename'] == key:
                return i
        return None

    def update(self, key: str, **fields) -> Optional[dict]:
        with self.lock:
            e = self.get(key)
            if e:
                e.update(fields)
                self.save()
            return e

    def delete(self, key: str) -> bool:
        with self.lock:
            e = self.get(key)
            if not e:
                return False
            C.TRASH_DIR.mkdir(exist_ok=True)
            src = C.COMFY_OUTPUT / e['filename']
            if src.exists():
                shutil.move(str(src), str(C.TRASH_DIR / f'{int(time.time())}_{e["filename"]}'))
            self.items.remove(e)
            self.save()
            return True

    def query(self, q: str = '', favorites: bool = False, transparent: bool = False, limit: int = 60, offset: int = 0):
        items = self.items
        if q:
            ql = q.lower()
            items = [i for i in items if ql in (i.get('prompt') or '').lower() or ql in (i.get('task') or '').lower()]
        if favorites:
            items = [i for i in items if i.get('favorite')]
        if transparent:
            items = [i for i in items if i.get('has_alpha')]
        return {'total': len(items), 'items': [with_url(i) for i in items[offset:offset + limit]]}


def with_url(e: dict) -> dict:
    return {**e, 'url': f'/api/image/{e["filename"]}?type=output'}


gallery = Gallery()


# --------------------------------------------------------------------------------------
# Job queue
# --------------------------------------------------------------------------------------
class JobQueue:
    def __init__(self):
        self.jobs: Dict[str, dict] = {}
        self.order: List[str] = []
        self.queue: Optional[asyncio.Queue] = None
        self.current: Optional[str] = None
        self.sec_per_step_mp = 0.9  # running estimate: seconds per step per megapixel
        self.waiters: Dict[str, asyncio.Event] = {}

    def start(self):
        self.queue = asyncio.Queue()
        asyncio.get_event_loop().create_task(self.worker())

    def public(self, job: dict) -> dict:
        j = {k: v for k, v in job.items() if k not in ('graph',)}
        return j

    def eta(self, p: dict) -> float:
        mp = p['width'] * p['height'] / (1024 * 1024)
        extra = 1.0 + 0.15 * len(p['references'])
        return round(self.sec_per_step_mp * p['steps'] * mp * extra * (2 if p['cfg'] > 1 else 1) + 3, 1)

    async def submit(self, req: dict, source: str = 'ui') -> List[dict]:
        p = normalize(req)
        group = uuid.uuid4().hex[:8]
        out = []
        for i in range(p['count']):
            jid = f'job_{uuid.uuid4().hex[:10]}'
            job = {'id': jid, 'group': group, 'index': i, 'status': 'queued', 'source': source,
                   'created': time.time(), 'params': p, 'seed': p['seed'] + i,
                   'progress': {'pct': 0, 'step': 0, 'total': p['steps'], 'status': 'Queued'},
                   'eta': self.eta(p), 'result': None, 'error': None}
            self.jobs[jid] = job
            self.order.append(jid)
            self.waiters[jid] = asyncio.Event()
            await self.queue.put(jid)
            out.append(job)
            await hub.send({'type': 'job', 'job': self.public(job)})
        self.order = self.order[-200:]
        return out

    async def wait(self, job_ids: List[str], timeout: float = 1800) -> List[dict]:
        for jid in job_ids:
            ev = self.waiters.get(jid)
            if ev:
                try:
                    await asyncio.wait_for(ev.wait(), timeout)
                except asyncio.TimeoutError:
                    pass
        return [self.public(self.jobs[j]) for j in job_ids if j in self.jobs]

    def list(self) -> List[dict]:
        return [self.public(self.jobs[j]) for j in self.order if j in self.jobs][-50:]

    async def cancel(self, job_id: Optional[str] = None) -> int:
        n = 0
        for jid in list(self.order):
            job = self.jobs.get(jid)
            if not job or (job_id and jid != job_id):
                continue
            if job['status'] == 'queued':
                job['status'] = 'cancelled'
                n += 1
                await self._finish(job)
            elif job['status'] == 'running':
                job['cancel'] = True
                try:
                    await comfy_post('/interrupt')
                except Exception:
                    pass
                n += 1
        return n

    async def _finish(self, job):
        job['finished'] = time.time()
        await hub.send({'type': 'job', 'job': self.public(job)})
        ev = self.waiters.get(job['id'])
        if ev:
            ev.set()

    async def progress(self, job, pct, status, step=None, total=None):
        job['progress'] = {'pct': int(pct), 'status': status,
                           'step': step if step is not None else job['progress'].get('step', 0),
                           'total': total or job['progress'].get('total', 0)}
        await hub.send({'type': 'progress', 'job_id': job['id'], 'progress': job['progress']})

    async def worker(self):
        while True:
            jid = await self.queue.get()
            job = self.jobs.get(jid)
            if not job or job['status'] != 'queued':
                continue
            self.current = jid
            job['status'] = 'running'
            job['started'] = time.time()
            await hub.send({'type': 'job', 'job': self.public(job)})
            try:
                await self.run(job)
                job['status'] = 'done'
            except Exception as e:
                job['status'] = 'cancelled' if job.get('cancel') else 'error'
                job['error'] = str(e)
                print(f'[QwenStudio] job {jid} failed: {e}')
            finally:
                self.current = None
                await self._finish(job)

    async def run(self, job):
        p = job['params']
        if not comfy_online():
            await self.progress(job, 1, 'Starting ComfyUI engine…')
            ok = await asyncio.get_event_loop().run_in_executor(None, ensure_comfy)
            if not ok:
                raise RuntimeError('ComfyUI engine is offline and could not be started.')
        graph = build_graph(p, job['seed'])
        client_id = uuid.uuid4().hex
        t0 = time.time()
        sample_t0 = None
        await self.progress(job, 2, 'Queueing on GPU…')
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(f'{C.COMFY_WS_URL}?clientId={client_id}', max_msg_size=0, heartbeat=30) as ws:
                async with session.post(f'{C.COMFY_URL}/prompt', json={'prompt': graph, 'client_id': client_id}) as r:
                    body = await r.text()
                    if r.status != 200:
                        raise RuntimeError(explain_comfy_error(body))
                    prompt_id = json.loads(body)['prompt_id']
                job['prompt_id'] = prompt_id
                last_preview = 0.0
                async for msg in ws:
                    if job.get('cancel'):
                        pass
                    if msg.type == aiohttp.WSMsgType.BINARY:
                        # ComfyUI live previews: 4-byte event type, 4-byte format, then the image
                        now = time.time()
                        if len(msg.data) > 8 and now - last_preview > 0.35:
                            last_preview = now
                            fmt = int.from_bytes(msg.data[4:8], 'big')
                            mime = 'image/png' if fmt == 2 else 'image/jpeg'
                            await hub.send({'type': 'preview', 'job_id': job['id'],
                                            'data': f'data:{mime};base64,' + base64.b64encode(msg.data[8:]).decode()})
                        continue
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
                        continue
                    data = json.loads(msg.data)
                    t, d = data.get('type'), data.get('data', {})
                    if d.get('prompt_id') not in (None, prompt_id):
                        continue
                    if t == 'executing':
                        node = d.get('node')
                        if node is None:
                            break
                        cls = graph.get(str(node), {}).get('class_type', '')
                        label = {'UNETLoader': (6, 'Loading diffusion model…'), 'CLIPLoader': (8, 'Loading Qwen3-VL text encoder…'),
                                 'VAELoader': (9, 'Loading VAE…'), 'TextEncodeQwenImage21': (12, 'Encoding prompt & references…'),
                                 'KSampler': (18, 'Sampling…'), 'VAEDecode': (95, 'Decoding…'), 'SaveImage': (98, 'Saving…')}.get(cls)
                        if label:
                            if cls == 'KSampler':
                                sample_t0 = time.time()
                            await self.progress(job, label[0], label[1])
                    elif t == 'progress':
                        v, mx = d.get('value', 0), d.get('max', p['steps'])
                        await self.progress(job, 18 + v / max(1, mx) * 76, f'Step {v}/{mx}', v, mx)
                    elif t == 'execution_error':
                        raise RuntimeError(d.get('exception_message') or 'ComfyUI execution error')
                    elif t == 'execution_interrupted':
                        raise RuntimeError('Interrupted')
                    elif t == 'execution_success':
                        break
            # read outputs from history
            filename = None
            for _ in range(30):
                async with session.get(f'{C.COMFY_URL}/history/{prompt_id}') as h:
                    hist = (await h.json()).get(prompt_id, {}) if h.status == 200 else {}
                status = hist.get('status', {})
                if status.get('status_str') == 'error':
                    msgs = [m[1].get('exception_message') for m in status.get('messages', []) if m[0] == 'execution_error']
                    raise RuntimeError(next((m for m in msgs if m), 'ComfyUI execution error'))
                imgs = hist.get('outputs', {}).get(SAVE_NODE, {}).get('images', [])
                if imgs:
                    filename = imgs[0]['filename']
                    if imgs[0].get('subfolder'):
                        filename = None  # we always save at the root
                    break
                await asyncio.sleep(0.5)
        if job.get('cancel'):
            raise RuntimeError('Cancelled')
        if not filename:
            raise RuntimeError('ComfyUI finished without producing an image.')
        if sample_t0:
            mp = p['width'] * p['height'] / (1024 * 1024)
            measured = (time.time() - sample_t0) / max(1, p['steps']) / max(0.1, mp) / (1 + 0.15 * len(p['references']))
            self.sec_per_step_mp = round(0.6 * self.sec_per_step_mp + 0.4 * measured, 3)
        info = await asyncio.get_event_loop().run_in_executor(None, postprocess, filename, p)
        elapsed = round(time.time() - t0, 1)
        entry = {
            'id': 'g_' + Path(filename).stem.lower(), 'filename': filename, 'created': time.time(),
            'prompt': p['prompt'], 'final_prompt': p['final_prompt'], 'negative_prompt': p['negative_prompt'],
            'mode': p['mode'], 'task': p['task'], 'transparent': p['transparent'], 'references': p['references'],
            'mask': p['mask'], 'keep_unmasked': p['keep_unmasked'], 'seed': job['seed'], 'steps': p['steps'], 'cfg': p['cfg'],
            'sampler': p['sampler'], 'scheduler': p['scheduler'], 'aspect_ratio': p['aspect_ratio'],
            'megapixels': p['megapixels'], 'ref_resolution': p['ref_resolution'], 'custom_size': p['custom_size'],
            'elapsed': elapsed, 'favorite': False, 'source': job['source'], **info,
        }
        gallery.add(entry)
        job['result'] = with_url(entry)
        await self.progress(job, 100, f'Done in {elapsed}s')
        await hub.send({'type': 'result', 'job_id': job['id'], 'item': job['result']})


def explain_comfy_error(body: str) -> str:
    try:
        d = json.loads(body)
        err = d.get('error', {})
        parts = [err.get('message', '')]
        for nid, ne in (d.get('node_errors') or {}).items():
            for e in ne.get('errors', []):
                parts.append(f"{ne.get('class_type', nid)}: {e.get('message')} {e.get('details', '')}")
        return 'ComfyUI rejected the workflow: ' + ' | '.join(x for x in parts if x)
    except Exception:
        return 'ComfyUI rejected the workflow: ' + body[:800]


jobs = JobQueue()


# --------------------------------------------------------------------------------------
# Animation from a sequence of edits
# --------------------------------------------------------------------------------------
def make_animation(keys: List[str], fps: float = 4, fmt: str = 'gif', loop: bool = True, pingpong: bool = False) -> dict:
    frames = []
    size = None
    for k in keys:
        e = gallery.get(k)
        name = e['filename'] if e else Path(k).name
        path = C.COMFY_OUTPUT / name
        if not path.exists():
            path = C.COMFY_INPUT / name
        if not path.exists():
            raise FileNotFoundError(k)
        im = Image.open(path).convert('RGBA')
        if size is None:
            size = im.size
        elif im.size != size:
            im = ImageOps.fit(im, size, Image.LANCZOS)
        frames.append(im)
    if len(frames) < 2:
        raise ValueError('Need at least two frames.')
    if pingpong:
        frames = frames + frames[-2:0:-1]
    duration = int(1000 / max(0.5, min(30, fps)))
    name = f'{SAVE_PREFIX}_anim_{uuid.uuid4().hex[:8]}.{ "webp" if fmt == "webp" else "gif"}'
    path = C.COMFY_OUTPUT / name
    if fmt == 'webp':
        frames[0].save(path, save_all=True, append_images=frames[1:], duration=duration, loop=0 if loop else 1, lossless=False, quality=90)
    else:
        rgb = []
        for f in frames:
            bg = Image.new('RGB', f.size, (255, 255, 255))
            bg.paste(f, mask=f.getchannel('A'))
            rgb.append(bg.convert('P', palette=Image.ADAPTIVE, colors=255))
        rgb[0].save(path, save_all=True, append_images=rgb[1:], duration=duration, loop=0 if loop else 1, optimize=True)
    return {'filename': name, 'url': f'/api/image/{name}?type=output', 'frames': len(frames)}
