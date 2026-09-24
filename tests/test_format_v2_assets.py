from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
from pathlib import Path

import pikepdf
import pytest

from workbook_studio import format_v2_assets as assets
from workbook_studio.format_v2_assets import (
    AssetDependencyError,
    AssetValidationError,
    validate_font,
    validate_title_pdf,
)


ROOT = Path(__file__).resolve().parents[1]


def _font_resource(pdf: pikepdf.Pdf, *, embedded: bool = True):
    if not embedded:
        return pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
        ))
    char_procs = pikepdf.Dictionary()
    char_procs[pikepdf.Name("/.notdef")] = pdf.make_stream(b"q Q")
    return pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Font,
        Subtype=pikepdf.Name.Type3,
        Name=pikepdf.Name.F1,
        FontBBox=pikepdf.Array([0, 0, 1, 1]),
        FontMatrix=pikepdf.Array([0.001, 0, 0, 0.001, 0, 0]),
        CharProcs=char_procs,
        Encoding=pikepdf.Dictionary(
            Type=pikepdf.Name.Encoding,
            Differences=pikepdf.Array([0, pikepdf.Name("/.notdef")]),
        ),
        FirstChar=0,
        LastChar=0,
        Widths=pikepdf.Array([0]),
        Resources=pikepdf.Dictionary(),
    ))


def _pdf_bytes(*, pages: int = 1, size=(432, 648), embedded: bool = True,
               crop=None, rotate: int = 0, action: bool = False,
               annotation: bool = False, javascript: bool = False,
               form: bool = False, external_stream: bool = False,
               attachment: bool = False, encryption=None) -> bytes:
    pdf = pikepdf.Pdf.new()
    for _ in range(pages):
        page = pdf.add_blank_page(page_size=size)
        fonts = pikepdf.Dictionary()
        fonts[pikepdf.Name.F1] = _font_resource(pdf, embedded=embedded)
        page.Resources = pikepdf.Dictionary(Font=fonts)
        if crop is not None:
            page.CropBox = pikepdf.Array(crop)
        if rotate:
            page.Rotate = rotate
        if annotation:
            page.Annots = pikepdf.Array([pdf.make_indirect(pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Text,
                Rect=pikepdf.Array([10, 10, 20, 20]),
                Contents=pikepdf.String("note"),
            ))])
        if external_stream:
            content = pdf.make_stream(b"")
            content[pikepdf.Name.F] = pikepdf.String("external-content.bin")
            page.Contents = content
    if action:
        pdf.Root.OpenAction = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Action,
            S=pikepdf.Name.URI,
            URI=pikepdf.String("https://example.invalid"),
        ))
    if javascript:
        pdf.Root.Names = pikepdf.Dictionary(
            JavaScript=pikepdf.Dictionary(Names=pikepdf.Array([
                pikepdf.String("startup"),
                pikepdf.Dictionary(S=pikepdf.Name.JavaScript,
                                   JS=pikepdf.String("app.alert('x')")),
            ])),
        )
    if form:
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array())
    if attachment:
        pdf.attachments["payload.txt"] = b"not permitted"
    output = io.BytesIO()
    pdf.save(output, encryption=encryption)
    return output.getvalue()


def _assert_code(code: str, call) -> None:
    with pytest.raises(AssetValidationError) as error:
        call()
    assert error.value.code == code


def test_title_pdf_accepts_bytes_and_strict_base64_with_safe_metadata():
    raw = _pdf_bytes()
    metadata = validate_title_pdf(raw, "6x9")
    assert metadata.sha256 == hashlib.sha256(raw).hexdigest()
    assert metadata.size_bytes == len(raw)
    assert metadata.page_count == 1
    assert metadata.trim_label == "6x9"
    assert metadata.width_points == 432
    assert metadata.height_points == 648
    assert metadata.font_names == ("F1",)
    assert metadata.crop_box_explicit is False

    encoded = "data:application/pdf;base64," + base64.b64encode(raw).decode("ascii")
    assert validate_title_pdf(encoded, "6x9") == metadata


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"pages": 2}, "page_count"),
        ({"size": (612, 792)}, "wrong_trim"),
        ({"crop": (0, 0, 420, 648)}, "wrong_crop_box"),
        ({"rotate": 90}, "rotation"),
        ({"embedded": False}, "unembedded_fonts"),
        ({"action": True}, "active_content"),
        ({"annotation": True}, "active_content"),
        ({"javascript": True}, "active_content"),
        ({"form": True}, "active_content"),
        ({"external_stream": True}, "active_content"),
        ({"attachment": True}, "active_content"),
    ],
)
def test_title_pdf_rejects_wrong_or_active_documents(kwargs, code):
    raw = _pdf_bytes(**kwargs)
    _assert_code(code, lambda: validate_title_pdf(raw, "6x9"))


