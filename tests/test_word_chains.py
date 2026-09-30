"""Letter-change chains a child can actually do."""
from __future__ import annotations

from workbook_studio.word_chains import problems, steps


def test_a_good_chain_passes():
    content = {"instruction": "Change one letter each time to make a new word.",
               "picture": "map", "word": "map",
               "steps": ["Change m to c", "Change p to t", "Change c to b", "Change t to g",
                         "Change b to r"]}
    assert [step[1:] for step in steps(content)][:2] == [("m", "c"), ("p", "t")]
    assert problems(content) == []                    # map cap cat bat bag rag


def test_the_chains_from_the_book_are_refused():
    first = {"instruction": "Change one letter each time to make a new word.", "word": "map",
             "steps": ["Change t to g", "Change b to r", "Change p to t", "Change m to c",
                       "Change c to b"]}
    assert "\"map\" has no t" in problems(first)[0]
    second = {"instruction": "Change one letter each time.", "word": "lid",
              "steps": ["Change k to s", "Change t to p"]}
    assert "\"lid\" has no k" in problems(second)[0]


def test_repeats_and_ambiguous_letters_are_refused():
    assert "again" in problems({"word": "cat", "steps": ["Change c to b", "Change b to c"]})[0]
    assert "more than one" in problems({"word": "dad", "steps": ["Change d to m"]})[0]


def test_content_without_steps_is_not_judged():
    assert problems({"word": "cat", "question": "What changes when it rains?"}) == []


def test_a_batch_with_a_broken_chain_is_refused_before_saving():
    import pytest

    from workbook_studio import StudioError, WorkbookService
    from workbook_studio.models import Stage

    class Runtime:
        packages = {}

    batch = {"schema_version": 2, "pages": [{"page": 12, "slots": [{
        "slot": 2, "block": {"id": "word-ladder", "version": 1},
        "content": {"word": "lid", "steps": ["Change k to s"]}}]}]}
    with pytest.raises(StudioError) as error:
        WorkbookService._check_chains(Runtime(), Stage.CONTENT, batch)
    assert error.value.details[0].startswith("Page 12, slot 2 (word-ladder): Step 1")
    WorkbookService._check_chains(Runtime(), Stage.PLAN, batch)     # other stages untouched
