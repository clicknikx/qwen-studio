"""Lutheos-powered studio agent.

Lutheos (https://lutheos.com) is OpenAI-compatible: POST {base}/chat/completions with
`Authorization: Bearer lrsk-…`. The agent gets tools that drive the whole studio; the same
tools are exposed over REST (/api/tools) so any external agent can control the app too.

Every image in a conversation (attachments and results) gets a short handle: @1, @2, …
The user and the model both use these handles, so "make @3 brighter" just works.
"""
import asyncio
import base64
import io
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiohttp
from PIL import Image

from . import config as C
from . import engine as E
from .presets import ASPECTS, QUALITY_STEPS, TASKS, render_task_prompt, task_by_id

TEXT_ONLY_MODELS = {'glm-5.3-abliterated'}
SESSION_DIR = C.DATA_DIR / 'agent'
SESSION_DIR.mkdir(parents=True, exist_ok=True)


class LutheosError(RuntimeError):
    pass


class StopRequested(Exception):
    pass


# --------------------------------------------------------------------------------------
# Lutheos client
# --------------------------------------------------------------------------------------
def _key() -> str:
    key = C.load_settings().get('lutheos_api_key')
    if not key:
        raise LutheosError('No Lutheos API key set. Open Settings (⚙) and paste your lrsk-… key.')
    return key


def _raise_for(status: int, text: str):
    try:
        err = json.loads(text).get('error', {})
        raise LutheosError(f"Lutheos {status} {err.get('code') or err.get('type')}: {err.get('message')}")
    except (ValueError, AttributeError):
        raise LutheosError(f'Lutheos {status}: {text[:500]}')


async def lutheos_chat(messages: list, tools: Optional[list] = None, model: Optional[str] = None,
                       temperature: float = 0.4, max_tokens: int = 4096) -> dict:
    s = C.load_settings()
    body = {'model': model or s['lutheos_model'], 'messages': messages, 'temperature': temperature, 'max_tokens': max_tokens}
    if tools:
        body['tools'] = tools
        body['tool_choice'] = 'auto'
    headers = {'Authorization': f'Bearer {_key()}', 'Content-Type': 'application/json'}
    for attempt in range(3):
        async with aiohttp.ClientSession() as sess:
            async with sess.post(f'{C.LUTHEOS_BASE_URL}/chat/completions', json=body, headers=headers,
                                 timeout=aiohttp.ClientTimeout(total=300)) as r:
                text = await r.text()
                if r.status in (429, 502, 503) and attempt < 2:
                    await asyncio.sleep(float(r.headers.get('Retry-After', 2 + attempt * 2)))
                    continue
                if r.status != 200:
                    _raise_for(r.status, text)
                return json.loads(text)
    raise LutheosError('Lutheos request failed after retries.')


async def lutheos_stream(messages: list, tools: Optional[list], on_text, model: Optional[str] = None,
                         temperature: float = 0.4, max_tokens: int = 4096) -> dict:
    """Streaming chat completion. Calls on_text(delta) for visible text; returns the assembled message.
    Falls back to a normal request if the stream cannot be opened."""
    s = C.load_settings()
    body = {'model': model or s['lutheos_model'], 'messages': messages, 'temperature': temperature,
            'max_tokens': max_tokens, 'stream': True}
    if tools:
        body['tools'] = tools
        body['tool_choice'] = 'auto'
    headers = {'Authorization': f'Bearer {_key()}', 'Content-Type': 'application/json'}
    content, calls = '', {}
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.post(f'{C.LUTHEOS_BASE_URL}/chat/completions', json=body, headers=headers,
                                 timeout=aiohttp.ClientTimeout(total=300, sock_read=120)) as r:
                if r.status != 200:
                    text = await r.text()
                    if r.status in (429, 502, 503):
                        raise _Fallback()
                    _raise_for(r.status, text)
                buf = b''
                async for chunk in r.content.iter_any():
                    buf += chunk
                    while b'\n' in buf:
                        line, buf = buf.split(b'\n', 1)
                        line = line.strip()
                        if not line.startswith(b'data:'):
                            continue
                        data = line[5:].strip()
                        if data == b'[DONE]':
                            break
                        try:
                            ev = json.loads(data)
                        except Exception:
                            continue
                        for ch in ev.get('choices') or []:
                            d = ch.get('delta') or {}
                            if d.get('content'):
                                content += d['content']
                                await on_text(d['content'])
                            for tc in d.get('tool_calls') or []:
                                slot = calls.setdefault(tc.get('index', 0), {'id': '', 'type': 'function',
                                                                            'function': {'name': '', 'arguments': ''}})
                                if tc.get('id'):
                                    slot['id'] = tc['id']
                                fn = tc.get('function') or {}
                                if fn.get('name'):
                                    slot['function']['name'] += fn['name']
                                if fn.get('arguments'):
                                    slot['function']['arguments'] += fn['arguments']
    except _Fallback:
        resp = await lutheos_chat(messages, tools, model, temperature, max_tokens)
        msg = resp['choices'][0]['message']
        if msg.get('content'):
            await on_text(msg['content'])
        return msg
    except aiohttp.ClientError as e:
        if content or calls:
            raise LutheosError(f'Lutheos stream broke: {e}')
        resp = await lutheos_chat(messages, tools, model, temperature, max_tokens)
        msg = resp['choices'][0]['message']
        if msg.get('content'):
            await on_text(msg['content'])
        return msg
    tool_calls = []
    for i in sorted(calls):
        c = calls[i]
        if not c['id']:
            c['id'] = 'call_' + uuid.uuid4().hex[:10]
        if c['function']['name']:
            tool_calls.append(c)
    msg = {'role': 'assistant', 'content': content}
    if tool_calls:
        msg['tool_calls'] = tool_calls
    return msg


