import asyncio
import re
from io import BytesIO

import httpx
from PIL import Image, ImageChops, ImageFilter, ImageOps

API_URL = "https://polza.ai/api/v1/media"
MODEL = "google/gemini-nano-banana-2.1"
RENDER_VERSION = "1k-outfit-proportions-v4"
IMAGE_LIMIT = 6 * 1024 * 1024
MAX_REFERENCES = 10
CANVAS_SIZE = (880, 1000)
SOURCE_DOMAINS = (
    "wbbasket.ru", "wb.ru", "wildberries.ru", "yandex.net", "yandex.ru",
    "yandex.com", "yandexcdn.com", "ozone.ru", "ozon.ru",
)
CATEGORIES = {
    "top": "upper-body garment",
    "outerwear": "outerwear garment",
    "bottom": "lower-body garment",
    "dress": "dress",
    "shoes": "shoes (show the pair if visible)",
    "accessory": "fashion accessory",
}


def image_url(value: str | None, domains: tuple[str, ...]) -> str | None:
    if not value:
        return None
    try:
        url = httpx.URL(value)
    except httpx.InvalidURL:
        return None
    if (url.scheme != "https" or url.userinfo or url.port not in (None, 443)
            or not any(url.host == domain or url.host.endswith(f".{domain}") for domain in domains)):
        return None
    return str(url.copy_with(fragment=None))


def reference_cells(count: int) -> list[tuple[int, int, int, int]]:
    columns = 1 if count == 1 else 2 if count <= 6 else 3
    rows = (count + columns - 1) // columns
    cells = []
    for row in range(rows):
        row_size = min(columns, count - row * columns)
        for column in range(row_size):
            cells.append((round(100 * column / row_size), round(100 * row / rows),
                          round(100 * (column + 1) / row_size), round(100 * (row + 1) / rows)))
    return cells


def previous_collage_cells(count: int) -> list[tuple[int, int, int, int]]:
    if count == 3:
        return [(0, 0, 57, 59), (57, 0, 100, 54), (17, 59, 83, 100)]
    if count == 2:
        return [(0, 0, 57, 78), (57, 22, 100, 100)]
    return reference_cells(count)


def collage_cells(categories: list[str]) -> list[tuple[int, int, int, int]]:
    """Place garments in wearing order, with layering and accessories at the side."""
    if len(categories) == 1:
        return [(4, 2, 96, 98)]
    if not any(category in CATEGORIES for category in categories):
        return reference_cells(len(categories))
    has_side = ("accessory" in categories or "" in categories
                or ("outerwear" in categories and "top" in categories))
    left, right = (3, 70) if has_side else (12, 88)
    has_lower = "bottom" in categories
    cells = []
    counts = {category: categories.count(category) for category in categories}
    occurrences: dict[str, int] = {}
    for category in categories:
        if category == "shoes":
            cell = (left, 84, right, 100)
        elif category == "bottom":
            cell = (left + 5, 37, right - 5, 84)
        elif category == "dress":
            cell = (left, 0, right, 84)
        elif category in {"accessory", ""}:
            cell = (72, 48, 100, 82)
        elif category == "outerwear" and "top" in categories:
            cell = (71, 2, 100, 46)
        else:
            cell = (left, 0, right, 37 if has_lower else 80)
        # Split repeated categories into separate click targets within their band.
        index = occurrences.get(category, 0)
        occurrences[category] = index + 1
        x1, y1, x2, y2 = cell
        width = (x2 - x1) / counts[category]
        cells.append((round(x1 + index * width), y1, round(x1 + (index + 1) * width), y2))
    return cells


def pixel_box(cell: tuple[int, int, int, int], size: tuple[int, int]) -> tuple[int, int, int, int]:
    left, top, right, bottom = cell
    width, height = size
    return round(left * width / 100), round(top * height / 100), round(right * width / 100), round(bottom * height / 100)


