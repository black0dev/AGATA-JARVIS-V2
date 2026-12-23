"""Image sources for Office documents. Never log URLs containing API keys."""
import hashlib
import html
import json
import os
import re
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

import requests
from PIL import Image

HEADERS = {"User-Agent": "AgataJarvis/3.0 (https://github.com/black0dev/AGATA-JARVIS-V2)"}
LIMIT = 10_000_000


def search(url, params, headers=None):
    response = requests.get(url, params=params, headers=headers or HEADERS, timeout=8)
    response.raise_for_status()
    return response.json()


def commons(query):
    data = search("https://commons.wikimedia.org/w/api.php", dict(
        action="query", generator="search", gsrsearch=query + " filetype:bitmap",
        gsrnamespace=6, gsrlimit=3, prop="imageinfo", iiprop="url|extmetadata",
        iiurlwidth=960, format="json"))
    if "error" in data:
        raise ValueError(data["error"]["code"])
    pages = data.get("query", {}).get("pages", {}).values()
    for page in sorted(pages, key=lambda p: p.get("index", 0)):
        info = page["imageinfo"][0]
        meta = info.get("extmetadata", {})
        license_name = meta.get("LicenseShortName", {}).get("value", "")
        if not license_name.startswith(("CC BY", "CC0", "Public domain")):
            continue
        artist = html.unescape(re.sub("<[^>]*>", "", meta.get("Artist", {}).get("value", "")))
        credit = f"{page['title']} · {artist.strip()} · {license_name} · {info['descriptionurl']}"
        yield info.get("thumburl", info["url"]), credit


def pexels(query):
    data = search("https://api.pexels.com/v1/search", dict(query=query, per_page=4),
                  {"Authorization": os.environ["PEXELS_API_KEY"]})
    for photo in data["photos"]:
        yield photo["src"]["large"], f"Pexels · {photo['photographer']} · {photo['url']}"


def pixabay(query):
    data = search("https://pixabay.com/api/", dict(key=os.environ["PIXABAY_API_KEY"],
                  q=query[:100], safesearch="true", per_page=4))
    for photo in data["hits"]:
        yield photo["webformatURL"], f"Pixabay · {photo['user']} · {photo['pageURL']}"


def gemini(query):
    from google import genai
    from core.config import get_api_key
    with genai.Client(api_key=get_api_key()) as client:
        response = client.models.generate_content(
            model=os.getenv("AGATA_IMAGE_MODEL", "gemini-3.1-flash-image"),
            contents="Create one original educational illustration without text: " + query,
            config={"response_modalities": ["IMAGE"]})
        for part in response.parts or []:
            if part.inline_data and part.inline_data.data:
                yield part.inline_data.data, "Ilustración generada por Gemini"
                return


def download(url):
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in {
        "thumb.wikimedia.org", "upload.wikimedia.org", "images.pexels.com", "pixabay.com", "cdn.pixabay.com"
    }:
        raise ValueError("Origen no admitido")
    with requests.get(url, headers=HEADERS, timeout=8, stream=True, allow_redirects=False) as response:
        response.raise_for_status()
        return response.raw.read(LIMIT + 1, decode_content=True)


def office_bytes(data):
    # python-docx identifies JPEG by JFIF/Exif at byte 6. Preserve the image stream.
    if data.startswith(b"\xff\xd8") and data[6:10] not in (b"JFIF", b"Exif"):
        jfif = bytes.fromhex("ffe000104a46494600010100000100010000")
        return data[:2] + jfif + data[2:]
    return data


def validate(data):
    if len(data) > LIMIT:
        raise ValueError("Imagen demasiado grande")
    with Image.open(BytesIO(data), formats=["PNG", "JPEG"]) as image:
        if image.width * image.height > 20000000:
            raise ValueError("Demasiados píxeles")
        image.load()
        return ".png" if image.format == "PNG" else ".jpg"


class DocumentImages:
    def __init__(self, mode, report, cache=None):
        if mode not in ("web", "ai", "both", "none"):
            raise ValueError("Imágenes: web, ai, both o none")
        self.mode = mode
        self.report = report
        self.cache = cache or Path.home() / ".cache" / "agata" / "images"
        self.credits = {}
        self.missing = 0
        self.warned = set()

    def warn(self, text):
        if text not in self.warned:
            self.report(text)
            self.warned.add(text)

    def __call__(self, query):
        if self.mode == "none":
            return None
        query = " ".join(query.split())[:160]
        sources = [] if self.mode == "ai" else [commons, pexels, pixabay]
        if self.mode in ("both", "ai"):
            sources.append(gemini)
        for source in sources:
            name = source.__name__
            key = hashlib.sha256(f"{name}:{query.casefold()}".encode()).hexdigest()
            record = self.cache / (key + ".json")
            if record.is_file():
                try:
                    meta = json.loads(record.read_text())
                    path = self.cache / (key + meta["suffix"])
                    if meta["suffix"] not in (".jpg", ".png"):
                        continue
                    original = path.read_bytes()
                    data = office_bytes(original)
                    if validate(data):
                        if data != original:
                            path.write_bytes(data)
                        self.credits[str(path)] = meta["credit"]
                        self.report(f"Imagen en caché: {name}")
                        return str(path)
                except (OSError, ValueError, KeyError, TypeError):
                    pass
        for source in sources:
            name = source.__name__
            if name in ("pexels", "pixabay") and not os.getenv(name.upper() + "_API_KEY"):
                self.warn(f"{name}: falta {name.upper()}_API_KEY")
                continue
            try:
                for candidate, credit in source(query):
                    try:
                        data = candidate if isinstance(candidate, bytes) else download(candidate)
                        data = office_bytes(data)
                        suffix = validate(data)
                    except (OSError, ValueError, Image.DecompressionBombError):
                        continue
                    self.cache.mkdir(parents=True, exist_ok=True)
                    key = hashlib.sha256(f"{name}:{query.casefold()}".encode()).hexdigest()
                    path = self.cache / (key + suffix)
                    path.write_bytes(data)
                    path.with_suffix(".json").write_text(json.dumps(dict(suffix=suffix, credit=credit)))
                    self.credits[str(path)] = credit
                    self.report(f"Imagen obtenida: {name}")
                    return str(path)
            except Exception as exc:
                if name == "commons" and str(exc) == "cirrussearch-too-busy-error":
                    self.warn("Wikimedia está saturada. Probando otras fuentes.")
                else:
                    self.warn(f"{name}: {type(exc).__name__} {getattr(exc, 'code', '')}")
        self.missing += 1
        self.report("Sin imagen disponible: " + query)
        return None
