"""Qwen Studio — local studio for Qwen-Image 2.1 (ComfyUI backend) with a Lutheos agent.

Run:  A:\\ComfyUI\\venv\\Scripts\\python.exe server.py   →  http://127.0.0.1:7860
API docs: http://127.0.0.1:7860/docs   ·   Agent tools: GET /api/tools, POST /api/tools/{name}
"""
import asyncio
import json
import uuid
from pathlib import Path
from typing import List, Optional

from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from studio import config as C
from studio import engine as E
from studio import agent as A
from studio.presets import ASPECTS, QUALITY_STEPS, STYLE_CHIPS, TASKS, render_task_prompt, task_by_id

app = FastAPI(title='Qwen Studio API', version='3.0.0',
              description='Local Qwen-Image 2.1 studio. Every UI feature is available here; '
                          '`/api/tools` exposes agent-friendly tools (same ones the Lutheos agent uses).')


@app.middleware('http')
async def no_cache_static(request: Request, call_next):
    response = await call_next(request)
    p = request.url.path.lower()
    if p == '/' or p.endswith(('.html', '.js', '.css')):
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
    return response


@app.on_event('startup')
async def startup():
    E.jobs.start()
    asyncio.get_event_loop().run_in_executor(None, E.ensure_comfy)


def bad(e: Exception, code: int = 400):
    raise HTTPException(status_code=code, detail=str(e))


# ---------------------------------------------------------------- realtime events
@app.websocket('/ws')
async def ws_events(ws: WebSocket):
    await ws.accept()
    E.hub.clients.add(ws)
    try:
        await ws.send_json({'type': 'hello', 'jobs': E.jobs.list()})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        E.hub.clients.discard(ws)


# ---------------------------------------------------------------- status / meta
@app.get('/api/status')
async def status():
    online = E.comfy_online()
    stats = {}
    if online:
        try:
            stats = await E.comfy_get('/system_stats')
        except Exception:
            pass
    dev = (stats.get('devices') or [{}])[0]
    return {
        'comfy_online': online,
        'device': (dev.get('name', '').split(' : ')[0].split(' ', 1)[-1].replace('NVIDIA GeForce ', '').strip() or 'GPU'),
        'vram_total': dev.get('vram_total'), 'vram_free': dev.get('vram_free'),
        'comfy_version': stats.get('system', {}).get('comfyui_version'),
        'queue': {'running': E.jobs.current, 'pending': sum(1 for j in E.jobs.jobs.values() if j['status'] == 'queued')},
        'sec_per_step_mp': E.jobs.sec_per_step_mp,
        'agent_ready': bool(C.load_settings().get('lutheos_api_key')),
    }


@app.get('/api/meta')
async def meta():
    return {'aspects': list(ASPECTS), 'quality_steps': QUALITY_STEPS, 'styles': STYLE_CHIPS,
            'tasks': TASKS, 'models': E.list_models(), 'max_refs': E.MAX_REFS}


@app.get('/api/settings')
async def get_settings():
    return C.public_settings()


@app.post('/api/settings')
async def set_settings(data: dict = Body(...)):
    if 'lutheos_api_key' in data:
        key = (data.get('lutheos_api_key') or '').strip()
        if key and not key.startswith('lrsk-'):
            bad(ValueError('Lutheos keys start with "lrsk-".'))
        if not key and not data.get('clear_key'):
            data.pop('lutheos_api_key')
    C.save_settings(data)
    return C.public_settings()


@app.get('/api/lutheos/models')
async def lutheos_models():
    try:
        return {'models': await A.lutheos_models()}
    except Exception as e:
        bad(e)


@app.post('/api/lutheos/test')
async def lutheos_test():
    try:
        r = await A.lutheos_chat([{'role': 'user', 'content': 'Reply with the single word: ready'}], max_tokens=10)
        return {'ok': True, 'reply': r['choices'][0]['message'].get('content'), 'model': r.get('model')}
    except Exception as e:
        bad(e)


# ---------------------------------------------------------------- uploads / references
@app.post('/api/upload')
async def upload(images: List[UploadFile] = File(...)):
    out = []
    for f in images:
        try:
            out.append(E.save_upload(await f.read(), f.filename or 'image.png'))
        except Exception as e:
            bad(e)
    return {'files': out}


