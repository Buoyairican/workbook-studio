"""Big picture books reach the print browser as small HTML."""
from __future__ import annotations

import base64
import io

from PIL import Image

from workbook_studio import print_browser


def _png(size=400):
    import random

    rng = random.Random(1)
    image = Image.new("RGB", (size, size))
    image.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256))
                   for _ in range(size * size)])
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def test_pictures_are_sent_once_and_still_draw():
    from workbook_studio import format_v2_runtime as fit

    print_browser.install()
    picture = _png()
    tag = f'<img id="p{{n}}" src="data:image/png;base64,{picture}" style="width:50px">'
    html = "<html><body>" + "".join(tag.replace("{n}", str(n)) for n in range(200)) + "</body></html>"
    with fit.browser() as page:
        assert isinstance(page, print_browser._Page)
        slim = page._slim(html)
        assert len(slim) < len(html) / 20 and len(page._assets) == 1
        page.set_content(html, wait_until="load")
        widths = page.evaluate("() => [...document.images].map(i => i.naturalWidth)")
    assert widths == [400] * 200


def test_install_is_idempotent_and_reaches_the_book_runtimes():
    from workbook_studio import format_v2_runtime, structured_runtime

    print_browser.install()
    print_browser.install()
    assert format_v2_runtime.browser._studio_slim and structured_runtime.browser._studio_slim
    first = format_v2_runtime.browser
    print_browser.install()
    assert format_v2_runtime.browser is first
