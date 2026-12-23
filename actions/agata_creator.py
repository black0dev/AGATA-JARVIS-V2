import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

import requests

from core.document_paths import document_folder
from agent.documents import run_project
from actions.document_images import DocumentImages

OPENCODE_API_KEY = os.getenv("OPENCODE_API_KEY")
OPENCODE_BASE_URL = "https://opencode.ai/zen/v1"
OPENCODE_MODEL = "nemotron-3-super-free"
OPENCODE_FALLBACK_MODEL = "deepseek-v4-flash-free"

AGATA_FOLDER = document_folder()

def safe_name(title):
    return re.sub(r"[^\w.-]+", "_", title)[:60]


def _ensure_folder():
    AGATA_FOLDER.mkdir(parents=True, exist_ok=True)


def _call_opencode(prompt: str, max_tokens: int = 4000) -> str:
    if not OPENCODE_API_KEY:
        return "[OpenCode] Sin clave"
    last_error = ""
    for model in [OPENCODE_MODEL, OPENCODE_FALLBACK_MODEL]:
        headers = {
            "Authorization": f"Bearer {OPENCODE_API_KEY}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are an elite document designer and content creator. "
                        "You craft beautifully structured, professional content for documents and presentations. "
                        "For Word documents: include rich formatting suggestions, elegant structure, professional tone. "
                        "For PowerPoint: break content into slide-by-slide format with design notes. "
                        "Use professional language with a creative, elegant flair. "
                        "Respond in the same language as the prompt. "
                        "IMPORTANT: Output ONLY the final content. Do NOT include your thinking process, analysis, "
                        "or reasoning. Start directly with the document/presentation content."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "max_tokens": max_tokens,
            "temperature": 0.7,
        }
        try:
            r = requests.post(
                f"{OPENCODE_BASE_URL}/chat/completions",
                headers=headers,
                json=payload,
                timeout=60,
            )
            if r.status_code == 200:
                msg = r.json()["choices"][0]["message"]
                content = msg.get("content", "")
                if content and len(content.strip()) > 20:
                    return content
                last_error = f"[OpenCode] Model {model} returned empty content"
            else:
                last_error = f"[OpenCode Error {r.status_code}]: {r.text[:300]}"
        except Exception as e:
            last_error = f"[OpenCode Connection Error]: {str(e)[:200]}"
    return last_error or "[OpenCode Error]: All models failed"


def _call_ollama(prompt: str, max_tokens: int = 4000) -> str:
    try:
        r = requests.post(
            "http://localhost:11434/api/generate",
            json={
                "model": "phi:2.7b",
                "prompt": prompt,
                "stream": False,
                "options": {
                    "num_predict": max_tokens,
                    "temperature": 0.7,
                },
            },
            timeout=180,
        )
        if r.status_code == 200:
            data = r.json()
            content = data.get("response", "") or data.get("message", {}).get("content", "")
            return content
        return f"[Ollama Error {r.status_code}]: {r.text[:300]}"
    except Exception as e:
        return f"[Ollama Connection Error]: {str(e)[:200]}"


def _call_gemini_fast(prompt: str) -> str:
    from core.config import gemini_generate
    from core.ai_providers import generate_gemini_cli
    try:
        cli_result = generate_gemini_cli(prompt, max_tokens=2000)
        if cli_result and not cli_result.startswith("[Gemini CLI"):
            return cli_result
    except Exception:
        pass
    for model in ("gemini-3.1-flash-lite", "gemini-3.5-flash"):
        try:
            result = gemini_generate(prompt, model=model, max_tokens=4000)
            if result and result.strip():
                return result
            reason = "respuesta vacía"
        except Exception as exc:
            code = getattr(exc, "code", None)
            reason = {404: "modelo no disponible", 429: "cuota agotada",
                      403: "acceso denegado", 400: "petición o clave inválida"}.get(
                          code, type(exc).__name__)
            if code not in (404, 429, 503):
                break
    return f"[Gemini] {model}: {reason}"


