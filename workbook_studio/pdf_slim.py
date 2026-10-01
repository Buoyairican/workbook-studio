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

import io
import math
import shutil
import zlib
from pathlib import Path

PRINT_DPI = 300          # what KDP asks for; never go below it
MIN_SAVING = 0.85        # resample only when it removes at least 15% of the pixels


def _multiply(m, n):
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + b * c2, a * b2 + b * d2, c * a2 + d * c2, c * b2 + d * d2,
            e * a2 + f * c2 + e2, e * b2 + f * d2 + f2)


def _measure(pdf) -> dict[tuple[int, int], tuple[float, float]]:
    """The largest printed size (points) of each image XObject, by object id."""
    import pikepdf

    sizes: dict[tuple[int, int], tuple[float, float]] = {}
    seen_forms: set[tuple[tuple[int, int], tuple]] = set()

    def walk(content, resources, matrix):
        xobjects = resources.get("/XObject", {}) if resources is not None else {}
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
                    key = target.objgen
                    old = sizes.get(key, (0.0, 0.0))
                    sizes[key] = (max(old[0], width), max(old[1], height))
                elif subtype == "/Form":
                    form_matrix = tuple(float(value) for value in
                                        target.get("/Matrix", [1, 0, 0, 1, 0, 0]))
                    inner = _multiply(form_matrix, ctm)
                    marker = (target.objgen, tuple(round(value, 3) for value in inner))
                    if marker in seen_forms:
                        continue
                    seen_forms.add(marker)
                    walk(target, target.get("/Resources"), inner)

    for page in pdf.pages:
        walk(page, page.obj.get("/Resources"), (1, 0, 0, 1, 0, 0))
    return sizes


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
    from PIL import Image  # noqa: F401  (Pillow must be present)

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


def _resample(image, width: int, height: int) -> bool:
    """Replace an image (and its soft mask) with a smaller one, only if the file shrinks."""
    import pikepdf
    from PIL import Image

    streams = [image]
    mask = image.get("/SMask")
    if mask is not None:
        streams.append(mask)
    replacements = []
    for stream in streams:
        parts = _stream_parts(stream)
        if parts is None:
            return False
        mode, source_w, source_h, pixels = parts
        smaller = Image.frombytes(mode, (source_w, source_h), pixels).resize(
            (width, height), Image.Resampling.LANCZOS).tobytes()
        replacements.append((stream, _predicted(smaller, width, height, len(mode)), len(mode)))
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
    try:
        import pikepdf

        with pikepdf.open(path) as pdf:
            sizes = _measure(pdf)
            changed = 0
            for obj in pdf.objects:
                if not isinstance(obj, pikepdf.Stream) or obj.get("/Subtype") != "/Image":
                    continue
                printed = sizes.get(obj.objgen)
                if not printed or "/Width" not in obj:
                    continue                 # not measured (pattern, mask): left as it is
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
            slimmer = path.with_name(path.stem + ".slim.pdf")
            pdf.save(slimmer, compress_streams=True,
                     object_stream_mode=pikepdf.ObjectStreamMode.generate)
        after = slimmer.stat().st_size
        if after < before:
            shutil.move(str(slimmer), str(path))
            report.update(after=after, pictures=changed)
        else:
            slimmer.unlink(missing_ok=True)
    except Exception as exc:                 # never block a book over a smaller file
        path.with_name(path.stem + ".slim.pdf").unlink(missing_ok=True)
        report["error"] = str(exc)
    return report


def install() -> None:
    """Slim every Book Format PDF right after it is printed (once per process).

    Only the Studio runtimes' copy of the export module is wrapped; the
    original engine's own builds are untouched.
    """
    import types

    from kidsbook import export as original

    from . import structured_runtime

    if getattr(structured_runtime.pdf_export, "_studio_slim", False):
        return
    proxy = types.ModuleType("kidsbook.export")
    proxy.__dict__.update(original.__dict__)

    def export_pdf(page, document, output, *args, **kwargs):
        result = original.export_pdf(page, document, output, *args, **kwargs)
        slim(Path(output))
        return result

    proxy.export_pdf = export_pdf
    proxy._studio_slim = True
    structured_runtime.pdf_export = proxy
