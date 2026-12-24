"""Reads a listing's HTML."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from fitapi.extraction.tables import RawTable, find_unit

MAX_TEXT = 20_000
MAX_IMAGES = 3
_CHART_IMAGE = re.compile(r"size|sizing|chart|measure|guide|dimension", re.I)
_GARMENTS: list[tuple[str, re.Pattern[str]]] = [
    ("dress", re.compile(r"\bdress\b", re.I)),
    ("hoodie", re.compile(r"\bhoodie|hooded|sweatshirt\b", re.I)),
    ("jacket", re.compile(r"\bjacket|coat|blazer\b", re.I)),
    ("trousers", re.compile(r"\btrousers|jeans|pants|shorts|leggings\b", re.I)),
    ("skirt", re.compile(r"\bskirt\b", re.I)),
    ("tshirt", re.compile(r"\bt-?\s?shirts?\b|\btees?\b|\blong[- ]sleeve top\b", re.I)),
    ("shirt", re.compile(r"\bshirt|blouse|polo\b", re.I)),
]
_FIBRES = (
    "cotton|polyester|elastane|spandex|lycra|viscose|rayon|modal|linen|wool|nylon|polyamide|acrylic|"
    "lyocell|tencel|bamboo|hemp|silk|cashmere"
)
_FIBRE = re.compile(rf"(\d{{1,3}}(?:\.\d+)?)\s*%\s*(?:[a-z\-]+\s+){{0,2}}?({_FIBRES})\b", re.I)
_STRETCH = re.compile(
    r"(\d{1,3})\s*%\s*(?:\d-way\s+)?stretch|stretch(?:es)?\s*(?:of|up to|:)?\s*(\d{1,3})\s*%", re.I
)


@dataclass
class PageData:
    title: str = ""
    text: str = ""
    garment_type: str | None = None
    fabric: dict[str, Any] = field(default_factory=dict)
    tables: list[RawTable] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    needs_javascript: bool = False


def garment_type_from(text: str) -> str | None:
    """The garment named earliest in the text, because titles end in extras ("tee with jeans")."""
    found = [(m.start(), i, name) for i, (name, p) in enumerate(_GARMENTS) if (m := p.search(text))]
    return min(found)[2] if found else None


def fabric_from(text: str) -> dict[str, Any]:
    composition: dict[str, float] = {}
    for percent, fibre in _FIBRE.findall(text):
        name = fibre.lower()
        # Stop at the first full list: later ones describe ribs, linings or other products.
        if name in composition or sum(composition.values()) + float(percent) > 100.5:
            break
        composition[name] = float(percent)
    stretch = _STRETCH.search(text)
    return {
        "composition": composition,
        "stretch_percent": float(stretch.group(1) or stretch.group(2)) if stretch else None,
    }


def _products(soup: BeautifulSoup) -> list[dict[str, Any]]:
    found = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            queue = [json.loads(script.string or "")]
        except ValueError:
            continue
        seen = 0
        while queue and seen < 500:
            seen += 1
            node = queue.pop()
            if isinstance(node, list):
                queue += node
            elif isinstance(node, dict):
                types = node.get("@type")
                if "Product" in (types if isinstance(types, list) else [types]) or types == "ProductGroup":
                    found.append(node)
                queue += [v for v in node.values() if isinstance(v, (dict, list))]
    return found


def _table_rows(table: Tag) -> list[list[str]]:
    return [
        [cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"])]
        for row in table.find_all("tr")
    ]


def _table_title(table: Tag) -> str:
    caption = table.find("caption")
    if caption:
        return caption.get_text(" ", strip=True)[:200]
    previous = table.find_previous(["h1", "h2", "h3", "h4", "h5", "p", "strong", "table"])
    if previous is None or previous.name in ("table", "h1"):
        return ""
    return previous.get_text(" ", strip=True)[:200]


def read_page(html: bytes, url: str) -> PageData:
    soup = BeautifulSoup(html, "html.parser")
    products = _products(soup)
    page = PageData()
    named = next((p["name"] for p in products if isinstance(p.get("name"), str)), None)
    heading = soup.find("h1")
    page.title = (
        named
        or (heading.get_text(" ", strip=True) if heading else "")
        or (soup.title.get_text(" ", strip=True) if soup.title else "")
    )[:300]
    described = " ".join(
        str(product.get(key) or "") for product in products for key in ("description", "material", "category")
    )
    scripts = len(soup.find_all("script"))

    for table in soup.find_all("table"):
        if table.find("table") is None:
            title = _table_title(table)
            page.tables.append(RawTable(_table_rows(table), title, "html", find_unit(title)))
    for image in soup.find_all("img"):
        source = image.get("src") or image.get("data-src")
        words = " ".join(str(image.get(name) or "") for name in ("src", "data-src", "alt", "class", "id"))
        if source and not str(source).startswith("data:") and _CHART_IMAGE.search(words):
            page.images.append(urljoin(url, str(source)))
    page.images = list(dict.fromkeys(page.images))[:MAX_IMAGES]

    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    visible = soup.get_text(" ", strip=True)
    page.text = f"{page.title}\n{described}\n{visible}"[:MAX_TEXT]
    page.garment_type = garment_type_from(page.title) or garment_type_from(described or visible[:1500])
    page.fabric = fabric_from(f"{described} {visible}")
    page.needs_javascript = not page.tables and len(visible) < 300 and scripts > 0
    return page
