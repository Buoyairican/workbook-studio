"""Make the print PDF smaller without making it look any different in print.

Studio pictures are stored at 1024 x 1024 pixels, but a picture on a
workbook page prints one or two inches wide.  A printer (and Amazon KDP)
uses 300 pixels per inch, so most of those pixels can never be printed; they
only make the file big (an 80-page book with 34 pictures reached 18 MB).

``slim`` measures how large each picture is drawn on every page and keeps
exactly enough pixels for 300 per inch at its largest use, never fewer and
never more than it had.  Pictures drawn small everywhere shrink; a picture
drawn large keeps its detail.  Then the file's streams are compressed and
anything unused is dropped.  Text, fonts, lines and page sizes are untouched.

It runs on the fresh PDF before Studio's print checks, so the slim file is
the one that is checked (page size, fonts, margins) and published.  If
anything goes wrong, or the result is not smaller, the original file stays.
"""
from __future__ import annotations

import math
import os
import zlib
from pathlib import Path

PRINT_DPI = 300          # what KDP asks for; never go below it
MIN_SAVING = 0.85        # resample only when it removes at least 15% of the pixels


def _multiply(m, n):
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + b * c2, a * b2 + b * d2, c * a2 + d * c2, c * b2 + d * d2,
            e * a2 + f * c2 + e2, e * b2 + f * d2 + f2)


def _images_in(resources, found: set, depth: int = 0) -> None:
    """Every image reachable from a resources dictionary (through forms and patterns)."""
    import pikepdf

    if not isinstance(resources, pikepdf.Dictionary) or depth > 24:
        return
    for group in ("/XObject", "/Pattern"):
        entries = resources.get(group)
        if not isinstance(entries, pikepdf.Dictionary):
            continue
        for _, item in entries.items():
            if isinstance(item, pikepdf.Stream) and item.get("/Subtype") == "/Image":
                found.add(item.objgen)
            elif isinstance(item, (pikepdf.Stream, pikepdf.Dictionary)):
                _images_in(item.get("/Resources"), found, depth + 1)


def _measure(pdf) -> tuple[dict[tuple[int, int], tuple[float, float]], set]:
    """The largest printed size (points) of each image, and images not to touch.

    Only images drawn straight from page content (or forms inside it) are
    measured.  An image also used by a pattern (a repeating background) or by
    a link's or note's own drawing is printed at a size not measured here, so
    it is left exactly as it is.
    """
    import pikepdf

    sizes: dict[tuple[int, int], tuple[float, float]] = {}
    untouchable: set = set()
    seen_forms: set = set()

    def walk(content, resources, matrix, depth=0):
        if depth > 24:
            return
        xobjects = resources.get("/XObject", {}) if isinstance(resources, pikepdf.Dictionary) else {}
        if isinstance(resources, pikepdf.Dictionary):
            _images_in(pikepdf.Dictionary(Pattern=resources.get("/Pattern", pikepdf.Dictionary())),
                       untouchable)
        stack, ctm = [], matrix
        for operands, operator in pikepdf.parse_content_stream(content):
            name = str(operator)
            if name == "q":
                stack.append(ctm)
            elif name == "Q":
                ctm = stack.pop() if stack else matrix
            elif name == "cm" and len(operands) == 6:
                ctm = _multiply(tuple(float(value) for value in operands), ctm)
            elif name == "Do" and operands:
                target = xobjects.get(str(operands[0])) if xobjects else None
                if target is None:
                    continue
                subtype = target.get("/Subtype")
                if subtype == "/Image":
                    width = math.hypot(ctm[0], ctm[1])
                    height = math.hypot(ctm[2], ctm[3])
                    old = sizes.get(target.objgen, (0.0, 0.0))
                    sizes[target.objgen] = (max(old[0], width), max(old[1], height))
                elif subtype == "/Form":
                    form_matrix = tuple(float(value) for value in
                                        target.get("/Matrix", [1, 0, 0, 1, 0, 0]))
                    inner = _multiply(form_matrix, ctm)
                    # The size of what a form draws depends only on its scale, not position.
                    marker = (target.objgen, tuple(round(value, 4) for value in inner[:4]))
                    if marker in seen_forms:
                        continue
                    seen_forms.add(marker)
                    # A form without its own resources uses its parent's.
                    walk(target, target.get("/Resources", resources), inner, depth + 1)

    for page in pdf.pages:
        walk(page, page.obj.get("/Resources"), (1, 0, 0, 1, 0, 0))
        for annotation in page.obj.get("/Annots", []) or []:
            appearances = annotation.get("/AP") if isinstance(annotation, pikepdf.Dictionary) else None
            if isinstance(appearances, pikepdf.Dictionary):
                for _, look in appearances.items():
                    looks = look.values() if isinstance(look, pikepdf.Dictionary) and \
                        not isinstance(look, pikepdf.Stream) else [look]
                    for stream in looks:
                        if isinstance(stream, pikepdf.Stream):
                            _images_in(stream.get("/Resources"), untouchable)
    return sizes, untouchable