@app.post('/api/refs/from-gallery')
async def ref_from_gallery(data: dict = Body(...)):
    try:
        return E.image_info(E.resolve_ref(data['image']), 'input')
    except Exception as e:
        bad(e, 404)


@app.post('/api/refs/rotate')
async def rotate_ref(data: dict = Body(...)):
    from PIL import Image
    name = Path(data['filename']).name
    path = C.COMFY_INPUT / name
    if not path.exists():
        bad(FileNotFoundError(name), 404)
    with Image.open(path) as im:
        im.load()
        op = data.get('op', 'rotate')
        if op == 'flip':
            im = im.transpose(Image.FLIP_LEFT_RIGHT)
        else:
            im = im.rotate(-int(data.get('degrees', 90)), expand=True)
        im.save(path, 'PNG')
    return E.image_info(name, 'input')


@app.get('/api/image/{filename}')
async def get_image(filename: str, type: str = 'output'):
    name = Path(filename).name
    base = C.COMFY_INPUT if type == 'input' else C.COMFY_OUTPUT
    path = base / name
    if not path.exists():
        alt = (C.COMFY_OUTPUT if type == 'input' else C.COMFY_INPUT) / name
        if not alt.exists():
            raise HTTPException(404, 'Image not found')
        path = alt
    media = {'.gif': 'image/gif', '.webp': 'image/webp', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}.get(path.suffix.lower(), 'image/png')
    return FileResponse(str(path), media_type=media)


# ---------------------------------------------------------------- generation
@app.post('/api/generate', summary='Queue a generation or edit (set wait=true to block until done)')
async def generate(req: dict = Body(..., examples=[{
        'prompt': 'A neon sign that reads "OPEN LATE" on a rainy brick wall', 'aspect_ratio': '16:9',
        'megapixels': 1, 'quality': 'balanced', 'transparent': False, 'references': [], 'count': 1}])):
    try:
        if req.get('task'):
            t = task_by_id(req['task'])
            if t and req.get('task_text') is not None:
                req['prompt'] = render_task_prompt(t, req['task_text'], len(req.get('references') or []))
        jobs = await E.jobs.submit(req, source=req.get('source', 'api'))
    except (ValueError, FileNotFoundError) as e:
        bad(e)
    if req.get('wait'):
        done = await E.jobs.wait([j['id'] for j in jobs])
        return {'jobs': done, 'images': [j['result'] for j in done if j.get('result')]}
    return {'jobs': [E.jobs.public(j) for j in jobs]}


@app.post('/api/preview-prompt', summary='Show the exact prompt and canvas size a request would use')
async def preview_prompt(req: dict = Body(...)):
    try:
        p = E.normalize(req)
        return {'final_prompt': p['final_prompt'], 'width': p['width'], 'height': p['height'],
                'steps': p['steps'], 'mode': p['mode'], 'eta': E.jobs.eta(p)}
    except Exception as e:
        bad(e)


@app.get('/api/jobs')
async def list_jobs():
    return E.jobs.list()


@app.get('/api/jobs/{job_id}')
async def get_job(job_id: str):
    j = E.jobs.jobs.get(job_id)
    if not j:
        raise HTTPException(404, 'unknown job')
    return E.jobs.public(j)


@app.post('/api/jobs/cancel')
async def cancel_jobs(data: dict = Body(default={})):
    return {'cancelled': await E.jobs.cancel(data.get('job_id'))}


@app.post('/api/interrupt')
async def interrupt():
    return {'cancelled': await E.jobs.cancel()}


@app.post('/api/free')
async def free_vram():
    try:
        await E.comfy_post('/free', {'unload_models': True, 'free_memory': True})
        return {'ok': True}
    except Exception as e:
        bad(e, 502)


# ---------------------------------------------------------------- gallery
@app.get('/api/gallery')
async def gallery(q: str = '', favorites: bool = False, transparent: bool = False, limit: int = 60, offset: int = 0):
    return E.gallery.query(q, favorites, transparent, min(200, limit), offset)


@app.get('/api/gallery/{key}')
async def gallery_item(key: str):
    e = E.gallery.get(key)
    if not e:
        raise HTTPException(404, 'not found')
    return E.with_url(e)