# ─── COLOR PALETTES ────────────────────────────────────────────────────

PALETTES = {
    "elegant": {
        "primary": "#2C3E50", "secondary": "#E74C3C", "accent": "#3498DB",
        "light": "#ECF0F1", "dark": "#1A252F", "text": "#2C3E50",
    },
    "pastel": {
        "primary": "#6C5CE7", "secondary": "#FD79A8", "accent": "#00CEC9",
        "light": "#F8F5FF", "dark": "#2D1B69", "text": "#4A3F6B",
    },
    "corporativo": {
        "primary": "#1B4F72", "secondary": "#2874A6", "accent": "#D4AC0D",
        "light": "#EBF5FB", "dark": "#0B2D47", "text": "#1B4F72",
    },
    "moderno": {
        "primary": "#0A0A0A", "secondary": "#FF6B6B", "accent": "#4ECDC4",
        "light": "#F7F7F7", "dark": "#0A0A0A", "text": "#2D2D2D",
    },
    "rosa": {
        "primary": "#E91E63", "secondary": "#9C27B0", "accent": "#FFD54F",
        "light": "#FCE4EC", "dark": "#880E4F", "text": "#4A0072",
    },
    "nordico": {
        "primary": "#5E81AC", "secondary": "#BF616A", "accent": "#A3BE8C",
        "light": "#ECEFF4", "dark": "#2E3440", "text": "#3B4252",
    },
}


