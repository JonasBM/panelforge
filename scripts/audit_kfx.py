#!/usr/bin/env python3
import io
import json
from pathlib import Path

from PIL import Image, ImageDraw

from panelforge.cbz import open_archive
from panelforge.imaging import load_pages
from panelforge.validation.kfx import (
    F_FIXED_HEIGHT,
    F_FIXED_WIDTH,
    F_STORY_NAME,
    S_DOCUMENT_DATA,
    S_EXTERNAL_RESOURCE,
    S_RAW_MEDIA,
    S_SECTION,
    S_STORYLINE,
    _field,
    _ident,
    _list,
    _load,
    _name,
    _page_template,
    _parse_page,
    _struct,
)


def parse_kfx(path):
    book = _load(Path(path), [])
    doc = book.fragments.get(S_DOCUMENT_DATA)
    sections = list(book.fragments.get_all(S_SECTION))
    ordered = []
    if doc is not None:
        for order in _list(_field(doc.value, "$169")) or []:
            order = _struct(order)
            for section_name in _list(_field(order, "$170")) or []:
                for section in sections:
                    if str(section.fid) == str(section_name):
                        ordered.append(section); break
    if not ordered: ordered = list(sections)
    resources = {str(f.fid) for f in book.fragments.get_all(S_EXTERNAL_RESOURCE) if f.fid is not None}
    raw = {str(f.fid) for f in book.fragments.get_all(S_RAW_MEDIA) if f.fid is not None}
    positioned = set()
    pm = book.fragments.get("$265")
    if pm is not None:
        for entry in _list(pm.value) or []:
            eid = _ident(_field(_struct(entry), "$185"))
            if eid is not None: positioned.add(eid)
    pages = []
    for section in ordered:
        template = _page_template(section.value)
        w, h = _field(template, F_FIXED_WIDTH), _field(template, F_FIXED_HEIGHT)
        story_name = _name(_field(template, F_STORY_NAME))
        story = next((s for s in book.fragments.get_all(S_STORYLINE) if str(s.fid) == story_name), None)
        if story is None:
            pages.append([]); continue
        panels, _errors = _parse_page(story.value, w, h, resources, raw, positioned)
        pages.append([{k: (v.to_dict() if hasattr(v, "to_dict") else v) for k, v in p.items()} for p in panels])
    return pages

def audit(kfx, cbz, output):
    parsed = parse_kfx(kfx)
    pages = load_pages(open_archive(cbz))
    output.mkdir(parents=True, exist_ok=True)
    (output / "kfx-panels.json").write_text(json.dumps(parsed, indent=2) + "\n", encoding="utf-8")
    for i, page in enumerate(pages):
        source_image = Image.open(io.BytesIO(page.data)).convert("RGB")
        w, h = source_image.size
        im = source_image.copy()
        draw = ImageDraw.Draw(im)
        kfx_panels = parsed[i] if i < len(parsed) else []
        for p in kfx_panels:
            s = p["source"]
            box = (s["x"]*w, s["y"]*h, (s["x"]+s["w"])*w, (s["y"]+s["h"])*h)
            draw.rectangle(box, outline=(255, 0, 0), width=max(2, w//320))
            v = p.get("visible")
            if v:
                vb = (v["x"]*w, v["y"]*h, (v["x"]+v["w"])*w, (v["y"]+v["h"])*h)
                draw.rectangle(vb, outline=(0, 120, 255), width=max(1, w//500))
                crop = source_image.crop(
                    (max(0, int(vb[0])), max(0, int(vb[1])),
                     min(w, round(vb[2])), min(h, round(vb[3])))
                )
                crop.save(output / f"zoom-p{i+1:04d}-{p['ordinal']:03d}.jpg", quality=90)
            draw.text((box[0]+4, box[1]+2), str(p["ordinal"]), fill=(255, 0, 0))
        im.save(output / f"kfx-p{i+1:04d}.jpg", quality=88)
    return len(parsed), sum(len(p) for p in parsed)

if __name__ == "__main__":
    import sys
    kfx=Path(sys.argv[1]); cbz=Path(sys.argv[2]); out=Path(sys.argv[3])
    print(audit(kfx,cbz,out))