def _mode(space) -> str | None:
    """The PIL mode of an 8-bit colour space we can resample (the space itself is kept)."""
    import pikepdf

    if space is None:
        return None
    if isinstance(space, pikepdf.Name):
        return {"/DeviceRGB": "RGB", "/DeviceGray": "L"}.get(str(space))
    if (isinstance(space, pikepdf.Array) and len(space) == 2
            and str(space[0]) == "/ICCBased" and isinstance(space[1], pikepdf.Stream)):
        return {3: "RGB", 1: "L"}.get(int(space[1].get("/N", 0)))
    return None


def _predicted(pixels: bytes, width: int, height: int, colors: int) -> bytes:
    """Flate data with the PNG "Up" predictor on every row: smaller for drawn pictures."""
    import numpy

    rows = numpy.frombuffer(pixels, dtype=numpy.uint8).reshape(height, width * colors)
    up = numpy.empty_like(rows)
    up[0] = rows[0]
    up[1:] = rows[1:] - rows[:-1]                       # wraps modulo 256, as PNG does
    tagged = numpy.hstack([numpy.full((height, 1), 2, dtype=numpy.uint8), up])
    return zlib.compress(tagged.tobytes(), 9)


def _stream_parts(stream) -> tuple[str, int, int, bytes] | None:
    """(mode, width, height, pixels) of an 8-bit Flate image we can resample."""
    import pikepdf

    if stream.get("/BitsPerComponent") != 8 or "/Decode" in stream or "/Matte" in stream:
        return None
    if stream.get("/Filter") not in (pikepdf.Name.FlateDecode, None):
        return None
    mode = _mode(stream.get("/ColorSpace"))
    if mode is None:
        return None
    width, height = int(stream.Width), int(stream.Height)
    pixels = stream.read_bytes()
    if len(pixels) != width * height * len(mode):
        return None
    return mode, width, height, pixels


def _blur(values, radius: int):
    """A soft blur (three box blurs, close to a Gaussian) of a 2-D float array."""
    import numpy

    size = 2 * radius + 1
    result = values
    for _ in range(3):
        for _axis in range(2):
            padded = numpy.pad(result, ((radius + 1, radius), (0, 0)), mode="edge")
            total = numpy.cumsum(padded, axis=0, dtype=numpy.float32)
            result = ((total[size:] - total[:-size]) / size).T     # next pass: other axis
    return result