class _Fallback(Exception):
    pass


async def lutheos_models() -> list:
    async with aiohttp.ClientSession() as sess:
        async with sess.get(f'{C.LUTHEOS_BASE_URL}/models', headers={'Authorization': f'Bearer {_key()}'},
                            timeout=aiohttp.ClientTimeout(total=20)) as r:
            text = await r.text()
            if r.status != 200:
                _raise_for(r.status, text)
            return [m.get('id') for m in json.loads(text).get('data', []) if m.get('id')]


def image_data_url(path, max_side: int = 768) -> str:
    with Image.open(path) as im:
        im = im.convert('RGBA')
        bg = Image.new('RGB', im.size, (255, 255, 255))
        bg.paste(im, mask=im.getchannel('A'))
        bg.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        bg.save(buf, 'JPEG', quality=85)
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()


# --------------------------------------------------------------------------------------
# Prompt enhancer
# --------------------------------------------------------------------------------------
ENHANCE_SYSTEM = """You rewrite prompts for Qwen-Image 2.1, a unified text-to-image and image-editing model.
Rules:
- Return ONLY the improved prompt, no preamble, no quotes, no markdown.
- Keep the user's intent, subject and any quoted text EXACTLY (spelling and case of text to render must not change).
- For generation: describe subject, composition, setting, lighting, lens/medium, color palette and mood in fluent prose (60-160 words).
- Text to render goes in double quotes, and say where/how it appears (font style, placement).
- For editing: write a clear instruction. Refer to inputs as <image1>, <image2>… (<image1> is the edit target). State what must stay unchanged (identity, pose, background, lighting, product text).
- For transparent output, describe only the subject (no background); the app adds the RGBA wrapper itself.
- Write in the user's language unless they ask otherwise."""


async def enhance_prompt(prompt: str, mode: str = 'create', n_refs: int = 0, transparent: bool = False) -> str:
    info = f'Mode: {mode}. Reference images: {n_refs}. Transparent output: {transparent}.'
    resp = await lutheos_chat([
        {'role': 'system', 'content': ENHANCE_SYSTEM},
        {'role': 'user', 'content': f'{info}\nPrompt: {prompt}'},
    ], temperature=0.6, max_tokens=800)
    out = (resp['choices'][0]['message'].get('content') or '').strip()
    out = re.sub(r'^```\w*|```$', '', out).strip().strip('"').strip()
    return out or prompt