def _design_word(content: str, title: str, palette: str, player=None, speak=None, images=None) -> str:
    try:
        from docx import Document
        from docx.shared import Inches, Pt, RGBColor, Cm, Emu
        from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
        from docx.enum.table import WD_TABLE_ALIGNMENT
        from docx.enum.section import WD_ORIENT
        from docx.oxml.ns import qn, nsdecls
        from docx.oxml import parse_xml
    except ImportError:
        raise ImportError("python-docx no esta instalado. Ejecuta: pip install python-docx")

    images = images or DocumentImages("web", player.write_log)

    _ensure_folder()
    pal = PALETTES.get(palette, PALETTES["elegant"])
    primary_rgb = _hex_to_rgb(pal["primary"])
    secondary_rgb = _hex_to_rgb(pal["secondary"])
    accent_rgb = _hex_to_rgb(pal["accent"])
    text_rgb = _hex_to_rgb(pal["text"])
    light_rgb = _hex_to_rgb(pal["light"])
    dark_rgb = _hex_to_rgb(pal["dark"])

    filename = f"Agata_{safe_name(title)}_{uuid.uuid4().hex[:6]}.docx"
    filepath = AGATA_FOLDER / filename

    doc = Document()

    doc.core_properties.title = title
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.15)
    section.top_margin = section.bottom_margin = Cm(2.1)
    section.footer_distance = Cm(1.05)
    style = doc.styles["Normal"]
    style.font.name = "Arial"
    style.font.size = Pt(12)
    style.font.color.rgb = RGBColor(*text_rgb)
    style.paragraph_format.space_after = Pt(9)
    style.paragraph_format.line_spacing = 1.22
    style.paragraph_format.widow_control = True
    for name, size, ink in [
        ("Title", 39 if len(title) < 65 else 30, (0, 0, 0)),
        ("Heading 1", 29, primary_rgb), ("Heading 2", 22, primary_rgb),
        ("Heading 3", 16, dark_rgb)
    ]:
        st = doc.styles[name]
        st.font.name = "Georgia"
        fonts = st.element.get_or_add_rPr().rFonts
        for attr in ("asciiTheme", "hAnsiTheme"):
            fonts.attrib.pop(qn("w:" + attr), None)
        st.font.size = Pt(size)
        st.font.bold = False
        st.font.color.rgb = RGBColor(*ink)
        st.paragraph_format.keep_with_next = True
        st.paragraph_format.space_before = Pt(0 if name == "Title" else 13)
        st.paragraph_format.space_after = Pt(10)
        st.paragraph_format.line_spacing = 1.04
        props = st.element.get_or_add_pPr()
        for border in props.findall(qn("w:pBdr")):
            props.remove(border)
    doc.add_paragraph(title, "Title")
    content = re.sub(r"^\s*# +[^\n]+\n?", "", content, count=1)
    first_paragraph = True
    page_pending = False

    # ── CONTENT WITH TABLES / IMAGES ──
    if images.mode != "none" and not re.search(r"(?im)^\s*\[(?:IMAGE|IMAGEN):", content):
        content += f"\n[IMAGE: {title}]"
    lines = content.strip().split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue

        # heading detection
        if line == "[PAGE]":
            page_pending = True
        elif line.startswith("# ") or line.startswith("## ") or line.startswith("### "):
            level = len(line) - len(line.lstrip("#"))
            heading_text = re.sub(r"^#+\s*", "", line)
            p = doc.add_paragraph()
            if page_pending:
                p.paragraph_format.page_break_before = True
                page_pending = False
            p.style = doc.styles[f"Heading {min(level, 3)}"]
            run = p.add_run(heading_text)

        # image insertion
        elif line.upper().startswith(("[IMAGE:", "[IMAGEN:")):
            kw_match = re.search(r"\[(?:IMAGE|IMAGEN):\s*(.+?)\]", line, re.IGNORECASE)
            if kw_match and speak:
                pass
            if kw_match:
                keyword = kw_match.group(1).strip()
                player.write_log(f"[Agata] Buscando imagen: {keyword}")
                img_path = images(keyword)
                if img_path:
                    try:
                        p = doc.add_paragraph()
                        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                        run = p.add_run()
                        from PIL import Image
                        with Image.open(img_path) as photo:
                            width = min(16.1, 11.0 * photo.width / photo.height)
                        p.paragraph_format.left_indent = Cm((16.1 - width) / 2)
                        run.add_picture(img_path, width=Cm(width))
                        p.paragraph_format.space_before = Pt(6)
                        p.paragraph_format.space_after = Pt(4)
                        p.paragraph_format.line_spacing = 1.0
                        credit = images.credits.get(img_path)
                        if credit:
                            p.paragraph_format.keep_with_next = True
                            _image_credit(doc, credit, p.paragraph_format.left_indent)
                    except Exception as exc:
                        images.missing += 1
                        images.report(f"Error al insertar imagen: {type(exc).__name__}")

        # table detection
        elif line.startswith("[TABLE]") or line.startswith("[TABLA]"):
            table_lines = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("[ENDTABLE]") and not lines[i].strip().startswith("[FIN_TABLA]"):
                table_lines.append(lines[i].strip())
                i += 1
            if table_lines:
                _build_table(doc, table_lines, pal)

        # bullet points
        elif line.startswith("- "):
            bullet_text = line[2:]
            p = doc.add_paragraph(style="List Bullet")
            p.clear()
            run = p.add_run(bullet_text)
            run.font.size = Pt(11)
            run.font.color.rgb = RGBColor(*text_rgb)

        # numbered list
        elif re.match(r"^\d+[\.\)]\s", line):
            p = doc.add_paragraph(style="List Number")
            p.clear()
            run = p.add_run(re.sub(r"^\d+[\.\)]\s*", "", line))
            run.font.size = Pt(11)
            run.font.color.rgb = RGBColor(*text_rgb)

        # blockquote
        elif line.startswith("> "):
            quote_text = line[2:]
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(1.5)
            p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.space_after = Pt(8)
            run = p.add_run(quote_text)
            run.font.size = Pt(11)
            run.font.italic = True
            run.font.color.rgb = RGBColor(*secondary_rgb)

        elif not line.startswith(("---", "===")):
            p = doc.add_paragraph()
            for chunk in re.split(r"(\*\*.+?\*\*)", line):
                run = p.add_run(chunk.strip("*"))
                run.bold = chunk.startswith("**")
                if first_paragraph:
                    run.font.size = Pt(15)
                    run.font.color.rgb = RGBColor(*primary_rgb)
            first_paragraph = False
        i += 1

    footer = section.footer.paragraphs[0]
    footer.style = doc.styles["Normal"]
    footer.paragraph_format.tab_stops.clear_all()
    from docx.enum.text import WD_TAB_ALIGNMENT
    footer.paragraph_format.tab_stops.add_tab_stop(Cm(16.6), WD_TAB_ALIGNMENT.RIGHT)
    label = title if len(title) < 70 else title[:66].rstrip() + "…"
    footer_run = footer.add_run(label + "\t")
    footer_run.font.size = Pt(9)
    footer_run.font.color.rgb = RGBColor(*primary_rgb)
    footer._p.append(parse_xml(f'<w:fldSimple {nsdecls("w")} w:instr="PAGE"/>'))
    doc.save(str(filepath))
    return str(filepath)


