"""Task presets that map Qwen-Image 2.1 capabilities (from the official release) to ready prompts.

Each preset has a `template`. `{text}` is replaced by what the user types in the preset's field.
Reference tags follow the ComfyUI convention: <image1> is the edit target, <image2>... are references.
"""

TRANSPARENT_T2I_WRAP = (
    'This is an RGBA format image with transparency. {prompt}. '
    'The image has an alpha channel and a transparent background.'
)
TRANSPARENT_EDIT_SUFFIX = ' Output a PNG image with an alpha channel and a transparent background.'

ASPECTS = {
    '1:1': (1, 1), '16:9': (16, 9), '9:16': (9, 16), '4:3': (4, 3), '3:4': (3, 4),
    '3:2': (3, 2), '2:3': (2, 3), '21:9': (21, 9), '9:21': (9, 21), '2:1': (2, 1),
}

QUALITY_STEPS = {'fast': 16, 'balanced': 25, 'high': 40, 'max': 50}

TASKS = [
    # --- Transparency ---------------------------------------------------------------
    {'id': 'transparent_asset', 'name': 'Transparent asset', 'icon': '◩', 'category': 'Transparency',
     'mode': 'create', 'transparent': True, 'refs': [0, 0],
     'field': 'What object/asset?', 'example': 'a glossy red apple with a single green leaf, studio product lighting',
     'template': '{text}', 'hint': 'Text → RGBA PNG with real alpha channel.'},
    {'id': 'transparent_scene', 'name': 'Layered composition', 'icon': '◫', 'category': 'Transparency',
     'mode': 'create', 'transparent': True, 'refs': [0, 0],
     'field': 'Which elements?', 'example': 'a coffee cup, a croissant and scattered coffee beans arranged as a breakfast flat-lay',
     'template': 'A composition of multiple separate elements: {text}', 'hint': 'Multi-element transparent artwork for design work.'},
    {'id': 'cutout', 'name': 'Extract subject', 'icon': '✂', 'category': 'Transparency',
     'mode': 'edit', 'transparent': True, 'refs': [1, 1],
     'field': 'Which subject? (optional)', 'example': 'the person',
     'template': 'Extract {text} from <image1> as a standalone layer and remove the background, and output a PNG image',
     'empty_template': 'Remove the background, and output a PNG image',
     'hint': 'Photo → RGBA layer of the subject.'},
    {'id': 'edit_transparent', 'name': 'Edit transparent layer', 'icon': '✎', 'category': 'Transparency',
     'mode': 'edit', 'transparent': True, 'refs': [1, 1],
     'field': 'What to change?', 'example': 'change the expression to a big happy smile',
     'template': 'In <image1>, {text}. Keep the transparent background and the alpha channel.',
     'hint': 'Upload an RGBA PNG; the edit keeps its transparency.'},
    {'id': 'replace_text_layer', 'name': 'Replace text', 'icon': 'T', 'category': 'Typography',
     'mode': 'edit', 'transparent': False, 'refs': [1, 1],
     'field': 'Old text → new text', 'example': 'BLOOM → Qwen-Image',
     'template': 'In <image1>, replace the text as follows: {text}. Keep the same font style, color, layout and everything else unchanged.',
     'hint': 'Swaps lettering while keeping type style. Works on transparent layers too.'},
    # --- Multi-reference ------------------------------------------------------------
    {'id': 'group_photo', 'name': 'Group photo', 'icon': '👥', 'category': 'Multi-reference',
     'mode': 'edit', 'transparent': False, 'refs': [2, 10],
     'field': 'Scene / setting', 'example': 'standing together on a sunny beach, smiling at the camera, natural light',
     'template': 'A single group photograph of all the people from the reference images ({tags}) together, {text}. Preserve every person\'s facial identity, hairstyle and features exactly.',
     'hint': 'Combine up to 10 portraits into one photo.'},
    {'id': 'virtual_tryon', 'name': 'Virtual try-on', 'icon': '👗', 'category': 'Multi-reference',
     'mode': 'edit', 'transparent': False, 'refs': [2, 10],
     'field': 'Extra direction', 'example': 'full-body fashion editorial, clean studio background',
     'template': 'Dress the person in <image1> with the clothing and accessories from {others}. Preserve the face, hair, body shape and pose of <image1>. The garments fit naturally with realistic fabric folds. {text}',
     'hint': 'image 1 = model, others = clothing, shoes, bag, hat…'},
    {'id': 'interior', 'name': 'Interior design', 'icon': '🛋', 'category': 'Multi-reference',
     'mode': 'edit', 'transparent': False, 'refs': [2, 10],
     'field': 'Room & style', 'example': 'a bright Scandinavian living room with large windows and oak flooring',
     'template': 'Design {text}, furnished with every item from the reference images ({tags}), arranged naturally in the room. Keep each furnishing\'s shape, material and color faithful to its reference. Photorealistic interior photography.',
     'hint': 'Up to 10 furniture/decor images → one room.'},
    {'id': 'product_scene', 'name': 'Product scene', 'icon': '📦', 'category': 'Fidelity',
     'mode': 'edit', 'transparent': False, 'refs': [1, 4],
     'field': 'Scene', 'example': 'on a wet black stone surface with splashing water, dramatic rim light, commercial ad',
     'template': 'Place the product from <image1> {text}. Preserve the product\'s exact shape, label text, logo, colors and textures.',
     'hint': 'Keeps label text, shape and texture of the product.'},
    {'id': 'identity_edit', 'name': 'Portrait edit (keep identity)', 'icon': '🙂', 'category': 'Fidelity',
     'mode': 'edit', 'transparent': False, 'refs': [1, 3],
     'field': 'What to change?', 'example': 'wearing a navy business suit in a modern office, soft window light',
     'template': 'Edit <image1>: the same person {text}. Preserve the facial identity, facial features, skin tone and hairstyle exactly.',
     'hint': 'Changes clothes/scene/lighting while preserving the face.'},
    {'id': 'expression', 'name': 'Change expression', 'icon': '😄', 'category': 'Fidelity',
     'mode': 'edit', 'transparent': False, 'refs': [1, 1],
     'field': 'New expression', 'example': 'laughing with eyes slightly closed',
     'template': 'Change the expression of the subject in <image1> to {text}. Keep identity, pose, clothing, background and lighting unchanged.',
     'hint': ''},
    # --- Task coverage --------------------------------------------------------------
    {'id': 'panorama', 'name': '360° panorama', 'icon': '🌐', 'category': 'Tasks',
     'mode': 'edit', 'transparent': False, 'refs': [1, 1], 'aspect': '2:1',
     'field': 'Environment (optional)', 'example': 'the surrounding street scene',
     'template': 'Generate a 360-degree equirectangular panorama of the scene around <image1>, {text}. Seamless left and right edges, consistent lighting and perspective.',
     'empty_template': 'Generate a 360-degree equirectangular panorama of the full environment around <image1>. Seamless left and right edges, consistent lighting and perspective.',
     'custom_size': True, 'hint': 'From a selfie/photo to a 2:1 panorama.'},
    {'id': 'infographic', 'name': 'Infographic', 'icon': '📊', 'category': 'Tasks',
     'mode': 'edit', 'transparent': False, 'refs': [1, 2],
     'field': 'Topic / content', 'example': 'the outfit: list each garment with name, material and price callouts',
     'template': 'Expand <image1> into a detailed, information-rich infographic about {text}. Clean layout, clear headings, labels with leader lines, icons and readable typography.',
     'hint': 'Photo → designed infographic with readable text.'},
    {'id': 'storyboard', 'name': 'Storyboard', 'icon': '🎬', 'category': 'Tasks',
     'mode': 'edit', 'transparent': False, 'refs': [1, 3], 'aspect': '16:9',
     'field': 'Story', 'example': 'the character finds a glowing map in an attic and sets off on an adventure, 6 panels',
     'template': 'Using the character from the three-view reference <image1>, create a complete storyboard sheet: {text}. Consistent character design in every panel, numbered panels, cinematic framing.',
     'custom_size': True, 'hint': 'Character turnaround → multi-panel storyboard.'},
    {'id': 'three_view', 'name': 'Character turnaround', 'icon': '🧍', 'category': 'Tasks',
     'mode': 'edit', 'transparent': False, 'refs': [1, 1], 'aspect': '16:9',
     'field': 'Style (optional)', 'example': 'clean white background, concept-art sheet',
     'template': 'Create a three-view character reference sheet (front, side, back) of the character in <image1>, {text}. Consistent proportions and outfit.',
     'custom_size': True, 'hint': ''},
    {'id': 'style_transfer', 'name': 'Style transfer', 'icon': '🎨', 'category': 'Tasks',
     'mode': 'edit', 'transparent': False, 'refs': [1, 2],
     'field': 'Target style', 'example': 'a Studio-Ghibli-like hand-painted watercolor illustration',
     'template': 'Redraw <image1> as {text}, keeping the composition, subjects and layout.',
     'hint': 'Optional: add a style reference as image 2 and say "in the style of <image2>".'},
    {'id': 'relight', 'name': 'Relight', 'icon': '💡', 'category': 'Tasks',
     'mode': 'edit', 'transparent': False, 'refs': [1, 1],
     'field': 'Lighting', 'example': 'golden-hour sunlight from the left with long warm shadows',
     'template': 'Relight <image1> with {text}. Keep the subject, identity and composition unchanged.',
     'hint': ''},
    # --- Typography -----------------------------------------------------------------
    {'id': 'poster', 'name': 'Typography poster', 'icon': '🅰', 'category': 'Typography',
     'mode': 'create', 'transparent': False, 'refs': [0, 0], 'aspect': '3:4',
     'field': 'Poster content (put text in quotes)', 'example': 'a jazz festival poster with the title "BLUE NOTE NIGHTS", date "AUG 14", art-deco style',
     'template': '{text}. Precise, correctly spelled typography integrated into the layout.',
     'hint': 'Qwen-Image 2.1 renders multi-line text, fonts and layout.'},
    {'id': 'logo', 'name': 'Logo / sticker (transparent)', 'icon': '⭐', 'category': 'Typography',
     'mode': 'create', 'transparent': True, 'refs': [0, 0],
     'field': 'Logo description', 'example': 'a minimal fox-head logo with the word "KITSU" in bold rounded letters',
     'template': '{text}, flat vector style, clean edges', 'hint': ''},
]