def test_title_pdf_rejects_no_fonts_encryption_bad_base64_and_oversize():
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page(page_size=(432, 648))
    output = io.BytesIO()
    pdf.save(output)
    _assert_code("no_fonts", lambda: validate_title_pdf(output.getvalue(), "6x9"))

    protected = _pdf_bytes(encryption=pikepdf.Encryption(owner="owner-secret", user="user-secret", R=4))
    _assert_code("encrypted", lambda: validate_title_pdf(protected, "6x9"))
    _assert_code("invalid_base64", lambda: validate_title_pdf("%%%", "6x9"))
    _assert_code(
        "too_large",
        lambda: validate_title_pdf(b"%PDF-" + b"0" * assets.MAX_TITLE_PDF_BYTES, "6x9"),
    )


def test_font_rejects_unknown_signatures_collections_woff1_and_oversize():
    _assert_code("unsupported_font", lambda: validate_font(b"not a font"))
    _assert_code("font_collection", lambda: validate_font(b"ttcf" + b"0" * 16))
    _assert_code("unsupported_font", lambda: validate_font(b"wOFF" + b"0" * 16))
    _assert_code(
        "too_large",
        lambda: validate_font(b"\x00\x01\x00\x00" + b"0" * assets.MAX_FONT_BYTES),
    )


def test_font_is_strictly_parsed_or_reports_the_missing_dependency():
    raw = (ROOT / "assets" / "fonts" / "ComicNeue-Regular.ttf").read_bytes()
    if importlib.util.find_spec("fontTools") is None:
        with pytest.raises(AssetDependencyError) as error:
            validate_font(raw)
        assert error.value.dependency == "fonttools"
        assert "Strict font validation" in str(error.value)
        return

    metadata = validate_font(raw)
    assert metadata.sha256 == hashlib.sha256(raw).hexdigest()
    assert metadata.container == "ttf"
    assert metadata.family_name == "Comic Neue"
    assert metadata.postscript_name == "ComicNeue-Regular"
    assert metadata.glyph_count > 0
    assert metadata.units_per_em > 0
    assert metadata.embedding_permission in {"installable", "preview-and-print", "editable"}


def test_font_rejects_restricted_embedding_and_variable_fonts():
    pytest.importorskip("fontTools.ttLib")
    from fontTools.ttLib import TTFont, newTable

    raw = (ROOT / "assets" / "fonts" / "ComicNeue-Regular.ttf").read_bytes()

    restricted = TTFont(io.BytesIO(raw))
    restricted["OS/2"].fsType = 0x0002
    restricted_output = io.BytesIO()
    restricted.save(restricted_output)
    restricted.close()
    _assert_code("embedding_restricted", lambda: validate_font(restricted_output.getvalue()))

    variable = TTFont(io.BytesIO(raw))
    fvar = newTable("fvar")
    fvar.axes = []
    fvar.instances = []
    variable["fvar"] = fvar
    variable_output = io.BytesIO()
    variable.save(variable_output)
    variable.close()
    _assert_code("variable_font", lambda: validate_font(variable_output.getvalue()))


def test_font_base64_and_payload_type_boundaries():
    raw = (ROOT / "assets" / "fonts" / "ComicNeue-Bold.ttf").read_bytes()
    encoded = "data:font/ttf;base64," + base64.b64encode(raw).decode("ascii")
    if importlib.util.find_spec("fontTools") is None:
        with pytest.raises(AssetDependencyError):
            validate_font(encoded)
    else:
        assert validate_font(encoded).sha256 == hashlib.sha256(raw).hexdigest()
    with pytest.raises(TypeError, match="bytes or a base64 string"):
        validate_font(Path("font.ttf"))