# --------------------------------------------------------------------------------------
# Sessions
# --------------------------------------------------------------------------------------
class Session:
    def __init__(self, sid: str):
        self.id = sid
        self.messages: List[dict] = []      # LLM conversation (no system prompt)
        self.images: List[dict] = []        # handle registry: index+1 == @n
        self.transcript: List[dict] = []    # UI events to replay after reload
        self.jobs: List[str] = []
        self.stop = False
        self.busy = False
        self.title = ''
        self.updated = time.time()

    # ---- image handles
    def register(self, key: str, url: str, label: str = '', source: str = '') -> int:
        for i, im in enumerate(self.images):
            if im['key'] == key:
                return i + 1
        self.images.append({'key': key, 'url': url, 'label': label, 'source': source})
        return len(self.images)

    def handle_of(self, key: str) -> Optional[int]:
        for i, im in enumerate(self.images):
            if im['key'] == key:
                return i + 1
        return None

    def lookup(self, n: int) -> dict:
        if not 1 <= n <= len(self.images):
            raise ValueError(f'@{n} does not exist (this chat has @1…@{len(self.images)}).')
        return self.images[n - 1]

    def registry_note(self) -> str:
        if not self.images:
            return 'No images in this chat yet.'
        rows = [f"@{i + 1}: {im['source'] or 'image'}{' – ' + im['label'][:70] if im['label'] else ''}"
                for i, im in enumerate(self.images)]
        return 'Images in this chat (use these handles in tool calls):\n' + '\n'.join(rows[-40:])

    # ---- persistence
    def path(self) -> Path:
        return SESSION_DIR / f'{self.id}.json'

    def save(self):
        self.updated = time.time()
        data = {'id': self.id, 'title': self.title, 'updated': self.updated, 'messages': self.messages[-80:],
                'images': self.images, 'transcript': self.transcript[-400:]}
        tmp = self.path().with_suffix('.tmp')
        tmp.write_text(json.dumps(data, default=str), encoding='utf-8')
        tmp.replace(self.path())

    @classmethod
    def load(cls, sid: str) -> Optional['Session']:
        p = SESSION_DIR / f'{sid}.json'
        if not p.exists():
            return None
        try:
            d = json.loads(p.read_text(encoding='utf-8'))
        except Exception:
            return None
        s = cls(sid)
        s.messages, s.images, s.transcript = d.get('messages', []), d.get('images', []), d.get('transcript', [])
        s.title, s.updated = d.get('title', ''), d.get('updated', 0)
        return s


SESSIONS: Dict[str, Session] = {}


def get_session(sid: Optional[str], create: bool = True) -> Optional[Session]:
    if sid and sid in SESSIONS:
        return SESSIONS[sid]
    if sid and re.fullmatch(r'[a-f0-9]{8,40}', sid):
        s = Session.load(sid)
        if s:
            SESSIONS[sid] = s
            return s
    if not create:
        return None
    s = Session(uuid.uuid4().hex[:16])
    SESSIONS[s.id] = s
    return s