def _image_credit(doc, credit, indent):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.shared import Pt, RGBColor

    p = doc.add_paragraph()
    p.paragraph_format.left_indent = indent
    parts = credit.replace("none (Landsat)", "Landsat").replace("Public domain", "Dominio público").split(" · ")
    url = parts.pop() if parts[-1].startswith("https://") else None
    if parts[0].startswith("File:") and len(parts) >= 3:
        parts.pop(0)
    run = p.add_run(" · ".join(parts) + ("   ·   " if url else ""))
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(77, 94, 109)
    if url:
        link = OxmlElement("w:hyperlink")
        link.set(qn("r:id"), p.part.relate_to(url, RT.HYPERLINK, is_external=True))
        source = p.add_run("Fuente de la imagen")
        source.font.size = Pt(9)
        source.font.color.rgb = RGBColor(29, 88, 128)
        source.underline = True
        link.append(source._r)
        p._p.append(link)


def _build_table(doc, lines: list[str], pal: dict):
    from docx.shared import Inches, Pt, RGBColor, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml.ns import qn, nsdecls
    from docx.oxml import parse_xml

    primary_rgb = _hex_to_rgb(pal["primary"])
    light_rgb = _hex_to_rgb(pal["light"])
    dark_rgb = _hex_to_rgb(pal["dark"])
    text_rgb = _hex_to_rgb(pal["text"])

    rows_data = []
    for line in lines:
        if line.startswith("|") and line.endswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                rows_data.append(cells)

    if not rows_data:
        return

    num_cols = max(len(r) for r in rows_data)
    table = doc.add_table(rows=len(rows_data), cols=num_cols)
    table.style = "Normal Table"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    for row_idx, row_data in enumerate(rows_data):
        props = table.rows[row_idx]._tr.get_or_add_trPr()
        props.append(parse_xml(f'<w:cantSplit {nsdecls("w")}/>'))
        if row_idx == 0:
            props.append(parse_xml(f'<w:tblHeader {nsdecls("w")}/>'))
        for col_idx in range(num_cols):
            cell = table.cell(row_idx, col_idx)
            cell_text = row_data[col_idx] if col_idx < len(row_data) else ""
            cell.paragraphs[0].paragraph_format.space_before = Pt(6)
            cell.paragraphs[0].paragraph_format.space_after = Pt(6)
            run = cell.paragraphs[0].add_run(cell_text)

            if row_idx == 0:
                run.font.bold = True
                run.font.size = Pt(10)
                run.font.color.rgb = RGBColor(255, 255, 255)
                shading = parse_xml(
                    f'<w:shd {nsdecls("w")} w:fill="{pal["primary"].lstrip("#")}" w:val="clear"/>'
                )
                cell._tc.get_or_add_tcPr().append(shading)
            else:
                run.font.size = Pt(10)
                run.font.color.rgb = RGBColor(*text_rgb)
                if row_idx % 2 == 0:
                    shading = parse_xml(
                        f'<w:shd {nsdecls("w")} w:fill="{pal["light"].lstrip("#")}" w:val="clear"/>'
                    )
                    cell._tc.get_or_add_tcPr().append(shading)

            cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.LEFT

    doc.add_paragraph("")


