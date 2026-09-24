"""Stage 6: the Component Kit contract and the classic blocks bridge.

Every Studio component must pass the same checks, so a new component cannot
ship without an example, a snapshot, closed validation, escaped rendering and
a passing print proof.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

from workbook_studio import classic_blocks as classic
from workbook_studio.block_components import COMPONENT_FIELDS, COMPONENT_HELP, COMPONENT_TYPES
from workbook_studio.block_packages import BlockPackageValidationError, validate_block_package
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.models import StudioError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import component_kit  # noqa: E402

EXAMPLES = component_kit.examples()


def test_every_component_has_fields_help_and_an_example():
    assert set(COMPONENT_FIELDS) == set(COMPONENT_HELP) == COMPONENT_TYPES == set(EXAMPLES)


def test_no_existing_component_prints_differently_from_its_snapshot():
    assert component_kit.changed() == [], (
        "A component's printed output changed; add a new component name instead, or "
        "record a reviewed fix with scripts/component_kit.py record")


@pytest.mark.parametrize("name", sorted(COMPONENT_TYPES))
def test_component_rejects_unknown_fields(name):
    payload, extra = copy.deepcopy(EXAMPLES[name])
    stack = [payload["layout"]]
    while stack:
        node = stack.pop()
        if node["type"] == name:
            node["unexpected"] = 1
            break
        stack.extend(node.get("children", []))
        stack.extend([node["template"]] if "template" in node else [])
    with pytest.raises(BlockPackageValidationError, match="Unsupported fields: unexpected"):
        validate_block_package(payload, **extra)


def _strings(value, path=()):
    if isinstance(value, str):
        yield path
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(item, (*path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _strings(item, (*path, index))


@pytest.mark.parametrize("name", sorted(COMPONENT_TYPES - {"classic_block"}))
def test_component_escapes_every_content_string(name):
    payload, extra = EXAMPLES[name]
    package = validate_block_package(payload, **extra)
    content = copy.deepcopy(payload["fixtures"]["normal"])
    for path in _strings(content):
        *parents, last = path
        target = content
        for key in parents:
            target = target[key]
        target[last] = ("<zq>" + target[last])[:max(4, len(target[last]))]
    try:
        package.validate_content(content)
    except BlockPackageValidationError:
        pytest.skip("the injected text breaks this example's own rules")
    markup = package.render(content, layout_revision=2)
    assert "<zq" not in markup and "&lt;zq" in markup


@pytest.mark.parametrize("name", ["clock_face", "ten_frame", "classic_block"])
def test_new_components_pass_the_real_print_proof(name):
    payload, extra = EXAMPLES[name]
    report = GuidedManager._proof_block_package(validate_block_package(payload, **extra))
    assert report["age_bands"]


def test_clock_and_ten_frame_draw_exactly_what_the_content_says():
    clock = validate_block_package(EXAMPLES["clock_face"][0])
    markup = clock.render({"instruction": "Read the clocks.",
                           "clocks": [{"hour": 3, "minute": 0}, {"hour": 6, "minute": 30}],
                           "answers": ["3:00", "6:30"]}, layout_revision=2)
    assert 'aria-label="Clock showing 3:00"' in markup and "Clock showing 6:30" in markup
    assert markup.count('class="wbp-clock-number"') == 24
    frame = validate_block_package(EXAMPLES["ten_frame"][0])
    markup = frame.render({"instruction": "Count.", "counts": [4, 10]}, layout_revision=2)
    assert markup.count("<i></i>") == 14 and 'aria-label="Ten frame showing 10"' in markup
    broken = copy.deepcopy(EXAMPLES["clock_face"][0])
    broken["content_schema"]["properties"]["clocks"]["items"]["properties"]["hour"]["maximum"] = 24
    with pytest.raises(BlockPackageValidationError, match="must allow only 1 to 12"):
        validate_block_package(broken)


def test_kit_scaffold_refuses_existing_names_and_prints_the_checklist(capsys):
    assert component_kit.main(["new", "speech_bubble"]) == 0
    assert "Never change an existing component's output" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        component_kit.main(["new", "letter_boxes"])


# --- classic blocks -----------------------------------------------------------------

def test_every_classic_block_translates_and_most_fit_the_current_design():
    assert len(classic.CLASSIC_IDS) == 62
    for block_id in classic.CLASSIC_IDS:
        schema = classic.content_schema(block_id)
        assert schema["type"] == "object" and "block" not in schema["properties"]
    sizes = classic.sizes()
    assert len(sizes) >= 59 and set(sizes) <= set(classic.CLASSIC_IDS)
    assert set(sizes.values()) <= {"one_fifth", "one_third", "full"}


def test_classic_sizes_file_is_current():
    script = Path(__file__).resolve().parent.parent / "scripts" / "classic_sizes.py"
    import subprocess

    result = subprocess.run([sys.executable, "-B", str(script), "--check"],
                            capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, result.stdout[-2000:]


def test_classic_package_uses_the_classic_engine_for_checks_and_answers():
    package = validate_block_package(classic.classic_package("mini-sudoku"))
    fixture = package.manifest()["fixtures"]["normal"]
    markup = package.render(fixture, layout_revision=2)
    assert markup.count('<div class="wbp-classic">') == 1 and "style=" not in markup
    assert package.answer(fixture) == classic.answer("mini-sudoku", fixture)
    bad = copy.deepcopy(fixture)
    bad["grid"] = [[1, 1, 1, 1]] * 4 if "grid" in bad else bad
    if "grid" in fixture:
        with pytest.raises(BlockPackageValidationError):
            package.validate_content(bad)


def test_classic_block_must_be_the_whole_layout_and_use_the_classic_answer():
    payload = classic.classic_package("maze-path")
    payload["layout"] = {"type": "stack", "children": [payload["layout"]]}
    with pytest.raises(BlockPackageValidationError, match="must be the whole layout"):
        validate_block_package(payload)
    payload = classic.classic_package("maze-path")
    payload["rules"]["answer"] = {"type": "open_response", "text": "x"}
    with pytest.raises(BlockPackageValidationError, match="go together"):
        validate_block_package(payload)


def test_classic_markup_survives_the_registry_escaping_round_trip():
    package = validate_block_package(classic.classic_package("code-breaker"))
    definition = package.to_block_definition(layout_revision=2)
    from workbook_studio.extension_blocks import BlockRegistry

    registry = BlockRegistry((definition,))
    fixture = package.manifest()["fixtures"]["normal"]
    direct = package.render(fixture, layout_revision=2)
    through_registry = registry.render(package.id, fixture)
    assert direct.split('data-block-version="1">', 1)[1][:-len("</section>")] in through_registry


def test_list_typed_schema_fields_are_reported_not_crashed():
    payload = copy.deepcopy(EXAMPLES["clock_face"][0])
    payload["content_schema"]["properties"]["instruction"]["type"] = ["string", "null"]
    with pytest.raises(BlockPackageValidationError, match="Use one explicit type"):
        validate_block_package(payload)


def test_classic_pack_installs_through_the_normal_proof(tmp_path, monkeypatch):
    from test_workbook_webapp import request, running_app

    calls = []
    monkeypatch.setattr(GuidedManager, "_proof_block_package", staticmethod(
        lambda package, **_: calls.append(package.id) or {
            "trims": {}, "fixture": "maximum", "age_bands": ["7-9"]}))
    with running_app(tmp_path / "books") as app:
        token = request(app, "/api/session")[1]["token"]
        status, result = request(app, "/api/library/blocks/classic-pack", method="POST",
                                 token=token, data={})
    assert status == 200 and len(result["installed"]) == len(classic.sizes())
    assert all(block_id.startswith("classic-") for block_id in result["installed"])
    assert len(calls) == len(classic.sizes())
    assert json.dumps(result)