def list_sessions(limit: int = 30) -> list:
    out = []
    for p in sorted(SESSION_DIR.glob('*.json'), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
        try:
            d = json.loads(p.read_text(encoding='utf-8'))
            out.append({'id': d['id'], 'title': d.get('title') or 'Untitled', 'updated': d.get('updated'),
                        'images': len(d.get('images', []))})
        except Exception:
            pass
    return out


def delete_session(sid: str):
    SESSIONS.pop(sid, None)
    p = SESSION_DIR / f'{sid}.json'
    if re.fullmatch(r'[a-f0-9]{8,40}', sid or '') and p.exists():
        p.unlink()


# --------------------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------------------
class ToolContext:
    def __init__(self, ui_state: Optional[dict] = None, emit=None, session: Optional[Session] = None):
        self.ui = ui_state or {}
        self.emit = emit
        self.session = session
        self.tool_id = None

    def resolve(self, ref: str) -> str:
        """'@N', 'current', 'ref:N', gallery id, filename or URL → filename usable as a reference."""
        ref = str(ref or '').strip()
        m = re.fullmatch(r'@\s*(\d+)', ref) or (re.fullmatch(r'(\d{1,3})', ref) if self.session and self.session.images else None)
        if m:
            if not self.session:
                raise ValueError(f'{ref}: image handles only work inside an agent chat.')
            ref = self.session.lookup(int(m.group(1)))['key']
        if ref in ('current', 'selected', 'last'):
            cur = self.ui.get('current_image') or (E.gallery.items[0]['filename'] if E.gallery.items else '')
            if not cur:
                raise ValueError('No image is currently shown.')
            ref = cur
        m = re.fullmatch(r'(?:ref|slot|image):?\s*(\d+)', ref, re.I)
        if m:
            refs = self.ui.get('references') or []
            i = int(m.group(1)) - 1
            if not 0 <= i < len(refs):
                raise ValueError(f'Reference slot {i + 1} is empty (UI has {len(refs)} references).')
            ref = refs[i]
        return E.resolve_ref(ref)

    def image_path(self, ref: str) -> Path:
        """Path for looking at an image without copying it."""
        r = str(ref).strip()
        m = re.fullmatch(r'@?(\d+)', r)
        if m and self.session and self.session.images:
            r = self.session.lookup(int(m.group(1)))['key']
        if r in ('current', 'selected', 'last') and self.ui.get('current_image'):
            r = self.ui['current_image']
        e = E.gallery.get(r)
        if e:
            return C.COMFY_OUTPUT / e['filename']
        name = Path(r.split('?')[0]).name
        for base in (C.COMFY_INPUT, C.COMFY_OUTPUT):
            if (base / name).exists():
                return base / name
        return C.COMFY_INPUT / self.resolve(ref)

    def tag(self, item: dict) -> dict:
        """Register a result image and add its @handle."""
        if self.session and item.get('id'):
            n = self.session.register(item['id'], item['url'], (item.get('prompt') or '')[:90], 'result')
            item = {**item, 'handle': f'@{n}'}
        return item


IMG_DESC = "Image handle like '@3' (preferred), or a gallery id, filename, 'current' or 'ref:N'."


def _gen_props(edit: bool) -> dict:
    props = {
        'prompt': {'type': 'string', 'description': 'Full prompt. For edits refer to inputs as <image1>, <image2>… in the order of `images`; <image1> is the edit target.'},
        'transparent': {'type': 'boolean', 'description': 'Output an RGBA PNG with a transparent background.'},
        'steps': {'type': 'integer', 'description': 'Sampling steps (16 fast, 25 balanced, 40 high, 50 max).'},
        'quality': {'type': 'string', 'enum': list(QUALITY_STEPS), 'description': 'Alternative to steps.'},
        'count': {'type': 'integer', 'description': 'Number of variations (1-8), each with a different seed.'},
        'seed': {'type': 'integer', 'description': 'Fixed seed; omit for random.'},
        'negative_prompt': {'type': 'string', 'description': 'Only used when cfg > 1.'},
        'cfg': {'type': 'number', 'description': 'Guidance. 1 is the official, fastest setting.'},
    }
    if edit:
        props.update({
            'images': {'type': 'array', 'items': {'type': 'string'}, 'description': f'1-10 input images. {IMG_DESC} First one is the edit target <image1>.'},
            'mask': {'type': 'string', 'description': 'Optional black/white mask image (white = region to edit).'},
            'keep_unmasked': {'type': 'boolean', 'description': 'Paste the result back so pixels outside the mask stay identical.'},
            'ref_resolution': {'type': 'integer', 'description': 'Pixel budget side for references (1024 default, up to 2048, 0 = native).'},
            'custom_size': {'type': 'boolean', 'description': 'Use aspect_ratio/megapixels for the output canvas instead of image 1 size.'},
            'aspect_ratio': {'type': 'string', 'enum': list(ASPECTS)},
            'megapixels': {'type': 'number'},
        })
    else:
        props.update({
            'aspect_ratio': {'type': 'string', 'enum': list(ASPECTS) + ['custom']},
            'megapixels': {'type': 'number', 'description': '0.5 – 4. 1 = 1024², 4 = native 2K (2048²).'},
            'width': {'type': 'integer', 'description': 'Only with aspect_ratio=custom.'},
            'height': {'type': 'integer', 'description': 'Only with aspect_ratio=custom.'},
        })
    return props


TOOL_SPECS = [
    ('get_studio_state', 'Current UI state (prompt, mode, references, shown image), queue, recent gallery items, engine status and settings.', {}, []),
    ('generate_image', 'Text-to-image with Qwen-Image 2.1 (up to native 2K, typography, optional transparent RGBA).', _gen_props(False), ['prompt']),
    ('edit_image', 'Edit/compose using 1-10 input images (multi-reference composition, try-on, local edits with mask, transparency edits, variations of an existing image).', _gen_props(True), ['prompt', 'images']),
    ('remove_background', 'Extract the subject of an image as a transparent RGBA layer.', {
        'image': {'type': 'string', 'description': IMG_DESC}, 'subject': {'type': 'string', 'description': 'Optional: which subject to keep.'}}, ['image']),
    ('list_tasks', 'List task presets (panorama, infographic, storyboard, try-on, group photo, interior, product scene, text replace, …).', {}, []),
    ('run_task', 'Run a task preset by id with images and the preset text field.', {
        'task_id': {'type': 'string'}, 'images': {'type': 'array', 'items': {'type': 'string'}, 'description': IMG_DESC},
        'text': {'type': 'string'}, 'count': {'type': 'integer'}}, ['task_id']),
    ('list_gallery', 'Search previously generated images (newest first). Found images get @handles.', {
        'query': {'type': 'string'}, 'limit': {'type': 'integer'}, 'favorites': {'type': 'boolean'}, 'transparent': {'type': 'boolean'}}, []),
    ('look_at_image', 'Look at one or more images with a vision model and answer a question (quality check, describe, compare, read text, pick the best).', {
        'images': {'type': 'array', 'items': {'type': 'string'}, 'description': IMG_DESC},
        'question': {'type': 'string'}}, ['images']),
    ('update_ui', "Fill the studio controls so the user sees/edits them before generating.", {
        'prompt': {'type': 'string'}, 'negative_prompt': {'type': 'string'},
        'mode': {'type': 'string', 'enum': ['create', 'edit', 'region', 'tasks']},
        'aspect_ratio': {'type': 'string', 'enum': list(ASPECTS)}, 'megapixels': {'type': 'number'},
        'quality': {'type': 'string', 'enum': list(QUALITY_STEPS)}, 'transparent': {'type': 'boolean'},
        'count': {'type': 'integer'}, 'task_id': {'type': 'string'},
        'references': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Replace the reference tray with these images.'}}, []),
    ('show_image', 'Show an image in the main viewport.', {'image': {'type': 'string', 'description': IMG_DESC}}, ['image']),
    ('add_reference', 'Append an image to the reference tray in the studio UI.', {'image': {'type': 'string', 'description': IMG_DESC}}, ['image']),
    ('make_animation', 'Assemble images (e.g. a sequence of local edits) into an animated GIF/WebP.', {
        'images': {'type': 'array', 'items': {'type': 'string'}, 'description': IMG_DESC}, 'fps': {'type': 'number'},
        'format': {'type': 'string', 'enum': ['gif', 'webp']}, 'pingpong': {'type': 'boolean'}}, ['images']),
    ('favorite_image', 'Mark or unmark a gallery image as favorite.', {'image': {'type': 'string', 'description': IMG_DESC}, 'favorite': {'type': 'boolean'}}, ['image']),
    ('cancel_jobs', 'Cancel queued and running generations.', {}, []),
    ('update_settings', 'Change engine settings (sampler, scheduler, default_steps, unet_weight_dtype, cache_device, cache_dtype).', {
        'sampler': {'type': 'string'}, 'scheduler': {'type': 'string'}, 'default_steps': {'type': 'integer'},
        'unet_weight_dtype': {'type': 'string'}, 'cache_device': {'type': 'string'}, 'cache_dtype': {'type': 'string'}}, []),
    ('free_vram', 'Unload models from the GPU.', {}, []),
]


def openai_tools() -> list:
    return [{'type': 'function', 'function': {'name': n, 'description': d,
                                              'parameters': {'type': 'object', 'properties': p, 'required': r}}}
            for n, d, p, r in TOOL_SPECS]


def _brief(item: dict) -> dict:
    return {k: item.get(k) for k in ('handle', 'id', 'url', 'prompt', 'width', 'height', 'seed', 'has_alpha',
                                     'elapsed', 'task', 'favorite') if item.get(k) not in (None, '')}


async def _submit_and_wait(req: dict, ctx: ToolContext) -> dict:
    jobs = await E.jobs.submit(req, source='agent')
    ids = [j['id'] for j in jobs]
    if ctx.session:
        ctx.session.jobs.extend(ids)
    if ctx.emit:
        await ctx.emit({'type': 'jobs', 'tool_id': ctx.tool_id, 'jobs': ids, 'eta': jobs[0]['eta']})
    done = await E.jobs.wait(ids)
    results = [_brief(ctx.tag(j['result'])) for j in done if j.get('result')]
    errors = [j['error'] for j in done if j.get('error')]
    return {'images': results, 'errors': errors, 'final_prompt': jobs[0]['params']['final_prompt']}


async def call_tool(name: str, args: dict, ctx: ToolContext) -> Any:
    a = args or {}

    async def ui(action, **payload):
        await E.hub.send({'type': 'ui', 'action': action, **payload})

    if name == 'get_studio_state':
        return {
            'ui': ctx.ui, 'engine_online': E.comfy_online(),
            'queue': [{'id': j['id'], 'status': j['status'], 'prompt': j['params']['prompt'][:80]} for j in E.jobs.list()[-8:]],
            'recent_gallery': [_brief(ctx.tag(E.with_url(i))) for i in E.gallery.items[:6]],
            'settings': {k: v for k, v in C.public_settings().items() if not k.startswith('lutheos_key')},
        }
    if name == 'generate_image':
        req = {k: a.get(k) for k in ('prompt', 'transparent', 'steps', 'quality', 'count', 'seed', 'negative_prompt', 'cfg',
                                     'aspect_ratio', 'megapixels', 'width', 'height') if a.get(k) is not None}
        res = await _submit_and_wait(req, ctx)
        if res.get('images'):
            await ui('show', item=res['images'][0])
        return res
    if name == 'edit_image':
        imgs = [ctx.resolve(x) for x in (a.get('images') or [])]
        if not imgs:
            raise ValueError('edit_image needs at least one image.')
        req = {k: a.get(k) for k in ('prompt', 'transparent', 'steps', 'quality', 'count', 'seed', 'negative_prompt', 'cfg',
                                     'keep_unmasked', 'ref_resolution', 'custom_size', 'aspect_ratio', 'megapixels') if a.get(k) is not None}
        req['references'] = imgs
        if a.get('mask'):
            req['mask'] = ctx.resolve(a['mask'])
        res = await _submit_and_wait(req, ctx)
        if res.get('images'):
            await ui('show', item=res['images'][0])
        return res
    if name == 'remove_background':
        t = task_by_id('cutout')
        prompt = render_task_prompt(t, a.get('subject', ''), 1)
        res = await _submit_and_wait({'prompt': prompt, 'references': [ctx.resolve(a['image'])], 'transparent': True, 'task': 'cutout'}, ctx)
        if res.get('images'):
            await ui('show', item=res['images'][0])
        return res
    if name == 'list_tasks':
        return [{'id': t['id'], 'name': t['name'], 'category': t['category'], 'needs_images': t['refs'],
                 'field': t['field'], 'example': t['example'], 'transparent': t['transparent'], 'hint': t['hint']} for t in TASKS]
    if name == 'run_task':
        t = task_by_id(a.get('task_id', ''))
        if not t:
            raise ValueError(f"Unknown task_id. Options: {', '.join(x['id'] for x in TASKS)}")
        imgs = [ctx.resolve(x) for x in (a.get('images') or [])]
        lo, hi = t['refs']
        if len(imgs) < lo:
            raise ValueError(f"Task '{t['id']}' needs at least {lo} image(s).")
        imgs = imgs[:hi] if hi else []
        req = {'prompt': render_task_prompt(t, a.get('text') or '', len(imgs)), 'references': imgs,
               'transparent': t['transparent'], 'task': t['id'], 'count': a.get('count', 1)}
        if t.get('aspect'):
            req['aspect_ratio'] = t['aspect']
            req['custom_size'] = bool(imgs) and bool(t.get('custom_size'))
        res = await _submit_and_wait(req, ctx)
        if res.get('images'):
            await ui('show', item=res['images'][0])
        return res
    if name == 'list_gallery':
        r = E.gallery.query(a.get('query', ''), bool(a.get('favorites')), bool(a.get('transparent')), min(24, int(a.get('limit') or 8)))
        return {'total': r['total'], 'items': [_brief(ctx.tag(i)) for i in r['items']]}
    if name == 'look_at_image':
        refs = a.get('images') or ([a['image']] if a.get('image') else [])
        if not refs:
            raise ValueError('look_at_image needs images.')
        q = a.get('question') or 'Describe the image in detail, including any visible text and quality problems.'
        s = C.load_settings()
        parts = [{'type': 'text', 'text': q + ('\nImages in order: ' + ', '.join(str(r) for r in refs) if len(refs) > 1 else '')}]
        for r in refs[:6]:
            parts.append({'type': 'image_url', 'image_url': {'url': image_data_url(ctx.image_path(r), 768 if len(refs) == 1 else 512)}})
        resp = await lutheos_chat([{'role': 'user', 'content': parts}],
                                  model=s.get('lutheos_vision_model') or s['lutheos_model'], temperature=0.2, max_tokens=1200)
        return {'answer': resp['choices'][0]['message'].get('content', '')}
    if name == 'update_ui':
        payload = {k: v for k, v in a.items() if v is not None and k != 'references'}
        if a.get('references') is not None:
            payload['references'] = [E.image_info(ctx.resolve(x), 'input') for x in a['references']][:E.MAX_REFS]
        await ui('set_controls', controls=payload)
        return {'ok': True, 'applied': list(payload)}
    if name == 'show_image':
        p = ctx.image_path(a['image'])
        e = E.gallery.get(p.name)
        item = E.with_url(e) if e else E.image_info(p.name, 'output' if p.parent == C.COMFY_OUTPUT else 'input')
        await ui('show', item=item)
        return {'ok': True}
    if name == 'add_reference':
        info = E.image_info(ctx.resolve(a['image']), 'input')
        await ui('add_ref', ref=info)
        return {'ok': True, 'reference': info['filename']}
    if name == 'make_animation':
        keys = [ctx.image_path(x).name for x in a['images']]
        r = E.make_animation(keys, float(a.get('fps') or 4), a.get('format') or 'gif', True, bool(a.get('pingpong')))
        await ui('show_animation', item=r)
        return r
    if name == 'favorite_image':
        e = E.gallery.update(ctx.image_path(a['image']).name, favorite=bool(a.get('favorite', True)))
        await ui('gallery_changed')
        return {'ok': bool(e)}
    if name == 'cancel_jobs':
        return {'cancelled': await E.jobs.cancel()}
    if name == 'get_job':
        j = E.jobs.jobs.get(a['job_id'])
        if not j:
            raise ValueError('unknown job')
        return {'status': j['status'], 'progress': j['progress'], 'error': j['error'],
                'result': _brief(j['result']) if j.get('result') else None}
    if name == 'update_settings':
        allowed = {k: v for k, v in a.items() if k in ('sampler', 'scheduler', 'default_steps', 'unet_weight_dtype', 'cache_device', 'cache_dtype')}
        C.save_settings(allowed)
        await ui('settings_changed')
        return {'ok': True, 'applied': allowed}
    if name == 'free_vram':
        await E.comfy_post('/free', {'unload_models': True, 'free_memory': True})
        return {'ok': True}
    raise ValueError(f'Unknown tool: {name}')


# --------------------------------------------------------------------------------------
# Agent loop
# --------------------------------------------------------------------------------------
SYSTEM_PROMPT = """You are the creative agent inside Qwen Studio, a local image studio running Qwen-Image 2.1. You make and edit images by calling tools.

What the model can do:
- Text-to-image up to native 2K (megapixels 4), excellent typography (put exact text in double quotes), refined portraits.
- Native transparency: transparent=true gives an RGBA PNG (assets, logos, stickers, layered compositions).
- Editing with 1-10 input images. In the prompt, <image1> is images[0] (the edit target), <image2> is images[1], and so on. Group photos, virtual try-on (model + clothes + shoes + bag + hat), interior design from furniture photos, product scenes that keep label text, identity-preserving portrait edits, style transfer, relighting, variations.
- Local edits: describe colored circles or white painted marks on <image1>, or pass a separate black/white mask (white = edit) with keep_unmasked=true.
- Background removal / subject extraction, editing transparent layers, replacing text inside images.
- Panoramas (2:1), infographics, storyboards from a three-view sheet, sequences of edits turned into an animation.

Image handles:
- Every image in this chat has a handle @1, @2, … (attachments from the user and every result). Always pass handles like "@3" to tools, and mention them in your replies ("Here's @5").
- When the user says "this", "it" or "the last one", use the most recent relevant handle.

How to work (like a good creative partner):
1. Understand the intent. If the request is clear, act immediately; ask a short question only when a key choice is genuinely ambiguous.
2. Write rich, specific prompts: subject, composition, setting, lighting, lens/medium, palette, mood; exact quoted text for typography. Keep the user's language for text to render.
3. For open-ended creative asks, explore with count=2; for precise edits use count=1. Default quality 'balanced'. 2K or 'max' takes much longer — only when asked or for finals.
4. Chain steps: use returned handles as the next inputs. For multi-step jobs, do all steps without stopping to ask.
5. When accuracy matters (text spelling, identity, a specific detail), check results with look_at_image and fix with another edit if needed. Don't over-check simple requests.
6. If the user wants to tweak settings themselves, use update_ui instead of generating.

Reply style: short and concrete. Say what you made with handles, one line on any issue. Then end with ONE final line of 2-3 short follow-up ideas in exactly this format:
NEXT: idea one | idea two | idea three
Reply in the user's language."""


def _fallback_tool_calls(content: str) -> list:
    """Some models print tool calls as JSON instead of using native tool_calls."""
    calls = []
    for m in re.finditer(r'```(?:json)?\s*(\{.*?\})\s*```', content or '', re.S):
        try:
            obj = json.loads(m.group(1))
        except Exception:
            continue
        name = obj.get('tool') or obj.get('name') or obj.get('function')
        if name in {t[0] for t in TOOL_SPECS}:
            calls.append({'id': 'fb_' + uuid.uuid4().hex[:8], 'type': 'function',
                          'function': {'name': name, 'arguments': json.dumps(obj.get('arguments') or obj.get('args') or {})}})
    return calls


async def run_agent(sess: Session, text: str, ui_state: dict, attachments: List[str], emit_raw):
    s = C.load_settings()
    model = s['lutheos_model']
    sess.stop = False
    sess.busy = True

    async def emit(ev):
        if ev.get('type') not in ('thinking', 'delta', 'progress'):
            sess.transcript.append(ev)
        await emit_raw(ev)

    ctx = ToolContext(ui_state, emit, sess)

    # register attachments → handles
    att_info = []
    for a in attachments[:10]:
        try:
            path = ctx.image_path(a)
            e = E.gallery.get(path.name)
            key = e['id'] if e else path.name
            url = E.with_url(e)['url'] if e else f"/api/image/{path.name}?type={'output' if path.parent == C.COMFY_OUTPUT else 'input'}"
            n = sess.register(key, url, (e or {}).get('prompt', '')[:90] or 'attached by user', 'user attachment')
            att_info.append({'handle': f'@{n}', 'url': url, 'path': path})
        except Exception as ex:
            await emit({'type': 'error', 'message': f'Could not attach {a}: {ex}'})
    if not sess.title:
        sess.title = (text or 'Image chat')[:60]
    await emit({'type': 'user', 'content': text, 'images': [{'handle': x['handle'], 'url': x['url']} for x in att_info]})

    user_text = text
    if att_info:
        user_text = f"{text}\n\n[Attached: {', '.join(x['handle'] for x in att_info)}]"
    content: Any = user_text
    if att_info and model not in TEXT_ONLY_MODELS:
        content = [{'type': 'text', 'text': user_text}]
        for x in att_info[:6]:
            content.append({'type': 'text', 'text': x['handle'] + ':'})
            content.append({'type': 'image_url', 'image_url': {'url': image_data_url(x['path'], 640)}})
    sess.messages.append({'role': 'user', 'content': content})

    tools = openai_tools()
    try:
        for step in range(int(s.get('agent_max_steps') or 12)):
            if sess.stop:
                raise StopRequested()
            await emit({'type': 'thinking', 'step': step})
            state_note = (f"UI now: mode={ui_state.get('mode')}, prompt={json.dumps((ui_state.get('prompt') or '')[:200])}, "
                          f"reference tray={ui_state.get('references') or []}, viewport shows={ui_state.get('current_image')}\n"
                          + sess.registry_note())
            msgs = [{'role': 'system', 'content': SYSTEM_PROMPT + '\n\n' + state_note}] + sess.messages
            buf = {'text': ''}

            async def on_text(d):
                buf['text'] += d
                await emit_raw({'type': 'delta', 'content': d})

            msg = await lutheos_stream(msgs, tools, on_text, model=model)
            calls = msg.get('tool_calls') or _fallback_tool_calls(msg.get('content') or '')
            entry = {'role': 'assistant', 'content': msg.get('content') or ''}
            if calls:
                entry['tool_calls'] = calls
            sess.messages.append(entry)
            if msg.get('content'):
                await emit({'type': 'assistant', 'content': msg['content']})
            if not calls:
                break
            for tc in calls:
                if sess.stop:
                    raise StopRequested()
                fn = tc.get('function', {})
                name = fn.get('name')
                try:
                    args = json.loads(fn.get('arguments') or '{}')
                except Exception:
                    args = {}
                ctx.tool_id = tc.get('id')
                await emit({'type': 'tool_call', 'id': tc.get('id'), 'name': name, 'arguments': args})
                t0 = time.time()
                try:
                    result = await call_tool(name, args, ctx)
                    ok = True
                except Exception as e:
                    result = {'error': str(e)}
                    ok = False
                await emit({'type': 'tool_result', 'id': tc.get('id'), 'name': name, 'ok': ok,
                            'result': result, 'seconds': round(time.time() - t0, 1)})
                sess.messages.append({'role': 'tool', 'tool_call_id': tc.get('id'), 'content': json.dumps(result, default=str)[:12000]})
            if sess.stop:
                raise StopRequested()
        else:
            await emit({'type': 'assistant', 'content': '(Stopped: reached the step limit for one request. Say "continue" to go on.)'})
    except StopRequested:
        # close any dangling tool calls so the conversation stays valid
        last = sess.messages[-1] if sess.messages else {}
        if last.get('tool_calls'):
            answered = {m.get('tool_call_id') for m in sess.messages if m.get('role') == 'tool'}
            for tc in last['tool_calls']:
                if tc.get('id') not in answered:
                    sess.messages.append({'role': 'tool', 'tool_call_id': tc.get('id'), 'content': '{"error": "stopped by user"}'})
        await emit({'type': 'stopped'})
    except LutheosError as e:
        await emit({'type': 'error', 'message': str(e)})
    except Exception as e:
        await emit({'type': 'error', 'message': f'Agent error: {e}'})
    finally:
        sess.busy = False
        # keep history light: drop image payloads from earlier turns
        for m in sess.messages:
            if isinstance(m.get('content'), list):
                m['content'] = ' '.join(p.get('text', '') for p in m['content'] if p.get('type') == 'text')
        if len(sess.messages) > 60:
            del sess.messages[:-60]
            while sess.messages and sess.messages[0].get('role') != 'user':
                sess.messages.pop(0)
        sess.save()
        await emit_raw({'type': 'done'})


async def stop_agent(sess: Session) -> int:
    sess.stop = True
    n = 0
    for jid in sess.jobs:
        j = E.jobs.jobs.get(jid)
        if j and j['status'] in ('queued', 'running'):
            n += await E.jobs.cancel(jid)
    return n