def _clean_hidden_colours(picture, alpha, mode: str):
    """Give fully see-through pixels the colour of the nearest visible edge.

    Chrome leaves leftover colours (black, red, pink) under fully transparent
    pixels.  Resampling would blend them into the picture's soft edges, so
    first each hidden pixel takes the colour around it ("alpha bleeding").
    Visible pixels are not changed, and the hidden ones stay invisible.  The
    surrounding colour is worked out on a quarter-size copy: it only has to
    be close, and that is 16 times less work.
    """
    import numpy
    from PIL import Image

    a = numpy.asarray(alpha, dtype=numpy.float32)
    hidden = a == 0
    if not hidden.any() or hidden.all():
        return picture
    height, width = a.shape
    step = max(1, min(height, width) // 256)
    rows, cols = height // step, width // step

    def shrink(values):
        return values[:rows * step, :cols * step].reshape(rows, step, cols, step).mean(axis=(1, 3))

    def grow(values):
        full = numpy.repeat(numpy.repeat(values, step, axis=0), step, axis=1)
        return numpy.pad(full, ((0, height - full.shape[0]), (0, width - full.shape[1])),
                         mode="edge")

    weight = _blur(shrink(a), 3)
    near = grow(weight) > 1e-3
    channels = picture.split() if mode == "RGB" else (picture,)
    cleaned = []
    for band in channels:
        channel = numpy.asarray(band, dtype=numpy.float32)
        around = grow(_blur(shrink(channel * a), 3) / numpy.maximum(weight, 1e-6))
        result = channel.copy()
        result[hidden & near] = around[hidden & near]
        result[hidden & ~near] = 255           # far from any edge: never blended
        cleaned.append(Image.fromarray(numpy.clip(numpy.rint(result), 0, 255).astype(numpy.uint8)))
    return Image.merge(mode, cleaned) if mode == "RGB" else cleaned[0]


def _resample(image, width: int, height: int) -> bool:
    """Replace an image (and its soft mask) with a smaller one, only if the file shrinks.

    Colour and transparency are resampled separately (resampling them
    premultiplied makes faint dark ripples at soft edges), after the hidden
    pixels' leftover colours are replaced by their edge colour.
    """
    import pikepdf
    from PIL import Image

    parts = _stream_parts(image)
    if parts is None:
        return False
    mode, source_w, source_h, pixels = parts
    picture = Image.frombytes(mode, (source_w, source_h), pixels)
    mask = image.get("/SMask")
    alpha = None
    if mask is not None:
        mask_parts = _stream_parts(mask)
        if mask_parts is None or mask_parts[0] != "L" or mask_parts[1:3] != (source_w, source_h):
            return False
        alpha = Image.frombytes("L", (source_w, source_h), mask_parts[3])
        picture = _clean_hidden_colours(picture, alpha, mode)
        new_alpha = alpha.resize((width, height), Image.Resampling.LANCZOS)
    colour = picture.resize((width, height), Image.Resampling.LANCZOS)
    replacements = [(image, _predicted(colour.tobytes(), width, height, len(mode)), len(mode))]
    if alpha is not None:
        replacements.append((mask, _predicted(new_alpha.tobytes(), width, height, 1), 1))
    streams = [stream for stream, _, _ in replacements]
    if sum(len(data) for _, data, _ in replacements) >= sum(
            len(stream.read_raw_bytes()) for stream in streams):
        return False
    for stream, data, colors in replacements:
        stream.write(data, filter=pikepdf.Name.FlateDecode,
                     decode_parms=pikepdf.Dictionary(Predictor=15, Colors=colors,
                                                     BitsPerComponent=8, Columns=width))
        stream.Width, stream.Height = width, height
    return True


def slim(path: Path) -> dict:
    """Shrink ``path`` in place when that keeps every picture at 300 per inch or more.

    Returns {"before", "after", "pictures"}; "after" equals "before" when the
    original was kept.
    """
    path = Path(path)
    before = path.stat().st_size
    report = {"before": before, "after": before, "pictures": 0}
    slimmer = path.with_name(path.stem + ".slim.pdf")
    try:
        import pikepdf

        with pikepdf.open(path) as pdf:
            sizes, untouchable = _measure(pdf)
            changed = 0
            for obj in pdf.objects:
                if not isinstance(obj, pikepdf.Stream) or obj.get("/Subtype") != "/Image":
                    continue
                printed = sizes.get(obj.objgen)
                if not printed or obj.objgen in untouchable or "/Width" not in obj:
                    continue                 # not measured (pattern, mask, link): left as it is
                width, height = int(obj.Width), int(obj.Height)
                needed_w = max(1, math.ceil(printed[0] / 72 * PRINT_DPI))
                needed_h = max(1, math.ceil(printed[1] / 72 * PRINT_DPI))
                scale = max(needed_w / width, needed_h / height)
                if scale >= 1 or scale * scale > MIN_SAVING:
                    continue
                new_w = max(1, math.ceil(width * scale))
                new_h = max(1, math.ceil(height * scale))
                if _resample(obj, new_w, new_h):
                    changed += 1
            pdf.remove_unreferenced_resources()
            # Same structure as Chrome's PDF (no object streams), so the PDF
            # version stays what the printer already accepts.
            pdf.save(slimmer, compress_streams=True,
                     object_stream_mode=pikepdf.ObjectStreamMode.preserve)
        after = slimmer.stat().st_size
        if after < before:
            os.replace(slimmer, path)          # replaces the original, on Windows too
            report.update(after=after, pictures=changed)
        else:
            slimmer.unlink(missing_ok=True)
    except Exception as exc:                 # never block a book over a smaller file
        try:
            slimmer.unlink(missing_ok=True)
        except OSError:
            pass                             # a locked leftover is harmless
        report["error"] = str(exc)
    return report


# The modules that print books.  Format proofs (format_v2_catalog,
# guided_catalog) and the original engine's builds are left as they are.
_BOOK_BUILDERS = ("workbook_studio.structured_runtime", "workbook_studio.format_v2_runtime")


def install() -> None:
    """Slim every book PDF right after Chrome prints it (once per process).

    Both book builders are handed one wrapped copy of the export module, so
    the original engine and the format proofs keep the module untouched.
    """
    import importlib
    import types

    from kidsbook import export as original

    proxy = types.ModuleType("kidsbook.export")
    proxy.__dict__.update(original.__dict__)

    def export_pdf(page, document, output, *args, **kwargs):
        result = original.export_pdf(page, document, output, *args, **kwargs)
        slim(Path(output))
        return result

    proxy.export_pdf = export_pdf
    proxy._studio_slim = True
    for name in _BOOK_BUILDERS:
        module = importlib.import_module(name)
        if not getattr(module.pdf_export, "_studio_slim", False):
            module.pdf_export = proxy