STYLE_CHIPS = [
    ('Photoreal', 'photorealistic, natural light, shot on 35mm, fine skin and material detail'),
    ('Cinematic', 'cinematic still, dramatic volumetric lighting, anamorphic framing, film grain'),
    ('Editorial', 'high-fashion editorial photography, studio strobe, crisp detail'),
    ('Product', 'commercial product photography, softbox lighting, clean reflections'),
    ('Anime', 'detailed anime illustration, clean line art, vibrant cel shading'),
    ('3D render', 'stylized 3D render, soft global illumination, subsurface scattering'),
    ('Watercolor', 'hand-painted watercolor illustration, soft paper texture'),
    ('Isometric', 'isometric 3D diorama, miniature, tilt-shift'),
    ('Flat vector', 'flat vector illustration, bold shapes, limited palette'),
    ('Neon', 'neon cyberpunk night, wet streets, glowing signage'),
]


def task_by_id(task_id: str):
    for t in TASKS:
        if t['id'] == task_id:
            return t
    return None


def render_task_prompt(task: dict, text: str, n_refs: int) -> str:
    text = (text or '').strip()
    tpl = task.get('empty_template') if (not text and task.get('empty_template')) else task['template']
    tags = ', '.join(f'<image{i}>' for i in range(1, n_refs + 1)) or '<image1>'
    others = ', '.join(f'<image{i}>' for i in range(2, n_refs + 1)) or '<image2>'
    return tpl.replace('{text}', text).replace('{tags}', tags).replace('{others}', others).strip()
