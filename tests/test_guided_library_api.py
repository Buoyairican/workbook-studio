"""The Guided Library is versioned, guarded, and usable by new book revisions."""
from __future__ import annotations

from test_workbook_webapp import request, running_app
from workbook_studio import BookSpec, WorkbookService


SVG = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/></svg>'


def _icon():
    return {"id": "dot", "label": "Dot", "keywords": ["shape", "count"],
            "license": "LicenseRef-UserOwned", "attribution": "", "source": "",
            "svg": SVG}


def _block():
    return {"id": "write", "order": 1, "template": "writing-lines",
            "settings": {"lines": 4, "line_style": "solid", "spacing": "compact",
                         "max_prompt_chars": 80}}


def _multiple_choice():
    return {"id": "quiz", "order": 2, "template": "multiple-choice",
            "settings": {"options": 3, "layout": "stacked",
                         "max_question_chars": 100, "max_option_chars": 40}}


def _icon_count():
    return {"id": "count-dots", "order": 3, "template": "icon-count",
            "settings": {"icon": "dot", "max_icons": 8, "layout": "grid",
                         "max_question_chars": 100}}


def _category():
    return {"description": "A guided writing workbook.",
            "blocks": [{"id": "write", "version": 1},
                       {"id": "quiz", "version": 1},
                       {"id": "count-dots", "version": 1}],
            "icons": [{"id": "dot", "version": 1}],
            "theme": {"heading_color": "#111111", "rule_color": "#333333"}}


def test_library_publish_disable_dependencies_and_fork(tmp_path, monkeypatch):
    root = tmp_path / "books"
    service = WorkbookService(root)
    source = service.create_project(BookSpec(
        niche="writing", title="Original", author="A. Author",
        audience="ages 7-9", pages=24, year=2026,
    ))
    proofs = []
    monkeypatch.setattr(
        "workbook_studio.guided_catalog.proof_category",
        lambda category, style: proofs.append((category.key, style.key)) or {"trims": {}},
    )
    with running_app(root) as base:
        token = request(base, "/api/session")[1]["token"]
        assert request(base, "/api/library")[1]["icons"] == []
        for kind, definition_id, label, spec in (
            ("icons", "dot", "Dot", _icon()),
            ("blocks", "write", "Writing lines", _block()),
            ("blocks", "quiz", "Quick quiz", _multiple_choice()),
            ("blocks", "count-dots", "Count dots", _icon_count()),
            ("categories", "guided-writing", "Guided writing", _category()),
        ):
            status, record = request(
                base, f"/api/library/{kind}", method="POST", token=token,
                data={"id": definition_id, "label": label, "spec": spec},
            )
            assert status == 200, record
            assert record["version"] == 1 and record["enabled"] is True
        assert proofs[-1] == (
            ("guided-writing", 1), ("guided-guided-writing", 1),
        )
        assert sum(category == ("guided-writing", 1)
                   for category, _ in proofs) == 1
        catalog = request(base, "/api/library")[1]
        assert {item["spec"]["template"] for item in catalog["blocks"]} == {
            "writing-lines", "multiple-choice", "icon-count",
        }
        definitions = request(base, "/api/definitions")[1]
        assert any(item["id"] == "guided-writing" for item in definitions["categories"])

        status, error = request(
            base, "/api/library/blocks/write/1", method="DELETE", token=token,
        )
        assert status == 400
        assert error["error"]["code"] == "library_definition_in_use"

        # A repeated ID is a new immutable version, never an overwrite.
        write_v2 = _block()
        write_v2["settings"]["lines"] = 6
        status, cloned = request(
            base, "/api/library/blocks", method="POST", token=token,
            data={"id": "write", "label": "Writing lines", "spec": write_v2},
        )
        assert status == 200 and cloned["version"] == 2
        versions = [item for item in request(base, "/api/library")[1]["blocks"]
                    if item["id"] == "write"]
        assert [(item["version"], item["spec"]["settings"]["lines"])
                for item in versions] == [(1, 4), (2, 6)]

        # Dependencies must be disabled from the outside in, then enabled
        # from the inside out.
        status, error = request(
            base, "/api/library/blocks/write/1/enabled", method="POST", token=token,
            data={"enabled": False},
        )
        assert status == 400 and error["error"]["code"] == "library_definition_in_use"

        status, disabled = request(
            base, "/api/library/categories/guided-writing/1/enabled",
            method="POST", token=token, data={"enabled": False},
        )
        assert status == 200 and disabled["enabled"] is False
        definitions = request(base, "/api/definitions")[1]
        assert not any(item["id"] == "guided-writing" for item in definitions["categories"])
        status, disabled_block = request(
            base, "/api/library/blocks/write/1/enabled", method="POST", token=token,
            data={"enabled": False},
        )
        assert status == 200 and disabled_block["enabled"] is False
        status, error = request(
            base, "/api/library/categories/guided-writing/1/enabled",
            method="POST", token=token, data={"enabled": True},
        )
        assert status == 400 and error["error"]["code"] == "library_dependency_disabled"
        request(
            base, "/api/library/blocks/write/1/enabled", method="POST", token=token,
            data={"enabled": True},
        )
        request(
            base, "/api/library/categories/guided-writing/1/enabled",
            method="POST", token=token, data={"enabled": True},
        )

        status, forked = request(
            base, f"/api/projects/{source.project_id}/fork", method="POST", token=token,
            data={"category_id": "guided-writing", "category_version": 1},
        )
        assert status == 200, forked
        assert forked["id"] != source.project_id
        assert (root / source.project_id / "meta.json").is_file()
        source_after = request(base, f"/api/projects/{source.project_id}")[1]
        assert source_after["id"] == source.project_id
        assert forked["title"].startswith(source_after["title"])

        # The same active definition can be selected for a brand-new book.
        status, fresh = request(base, "/api/projects", method="POST", token=token, data={
            "niche": "writing", "title": "Fresh guided book", "author": "A. Author",
            "audience": "ages 7-9", "pages": 24, "year": 2026, "trim": "6x9",
            "generation_mode": "manual", "category_id": "guided-writing",
            "category_version": 1, "style_id": "guided-guided-writing",
            "style_version": 1, "details": {},
        })
        assert status == 200 and fresh["managed"] is True
        status, error = request(
            base, "/api/library/categories/guided-writing/1", method="DELETE", token=token,
        )
        assert status == 400
        assert error["error"]["code"] == "library_definition_in_use"


def test_library_writes_require_local_token_and_reject_bad_svg(tmp_path):
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        payload = {"id": "dot", "label": "Dot", "spec": _icon()}
        assert request(base, "/api/library/icons", method="POST", data=payload)[0] == 403
        payload["spec"]["svg"] = '<svg viewBox="0 0 24 24"><script/></svg>'
        status, error = request(
            base, "/api/library/icons", method="POST", token=token, data=payload,
        )
        assert status == 400
        assert error["error"]["code"] == "invalid_guided_icon"