def _parse_slides_from_content(content: str) -> list[dict]:
    import re

    slides = []
    blocks = content.split("\n---\n")
    if len(blocks) == 1:
        blocks = content.split("\n\n##")

    for block in blocks:
        block = block.strip()
        if not block:
            continue

        lines = block.split("\n")
        slide_title = ""
        keyword = ""
        slide_lines = []

        for i, line in enumerate(lines):
            stripped = line.strip()
            if not stripped:
                continue

            if i == 0 and (stripped.startswith("## ") or stripped.startswith("# ")):
                raw = re.sub(r"^#+\s*", "", stripped)
                kw_match = re.search(r"\[keyword:\s*(.+?)\]", raw, re.IGNORECASE)
                if kw_match:
                    keyword = kw_match.group(1).strip()
                    raw = re.sub(r"\s*\[keyword:.*?\]", "", raw, flags=re.IGNORECASE).strip()
                slide_title = raw
                slide_lines.append(f"## {raw}")
            else:
                slide_lines.append(stripped)

        if not slide_title:
            for line in lines:
                stripped = line.strip()
                if stripped and not stripped.startswith("-") and not stripped.startswith("**"):
                    slide_title = stripped[:80]
                    break

        if not keyword and slide_title:
            keyword = f"{slide_title} high quality background"

        slide_text = "\n".join(slide_lines) if slide_lines else block
        slides.append({"title": slide_title, "keyword": keyword, "text": slide_text})

    return slides


def _hex_to_rgb(value):
    return tuple(bytes.fromhex(value.lstrip("#")))


def _design_ppt(content: str, title: str, palette: str, player=None, speak=None, images=None) -> str:
    from .presentation_layout import render
    images = images or DocumentImages("web", player.write_log)
    _ensure_folder()
    filepath = AGATA_FOLDER / f"Agata_{safe_name(title)}_{uuid.uuid4().hex[:6]}.pptx"
    metadata = {}
    def extract(match):
        metadata[match[1].lower()] = match[2].strip()
        return ""
    content = re.sub(r"(?im)^\[(cover|closing|summary): *([^\]\n]+)\] *$", extract, content)
    items = _parse_slides_from_content(content.strip())
    if not items:
        raise ValueError("No se recibió contenido para la presentación.")
    items[0].update(metadata)
    render(title, items, PALETTES[palette], images, filepath)
    return str(filepath)