@app.post('/api/gallery/{key}/favorite')
async def gallery_fav(key: str, data: dict = Body(default={})):
    e = E.gallery.get(key)
    if not e:
        raise HTTPException(404, 'not found')
    e = E.gallery.update(key, favorite=bool(data.get('favorite', not e.get('favorite'))))
    return E.with_url(e)


@app.delete('/api/gallery/{key}')
async def gallery_delete(key: str):
    if not E.gallery.delete(key):
        raise HTTPException(404, 'not found')
    return {'ok': True, 'note': f'Moved to {C.TRASH_DIR.name}'}


@app.post('/api/open-folder', summary='Open the folder where images are saved (local machine only)')
async def open_folder():
    import os
    path = C.COMFY_OUTPUT
    try:
        os.startfile(str(path))  # Windows Explorer
    except Exception as e:
        bad(e, 500)
    return {'ok': True, 'path': str(path)}


@app.post('/api/animate')
async def animate(data: dict = Body(...)):
    try:
        r = E.make_animation(data['images'], float(data.get('fps', 4)), data.get('format', 'gif'),
                             bool(data.get('loop', True)), bool(data.get('pingpong', False)))
        return r
    except Exception as e:
        bad(e)


# ---------------------------------------------------------------- prompt helper
@app.post('/api/enhance')
async def enhance(data: dict = Body(...)):
    try:
        out = await A.enhance_prompt(data.get('prompt', ''), data.get('mode', 'create'),
                                     int(data.get('n_refs', 0)), bool(data.get('transparent')))
        return {'prompt': out}
    except Exception as e:
        bad(e)


# ---------------------------------------------------------------- agent
@app.post('/api/agent/chat', summary='Chat with the Lutheos studio agent (Server-Sent Events stream)')
async def agent_chat(data: dict = Body(...)):
    sess = A.get_session(data.get('session_id'))
    if sess.busy:
        raise HTTPException(409, 'The agent is still working on the previous message. Stop it first.')
    queue: asyncio.Queue = asyncio.Queue()

    async def emit(ev):
        await queue.put(ev)

    # the run is independent of the HTTP stream: closing the tab does not kill a running job chain
    task = asyncio.create_task(A.run_agent(sess, data.get('message', ''), data.get('ui_state') or {},
                                           data.get('attachments') or [], emit))

    async def stream():
        yield f"data: {json.dumps({'type': 'session', 'session_id': sess.id})}\n\n"
        while True:
            ev = await queue.get()
            yield f'data: {json.dumps(ev, default=str)}\n\n'
            if ev.get('type') == 'done':
                break
        await task

    return StreamingResponse(stream(), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


@app.post('/api/agent/stop')
async def agent_stop(data: dict = Body(default={})):
    sess = A.get_session(data.get('session_id'), create=False)
    if not sess:
        return {'ok': False}
    return {'ok': True, 'cancelled_jobs': await A.stop_agent(sess)}


@app.get('/api/agent/sessions')
async def agent_sessions():
    return A.list_sessions()


@app.get('/api/agent/sessions/{sid}')
async def agent_session(sid: str):
    sess = A.get_session(sid, create=False)
    if not sess:
        raise HTTPException(404, 'unknown chat')
    return {'id': sess.id, 'title': sess.title, 'busy': sess.busy, 'transcript': sess.transcript,
            'images': [{'handle': f'@{i + 1}', **im} for i, im in enumerate(sess.images)]}


@app.delete('/api/agent/sessions/{sid}')
async def agent_session_delete(sid: str):
    A.delete_session(sid)
    return {'ok': True}


@app.post('/api/agent/reset')
async def agent_reset(data: dict = Body(default={})):
    A.SESSIONS.pop(data.get('session_id', ''), None)
    return {'ok': True}


@app.get('/api/tools', summary='Agent tool schemas (OpenAI function-calling format)')
async def tools():
    return A.openai_tools()


@app.post('/api/tools/{name}', summary='Call a studio tool directly (for external agents / scripts)')
async def call_tool(name: str, args: dict = Body(default={})):
    ui_state = args.pop('_ui_state', {}) if isinstance(args, dict) else {}
    try:
        return {'ok': True, 'result': await A.call_tool(name, args, A.ToolContext(ui_state))}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


# ---------------------------------------------------------------- static UI
app.mount('/', StaticFiles(directory=str(Path(__file__).parent / 'static'), html=True), name='static')

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='127.0.0.1', port=7860)