def render_collage(data: bytes, categories: list[str], previous_layout: bool = False,
                   cached_vertical: bool = False) -> bytes:
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as source:
            if source.width * source.height > 4_000_000 or min(source.size) < 128:
                raise ValueError("Invalid dimensions for a 1K product image")
            photo = ImageOps.exif_transpose(source).convert("RGBA")
    except Image.DecompressionBombError as error:
        raise ValueError("Invalid dimensions for a 1K product image") from error

    background = Image.new("RGB", photo.size, "white")
    background.paste(photo, mask=photo.getchannel("A"))
    source_cells = previous_collage_cells(len(categories)) if previous_layout else reference_cells(len(categories))
    if cached_vertical:
        source_cells = collage_cells(categories)
    products = []
    for source_cell in source_cells:
        product = background.crop(pixel_box(source_cell, background.size))
        mask = ImageChops.invert(product).convert("L").point(lambda value: 255 if value > 12 else 0)
        # Ignore thin divider lines the model occasionally adds around its cells.
        bounds = mask.filter(ImageFilter.MinFilter(7)).getbbox()
        if bounds is None or min(bounds[2] - bounds[0], bounds[3] - bounds[1]) < 20:
            raise ValueError("Polza did not return a visible product in every slot")
        margin = 12
        x1, y1, x2, y2 = bounds
        product = product.crop((max(0, x1 - margin), max(0, y1 - margin),
                                min(product.width, x2 + margin), min(product.height, y2 + margin)))
        products.append(product)

    cells = [pixel_box(cell, CANVAS_SIZE) for cell in collage_cells(categories)]
    # One common visual scale is anchored to the upper garment. Filling every
    # category's slot separately makes wide skirts dwarf a narrow blouse.
    anchors = []
    for product, category, (left, top, right, bottom) in zip(products, categories, cells, strict=True):
        if category == "top" or (category == "outerwear" and "top" not in categories):
            fitted = ImageOps.contain(product, (round((right - left) * .94), round((bottom - top) * .96)))
            anchors.append(fitted.width)
    common_width = min(anchors) if anchors else CANVAS_SIZE[0] * (.39 if "accessory" in categories else .48)
    width_ratios = {"top": 1., "outerwear": 1.05, "bottom": .9, "dress": 1., "shoes": .72, "accessory": .55}
    canvas = Image.new("RGB", CANVAS_SIZE, "white")
    for product, category, target_cell in zip(products, categories, cells, strict=True):
        left, top, right, bottom = target_cell
        width, height = right - left, bottom - top
        target_width = min(width * .94, common_width * width_ratios.get(category, .8))
        if len(categories) == 1:
            target_width = width * .94
        product = ImageOps.contain(product, (max(1, round(target_width)), round(height * .96)), Image.Resampling.LANCZOS)
        canvas.paste(product, (left + (width - product.width) // 2, top + (height - product.height) // 2))
    output = BytesIO()
    canvas.save(output, format="WEBP", quality=91, method=4)
    return output.getvalue()


class PolzaCollage:
    def __init__(self, client: httpx.AsyncClient, api_key: str):
        self.client = client
        self.headers = {"Authorization": f"Bearer {api_key}"}

    async def submit(self, references: list[dict[str, str]]) -> str:
        placements = "\n".join(
            f"Reference {number}: show its {CATEGORIES.get(ref['category'], 'main fashion product')} "
            f"inside the rectangle x={left}–{right}%, y={top}–{bottom}% (origin at the top left)."
            for number, (ref, (left, top, right, bottom)) in enumerate(
                zip(references, reference_cells(len(references)), strict=True), start=1
            )
        )
        prompt = (
            f"Create one portrait fashion contact sheet from these {len(references)} marketplace photo references. "
            "Extract only the specified product from each reference as a realistic, front-facing flat lay or "
            "ghost-mannequin packshot. Preserve the exact color, pattern, fabric, silhouette, construction and "
            "branding physically printed on each product. Remove people, body parts, props, other garments, "
            "original backgrounds, and promotional text or graphics. All products sit on one uniform pure "
            "white (#FFFFFF) background with no shadow or visual dividers. Each product must stay entirely "
            "inside its assigned rectangle, centered with at least 8% white padding on all four sides. "
            "Leave visibly empty white gutters between rectangles. Do not add any labels, borders, extra items "
            "or duplicates. Placement matters: each rectangle will be cropped separately from the result.\n"
            f"{placements}"
        )
        response = await self.client.post(API_URL, headers=self.headers, json={
            "model": MODEL,
            "async": True,
            "provider": {"allow_fallbacks": False},
            "input": {
                "prompt": prompt,
                "images": [{"type": "url", "data": ref["url"]} for ref in references],
                "image_resolution": "1K",
                "aspect_ratio": "4:5",
                "output_format": "jpeg",
            },
        })
        response.raise_for_status()
        media_id = response.json().get("id")
        if not isinstance(media_id, str) or not re.fullmatch(r"(?:gen|aig)_[a-zA-Z0-9_-]{1,120}", media_id):
            raise ValueError("Invalid Polza media ID")
        return media_id

    async def status(self, media_id: str) -> dict:
        response = await self.client.get(f"{API_URL}/{media_id}", headers=self.headers)
        response.raise_for_status()
        return response.json()

    async def download(self, report: dict, categories: list[str]) -> bytes:
        data = report.get("data")
        if isinstance(data, list):
            data = next(iter(data), None)
        value = data.get("url") if isinstance(data, dict) else None
        url = image_url(value, ("s3.polza.ai", "cdn.polza.ai")) if isinstance(value, str) else None
        if url is None:
            raise ValueError("Invalid Polza output URL")
        payload = bytearray()
        async with asyncio.timeout(30), self.client.stream("GET", url, follow_redirects=False) as response:
            response.raise_for_status()
            async for chunk in response.aiter_bytes(chunk_size=65536):
                if len(payload) + len(chunk) > IMAGE_LIMIT:
                    raise ValueError("Polza image exceeds download limit")
                payload.extend(chunk)
        return await asyncio.to_thread(render_collage, bytes(payload), categories)
