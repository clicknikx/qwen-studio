# Qwen Studio 3

Local studio for **Qwen-Image 2.1** running on ComfyUI (`A:\ComfyUI`), with a **Lutheos** agent that can drive the whole app.

Start: `start.bat` → http://127.0.0.1:7860 · Stop: `stop.bat`

## What's in it

| Qwen-Image 2.1 feature | Where |
|---|---|
| Text-to-image up to native 2K (4 MP), 10 aspect ratios | **Create** · Resolution `2K · 4 MP` |
| Typography (exact text in quotes) | Create · Tasks → *Typography poster* |
| Native transparency (RGBA PNG) | *Transparent background* toggle (uses the official RGBA prompt wrapper) |
| Subject extraction / background removal | ✂ **Cutout** on any image · Tasks → *Extract subject* |
| Edit transparent layers, replace text | Tasks → *Edit transparent layer*, *Replace text* |
| Up to 10 reference images, `<image1>`…`<image10>` tags | **Edit** (drag to reorder, rotate/flip, image 1 = target) |
| Local edits: separate mask (keeps the original intact) | **Region** → *Mask*, with optional "keep pixels outside the mask identical" |
| Local edits: colored circles / painted marks | **Region** → *Circles & marks* |
| Group photo, virtual try-on, interior design, product scene, identity-preserving edits | **Tasks** |
| Panorama, infographic, storyboard, character turnaround, style transfer, relight | **Tasks** |
| Sequential edits → animation | *Chain edits* (Advanced) + **Sequence** bar → GIF / WebP |
| Steps, CFG + negative prompt, seed, sampler, scheduler, reference resolution, KV-cache | Advanced · ⚙ Settings |

Also: live progress, queue with cancel, batch count, compare slider, gallery with search/favorites/transparent filter, reuse settings, ✨ prompt enhancer (Lutheos).

Opaque results are saved as RGB (no accidental semi-transparent pixels); transparent results keep their alpha. Deleted images go to `ComfyUI/output/_qwenstudio_trash`.

## Lutheos agent

1. ⚙ Settings → paste your `lrsk-…` key → **Test** → Save. The key is stored in `data/settings.json` and is never sent back to the browser.
2. Open **✦ Agent** and ask in plain language, e.g.
   *"Make 3 transparent sticker designs of a cat astronaut, look at them and keep the best"* or
   *"Put the jacket from ref 2 on the person in ref 1, then make a 360° panorama of the result"*.

The agent (OpenAI-compatible `https://lutheos.com/v1/chat/completions`, streamed, with tool calling) can generate, edit, cut out, run task presets, inspect images with the vision model, fill the UI controls, show images, manage references, favorite, build animations, cancel jobs and change engine settings.

Working with images in the chat:
- **Add images**: 📎 upload, drag & drop files, drag gallery thumbnails or studio references onto the panel, Ctrl+V, ＋ Current, ＋ Refs. The agent actually sees them (vision) when the agent model supports images.
- **@handles**: every image in a chat gets a number (`@1`, `@2`…), both your attachments and results. Type `@` to pick one: *"put the logo from @1 on the mug in @4"*.
- **Result cards**: hover a result for ⧉ Vary, ✎ Edit, ✂ Cutout, ＋ attach, ⇢ Studio, ⤓ download. Click it to open it in the viewport.
- **Live progress** for every generation in its card, **NEXT** suggestion buttons after each reply, **■ Stop** while it works, and chats are saved (🕘 history) and restored after a reload.

Set `LUTHEOS_BASE_URL` to point the agent at another OpenAI-compatible endpoint.

## API (for scripts and other agents)

Interactive docs: http://127.0.0.1:7860/docs

```bash
# generate and wait for the result
curl -X POST http://127.0.0.1:7860/api/generate -H "Content-Type: application/json" \
  -d '{"prompt":"a red apple","transparent":true,"megapixels":1,"quality":"balanced","wait":true}'

# the same tools the Lutheos agent uses (OpenAI function schema)
curl http://127.0.0.1:7860/api/tools
curl -X POST http://127.0.0.1:7860/api/tools/edit_image -H "Content-Type: application/json" \
  -d '{"prompt":"make <image1> a watercolor painting","images":["g_qwenstudio_00045_"]}'
```

Main endpoints: `POST /api/generate` · `POST /api/upload` · `GET /api/gallery` · `GET/POST /api/jobs…` · `POST /api/animate` · `POST /api/enhance` · `POST /api/agent/chat` (SSE) · `WS /ws` (job/progress/result/ui events).

## Layout

```
server.py            FastAPI app (routes, websocket, agent stream)
studio/config.py     paths + data/settings.json
studio/engine.py     ComfyUI graph (official Qwen-Image 2.1 nodes), job queue, gallery, animation
studio/presets.py    task presets, transparency wrapper, style chips
studio/agent.py      Lutheos client, prompt enhancer, agent tools + loop
static/              UI (index.html, style.css, app.js)
data/                settings.json, history.json (gallery metadata)
_backup_v2_20261125/ previous version
```

## Configuration & Tests

Set `COMFY_ROOT` (defaults to `A:\ComfyUI`) and `COMFY_HOST` (defaults to `127.0.0.1:8188`) to point Qwen Studio at your local ComfyUI installation.

```bash
pip install -r requirements.txt
pytest -q
```

## License

MIT — see [LICENSE](LICENSE).
