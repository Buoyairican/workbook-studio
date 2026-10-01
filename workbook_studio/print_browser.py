"""Keep big picture books from crashing the hidden print browser.

A book's HTML embeds every picture as a base64 ``data:`` URL, once per use.
An 80-page book with a few dozen large pictures becomes hundreds of MB, and
the hidden Chrome dies while loading it ("Target page, context or browser has
been closed").

This wraps the print browser so each distinct picture is sent to Chrome once,
through a local address Studio answers itself, and the page receives only
small HTML.  Chrome draws exactly the same bytes, so the PDF looks the same;
the saved book.html still holds the original markup.  The book runtimes keep
their pinned source: only the browser they are handed changes.
"""
from __future__ import annotations

import base64
import hashlib
import re
from contextlib import contextmanager

HOST = "https://studio-pictures.invalid"
# src= on HTML images, href= on pictures placed on a dot grid (SVG <image>).
_DATA_IMAGE = re.compile(
    r'(src|href)="data:(image/(?:png|jpeg|gif|webp|svg\+xml));base64,([A-Za-z0-9+/=]+)"')
_MIN_BYTES = 2048          # small images are cheaper to leave inline


class _Page:
    """The browser page, but set_content sends pictures once by address."""

    def __init__(self, page):
        self._page = page
        self._assets: dict[str, tuple[str, bytes]] = {}
        self._routed = callable(getattr(page, "route", None))
        if self._routed:
            page.route(f"{HOST}/**", self._serve)

    def _serve(self, route):
        name = route.request.url.rsplit("/", 1)[-1]
        asset = self._assets.get(name)
        if asset is None:
            route.fulfill(status=404, body=b"")
        else:
            route.fulfill(status=200, body=asset[1], content_type=asset[0],
                          headers={"Access-Control-Allow-Origin": "*",
                                   "Cache-Control": "max-age=3600"})

    def _slim(self, html: str) -> str:
        cache: dict[str, str] = {}

        def swap(match):
            encoded = match.group(3)
            if len(encoded) < _MIN_BYTES:
                return match.group(0)
            address = cache.get(encoded)
            if address is None:
                media = match.group(2)
                data = base64.b64decode(encoded)
                name = hashlib.sha256(data).hexdigest()[:32] + "." + media.split("/")[1].split("+")[0]
                self._assets[name] = (media, data)
                address = cache[encoded] = f"{HOST}/{name}"
            return f'{match.group(1)}="{address}"'

        return _DATA_IMAGE.sub(swap, html)

    def set_content(self, html, *args, **kwargs):
        if self._routed and isinstance(html, str) and "data:image/" in html:
            html = self._slim(html)
        return self._page.set_content(html, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._page, name)


def _wrap(original):
    @contextmanager
    def browser(*args, **kwargs):
        with original(*args, **kwargs) as page:
            yield _Page(page)

    browser._studio_slim = True
    return browser


def install() -> None:
    """Hand every book runtime and format proof the slimmer print browser (once per process)."""
    import importlib

    for name in ("workbook_studio.format_v2_runtime",
                 "workbook_studio.structured_runtime", "workbook_studio.format_v2_fit",
                 "workbook_studio.format_v2_catalog", "workbook_studio.guided_catalog"):
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue
        current = getattr(module, "browser", None)
        if current is not None and not getattr(current, "_studio_slim", False):
            module.browser = _wrap(current)
