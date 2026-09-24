"""Stage 2 design system: age-band tokens, Studio block shells, benchmark."""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

from workbook_studio import format_v2_layout as layout
from workbook_studio.block_packages import (
    FONT_SIZE_POINTS, BlockPackageValidationError, block_package_capabilities,
    validate_block_package,
)
from workbook_studio.format_v2_design import AGE_BANDS, tokens
from workbook_studio.format_v2_schema import FormatV2ValidationError
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.models import StudioError

import test_format_v2_layout_revision as rev2
import test_format_v2_runtime as base

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import benchmark_formats  # noqa: E402


def test_band_7_9_on_6x9_reproduces_the_published_token_sizes():
    sizes = tokens("7-9", "6x9")
    assert sizes.fonts == {role: float(points) for role, points in FONT_SIZE_POINTS.items()}
    assert (sizes.line_min, sizes.line_pitch, sizes.cell, sizes.area) == (22, 40, 28, 36)


@pytest.mark.parametrize("trim", ["6x9", "8.5x11"])
def test_type_shrinks_as_readers_get_older_and_grows_on_large_pages(trim):
    bodies = [tokens(band, trim).fonts["body"] for band in AGE_BANDS]
    assert bodies == sorted(bodies, reverse=True)
    for band in AGE_BANDS:
        assert tokens(band, "8.5x11").fonts["body"] >= tokens(band, "6x9").fonts["body"]
    # Bigger type for young readers takes more of the page for the title band.
    assert (layout.header_band_in(trim, 2, "4-6") > layout.header_band_in(trim, 2, "12-14"))


def test_schema_accepts_age_band_and_block_style_only_with_revision_2():
    payload = rev2.revision_2_payload()
    payload["page_model"]["age_band"] = "12-14"
    payload["theme"]["block_style"] = "outline"
    assert base.validated_format(payload).manifest()["page_model"]["age_band"] == "12-14"
    for mutate in (
        lambda item: item["page_model"].update(age_band="3-4"),
        lambda item: item["page_model"].pop("layout_revision"),
        lambda item: item["theme"].update(block_style="shadow"),
        lambda item: item["theme"].update(block_style=["card"]),
    ):
        broken = copy.deepcopy(payload)
        mutate(broken)
        with pytest.raises(FormatV2ValidationError):
            base.validated_format(broken)


def shell_package(**changes) -> dict:
    payload = base.package_payload("shell-test", "one_third", 10)
    payload["assets"]["icons"] = [{"id": "apple", "version": 4}]
    payload["shell"] = {"instruction": "instruction", "icon": "apple"}
    payload["layout"]["children"] = [
        {"type": "writing_lines", "count": 2, "line_style": "solid"}]
    payload.update(changes)
    return payload


def test_shell_is_optional_and_checked_against_schema_and_icons():
    package = validate_block_package(shell_package(), available_icons={("apple", 4)},
                                     available_fonts=set())
    assert package.manifest()["shell"]["icon"] == "apple"
    assert "shell" in block_package_capabilities()
    for shell in ({"instruction": "missing"}, {"instruction": "instruction", "icon": "pear"},
                  {"icon": "apple"}, {"instruction": "instruction", "color": "red"}):
        with pytest.raises(BlockPackageValidationError, match="shell"):
            validate_block_package(shell_package(shell=shell), available_icons={("apple", 4)},
                                   available_fonts=set())


def test_shell_renders_a_studio_heading_bar_and_still_prints_in_revision_1():
    package = validate_block_package(shell_package(), available_icons={("apple", 4)},
                                     available_fonts=set())
    content = {"instruction": "Write <two> words."}
    current = package.render(content, lambda _icon: "<svg></svg>", layout_revision=2)
    assert '<div class="fv2-shell"><div class="fv2-shell-head">' in current
    assert '<p class="fv2-shell-instruction">Write &lt;two&gt; words.</p>' in current
    assert 'class="fv2-shell-icon"' in current
    legacy = package.render(content, lambda _icon: "<svg></svg>", layout_revision=1)
    assert "fv2-shell" not in legacy and "Write &lt;two&gt; words." in legacy
    contract = package.to_block_definition(lambda _icon: "", layout_revision=2).prompt_contract
    assert "printed as this block's heading" in contract


def test_runtime_applies_the_formats_band_and_block_style():
    payload = rev2.revision_2_payload()
    payload["page_model"]["age_band"] = "4-6"
    payload["theme"]["block_style"] = "plain"
    book = base.runtime(payload)
    plan = rev2.titled_plan()
    document = book._html(base.meta(), plan, rev2.INTRO,
                          base.content_for(plan["pages"])["pages"])
    assert '<body class="fv2-r2 fv2-style-plain">' in document
    assert "--fv2-font-body:16pt" in document
    assert "--fv2-accent-soft:#" in document


class _Manager(GuidedManager):
    def __init__(self):
        self.implementation_sha256 = "a" * 64


def test_format_is_refused_when_a_block_was_proved_too_full_for_its_readers():
    manager = _Manager()
    record = {"label": "Word Sort", "sha256": "b" * 64, "proof": {
        "implementation_sha256": "a" * 64, "report": {"age_bands": ["10-11", "12-14"]}}}
    inventory = {"available_blocks": {("word-sort", 1): {"record": record}}}
    spec = {"page_model": {"layout_revision": 2, "age_band": "4-6"},
            "blocks": [{"ref": {"id": "word-sort", "version": 1}}]}
    with pytest.raises(StudioError, match="too full for readers aged 4-6") as error:
        manager._check_format_age_band(spec, inventory)
    assert "Word Sort fits ages 10-11, 12-14." in error.value.details
    spec["page_model"]["age_band"] = "12-14"
    manager._check_format_age_band(spec, inventory)
    # A retest receipt for the same bytes and proof code wins over the old report.
    record["activation"] = {"definition_sha256": "b" * 64, "implementation_sha256": "a" * 64,
                            "age_bands": ["4-6"]}
    assert manager.block_age_bands(record) == ["4-6"]


def test_benchmark_book_builds_proves_and_measures(tmp_path):
    report = benchmark_formats.run(tmp_path, ["grammar"])
    assert benchmark_formats.failures(report) == []
    rows = report["books"]["grammar"]["trims"]
    assert set(rows) == {"6x9", "8.5x11"} and all(row["pages"] == 24 for row in rows.values())
    assert (tmp_path / "grammar-6x9.png").is_file() and (tmp_path / "report.md").is_file()