def write_content(request, doc_type, draft):
    title, topic = request["title"], request["topic"]
    if draft:
        topic += "\nResume este borrador sin añadir datos nuevos:\n" + draft
    prompt = (
        f"Crea contenido profesional y bien estructurado para un {'documento Word' if doc_type == 'word' else 'presentacion PowerPoint'} "
        f"titulado '{title}' sobre el tema: {topic}.\n\n"
    )
    if doc_type == "word":
        prompt += (
            "Formato del contenido (usa estos marcadores para elementos especiales):\n\n"
            "Omite el título, ya está en la plantilla.\n"
            "Abre con un párrafo breve que explique la idea central. Inserta una foto relacionada justo después.\n\n"
            "## Seccion Principal\n"
            "Contenido detallado con datos relevantes y analisis profundo\n"
            "- Punto clave 1 con detalle\n"
            "- Punto clave 2 con detalle\n\n"
            "Para insertar una imagen usa una línea independiente: [IMAGE: 1-3 palabras clave en inglés]\n"
            "Ejemplo: [IMAGE: data analysis dashboard]\n\n"
            "Para insertar una tabla usa:\n"
            "[TABLE]\n"
            "| Columna 1 | Columna 2 | Columna 3 |\n"
            "| Dato 1 | Dato 2 | Dato 3 |\n"
            "| Dato 4 | Dato 5 | Dato 6 |\n"
            "[ENDTABLE]\n\n"
            "Para citas destacadas usa: > Texto de la cita\n"
            "Para separadores de seccion usa: ---\n\n"
            "### Sub-seccion\n"
            "Detalles complementarios\n\n"
            "## Conclusion\n"
            "Resumen elegante y cierre profesional\n\n"
            "Incluye al menos 1 tabla con datos relevantes y 1 imagen si el tema lo permite.\n"
            "Escribe todo en espanol, lenguaje profesional pero calido.\n"
            "IMPORTANTE: No incluyas tu proceso de pensamiento ni analisis. "
            "Empieza directamente con el contenido del documento."
        )
    else:
        prompt += (
            "Empieza con tres líneas de metadatos, sin separador antes de la primera diapositiva:\n"
            "[cover: búsqueda fotográfica breve en inglés, distinta a las demás]\n"
            "[closing: fotografía panorámica del tema en inglés]\n"
            "[summary: una conclusión concreta en español de hasta 110 caracteres]\n"
            "Usa títulos breves y hasta 180 caracteres de desarrollo por diapositiva. "
            "Busca fotografías sin texto, evita diagramas rotulados. "
            "Formato: crea contenido por diapositivas separadas por '---'.\n"
            "Para cada diapositiva:\n"
            "## Titulo de Diapositiva [keyword: terminos de busqueda en ingles]\n"
            "**Idea Principal**\n"
            "- Punto clave 1\n"
            "- Punto clave 2\n"
            "- Punto clave 3\n"
            "Texto complementario breve\n\n"
            "IMPORTANTE: Despues de cada titulo de diapositiva, incluye SIEMPRE [keyword: ...] "
            "con 1-3 palabras clave en INGLES que describan una imagen de fondo ideal para esa diapositiva. "
            "Ejemplo: ## Exploracion Espacial [keyword: mars rover space exploration]\n"
            "Incluye 5-8 diapositivas. Escribe todo en espanol, lenguaje profesional pero calido.\n"
            "IMPORTANTE: No incluyas tu proceso de pensamiento ni analisis. "
            "Empieza directamente con el contenido de la primera diapositiva."
        )

    content = _call_opencode(prompt)
    if not content.strip() or content.startswith(("[OpenCode", "[DeepSeek")):
        content = _call_ollama(prompt)
    if not content.strip() or content.startswith("[Ollama"):
        content = _call_gemini_fast(prompt)
    if not content or not content.strip() or content.startswith("[Gemini"):
        raise RuntimeError(content or "Gemini devolvió una respuesta vacía.")
    return content


def agata_create(parameters, player=None, speak=None, report=None):
    request = dict(parameters)
    request.setdefault("type", "word")
    request.setdefault("palette", "elegant")
    if not request.get("topic", "").strip():
        raise ValueError("Indica el tema del documento.")
    request["title"] = request.get("title") or request["topic"][:60]
    if request["type"] not in ("word", "ppt", "both"):
        raise ValueError("Elige Word, PowerPoint o ambos.")
    if request["palette"] not in PALETTES:
        raise ValueError("Paletas disponibles: " + ", ".join(PALETTES))
    report = report or player.write_log
    services = {fmt: DocumentImages(request.get("image_mode", "web"), report)
                for fmt in ("word", "ppt")}
    from functools import partial
    designers = {"word": partial(_design_word, player=player, images=services["word"]),
                 "ppt": partial(_design_ppt, player=player, images=services["ppt"])}
    result = run_project(request, write_content, designers, report)
    missed = sum(service.missing for service in services.values())
    if missed:
        notice = f"Imágenes pendientes: {missed}. Revisa el registro de proveedores."
        report(notice)
        result += "\n" + notice
    return result


def list_palettes(parameters=None, player=None, speak=None):
    result = "Paletas de diseno disponibles:\n\n"
    for name, pal in PALETTES.items():
        result += f"[{name.upper()}]\n"
        result += f"  Primario:  {pal['primary']}\n"
        result += f"  Secundario: {pal['secondary']}\n"
        result += f"  Acento:    {pal['accent']}\n\n"
    return result
