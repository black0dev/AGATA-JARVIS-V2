"""Editable, photo-led PowerPoint layout for Ágata."""
import re
import textwrap
from PIL import Image
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE

W, H = 13.333, 7.5


def color(hexcode):
    return RGBColor.from_string(hexcode.lstrip("#"))


def text(slide, value, x, y, w, h, size, ink, heading=False):
    box = slide.shapes.add_textbox(*map(Inches, (x, y, w, h)))
    frame = box.text_frame
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    frame.text = value
    for p in frame.paragraphs:
        p.font.name = "Georgia" if heading else "Arial"
        p.font.size = Pt(size)
        p.font.color.rgb = color(ink)
        p.space_after = Pt(0)
        p.line_spacing = 1.06


def picture(slide, path, credit, x, y, w, h):
    # Keep diagrams intact. PowerPoint crops photographs non-destructively.
    with Image.open(path) as source:
        ratio = source.width / source.height
    contain = re.search(r"diagram|chart|infograph|map\b|scheme|illustration|esquema", credit, re.I)
    if contain:
        iw = min(w, h * ratio)
        ih = iw / ratio
        x, y = x + (w - iw) / 2, y + (h - ih) / 2
        w, h = iw, ih
    shape = slide.shapes.add_picture(path, *map(Inches, (x, y, w, h)))
    if ratio > w / h:
        shape.crop_left = shape.crop_right = max(0, (1 - w / h / ratio) / 2)
    else:
        shape.crop_top = shape.crop_bottom = max(0, (1 - ratio * h / w) / 2)
    if credit:
        slide.notes_slide.notes_text_frame.text = "Imagen · " + credit + (
            "" if contain else "\nRecorte de encuadre en PowerPoint.")


def body_text(item):
    lines = []
    for line in item["text"].splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            lines.append(re.sub(r"^[-•*] ", "", line).replace("**", ""))
    return "\n".join(lines)


def render(title, items, palette, images, destination):
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(W), Inches(H)
    deck.core_properties.title = title
    navy, paper = palette["dark"], "#F6F7F2"
    used = set()

    def new(bg):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = color(bg)
        return slide

    def image_for(query):
        path = images(query)
        if not path or path in used:
            return None
        used.add(path)
        return path

    lead = items[0]
    cover = image_for(lead.get("cover") or title)
    slide = new(navy)
    if cover:
        picture(slide, cover, images.credits.get(cover, ""), 6.9, 0, W - 6.9, H)
    width = 5.65 if cover else 11.6
    size = 55
    while size > 24 and len(textwrap.wrap(title, int(width * 133 / size))) > int(350 / size):
        size -= 2
    text(slide, title, .77, .65, width, 6.2, size, "#FFFFFF", True)

    for idx, item in enumerate(items):
        path = image_for(item["keyword"])
        heading = item["title"] or title
        body = body_text(item)
        # Make continuation pages for dense content instead of clipping it.
        pages = textwrap.wrap(body, 230 if path else 390, replace_whitespace=False) or [""]
        for part, paragraph in enumerate(pages):
            dark = idx % 3 == 1
            slide = new(navy if dark else paper)
            ink = "#FFFFFF" if dark else navy
            side = idx % 2
            photo = path if not part else None
            if photo:
                picture(slide, photo, images.credits.get(photo, ""),
                        0 if side else 6.95, 0, W - 6.95, H)
            x = 7.05 if side and photo else .72
            w = 5.6 if photo else 11.5
            headline_size = 38 if photo else 46
            while headline_size > 22 and len(textwrap.wrap(heading, int(w * 130 / headline_size))) > 2:
                headline_size -= 2
            short = len(heading) <= 19 and len(paragraph) <= 150
            text(slide, heading, x, 1.48 if short else .92, w, 1.75, headline_size, ink, True)
            size = 23 if len(paragraph) < 130 else 19
            while size > 14 and sum(max(1, len(textwrap.wrap(line, int(w*130/size))))
                                    for line in paragraph.splitlines()) * size > 202:
                size -= 1
            text(slide, paragraph, x, 2.31 if short else 2.85, w, 3.55, size, ink)
            text(slide, f"{idx+1:02d}   /   {len(items):02d}", x, 6.75, w, .3, 12, ink)

    last = new(navy)
    summary = lead.get("summary") or body_text(items[-1]).split("\n")[-1] or items[-1]["title"]
    closing = image_for(lead["closing"]) if lead.get("closing") and len(summary) < 130 else None
    if closing:
        picture(last, closing, images.credits.get(closing, ""), 0, 3.95, W, H - 3.95)
    text(last, summary, .85, .22 if closing else .65, 11.5, 3.5 if closing else 6.2,
         37 if closing else (46 if len(summary) < 130 else 30), "#FFFFFF", True)
    deck.save(str(destination))
