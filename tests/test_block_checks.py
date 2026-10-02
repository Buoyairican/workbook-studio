import pytest

from workbook_studio.block_checks import (
    RuleError, calculations, evaluate, failures, fill, rule_problems, writer_notes,
)
from workbook_studio.block_lab import build_block_ai_prompt
from workbook_studio.block_packages import BlockPackageValidationError, validate_block_package

from test_block_packages import feeling_package, inventory


CONTENT = {"numbers": [2, 3, 5], "total": 10, "words": ["cat", "dog", "frog"],
           "items": [{"name": "Frog", "group": "both"}, {"name": "Cat", "group": "left"}],
           "price": 0.1, "answer": "10"}


@pytest.mark.parametrize("rule, expected", [
    ("sum(numbers) == total", True),
    ("sum(numbers) = total", True),
    ("total - numbers[0] == 8", True),
    ("numbers[-1] == 5", True),
    ("length(words) == 3 and count(words, length(item) == 3) == 2", True),
    ("all(words, length(item) == 3)", False),
    ("any(words, starts_with(item, 'f'))", True),
    ("none(words, item == 'pig')", True),
    ("unique(words)", True),
    ("unique(map(words, length(item)))", False),
    ("count(items, item.group == \"both\") >= 1", True),
    ("'Cat' in map(items, item.name)", True),
    ("'pig' not in words", True),
    ("price + 0.2 == 0.3", True),
    ("answer == text(sum(numbers))", True),
    ("number(answer) == total", True),
    ("1 <= numbers[0] <= 9", True),
    ("cv_pattern('cat') == 'CVC' and cv_pattern('gym') == 'CVC'", True),
    ("length(vowels('banana')) == 3", True),
    ("words('The cat, the hat.') == ['The', 'cat', 'the', 'hat']", True),
    ("if(total > 5, 'big', 'small') == 'big'", True),
    ("round(2.5) == 3 and floor(2.7) == 2 and ceil(2.1) == 3", True),
    ("sort([3, 1, 2]) == range(1, 3)", True),
    ("join(letters('c-a-t')) == 'cat'", True),
    ("min(numbers) == 2 and max(4, 9, 1) == 9", True),
    ("all(range(0, length(numbers) - 2), numbers[item] < numbers[item + 1])", True),
    ("filter(numbers, item % 2 == 1) == [3, 5]", True),
    ("average(numbers, item * 3) == 10", True),
    ("not (total == 10) || total > 1", True),
    ("total + 0 == 10 and total - 0 == 10 and total * 0 == 0", True),
    ("2 < 2 or 3 > 3 or not (2 <= 2 and 3 >= 3)", False),
])
def test_formulas(rule, expected):
    assert evaluate(rule, CONTENT) is expected


@pytest.mark.parametrize("rule, words", [
    ("sum(numbers) ==", "stops too early"),
    ("sum(numbers) total", "did not expect more"),
    ("total ; 1", "does not understand ';'"),
    ("x" * 501, "at most 500"),
    ("(" * 60 + "1" + ")" * 60, "nested too deeply"),
    ("-" * 450 + "1", "nested too deeply"),
    ("not " * 120 + "true", "nested too deeply"),
    ("+".join(["1"] * 200), "nested too deeply"),
    (".a" * 240, "did not expect"),
    ("total" + ".a" * 120, "nested too deeply"),
])
def test_unreadable_rules_say_why(rule, words):
    with pytest.raises(RuleError, match=words):
        evaluate(rule, CONTENT)


@pytest.mark.parametrize("rule, words", [
    ("sum(numbrs) == total", "no field called 'numbrs'"),
    ("open(total)", "no function called open()"),
    ("length(item) == 3", "'item' only means something"),
    ("sum(numbers, item, 3) == 1", "was given 3 values"),
    ("all(words, length(item) == 3) and total == cat", "no field called 'cat'"),
])
def test_rules_are_checked_before_saving(rule, words):
    problems = rule_problems(rule, set(CONTENT))
    assert any(words in problem for problem in problems), problems


def test_odd_values_are_answered_in_words_not_crashes():
    content = {**CONTENT, "group": {"a": 1}}
    assert evaluate("[1] in group", content) is False
    assert evaluate("'a' in group", content) is True
    for rule in ("sort([1, 'a'])", "min([])", "first([])", "number('x1')", "hide('', 0)",
                 "fixed('a', 2)", "repeat('ab', 99999)", "pick([])", "text([1])", "1 < 'a'"):
        with pytest.raises(RuleError):
            evaluate(rule, content)


def test_nothing_but_the_content_is_reachable():
    for rule in ("total.__class__ == 1", "__import__('os')", "numbers.append"):
        with pytest.raises(RuleError):
            evaluate(rule, CONTENT)
    with pytest.raises(RuleError, match="too much work"):
        evaluate("count(range(1, 9000), all(range(1, 9000), item > 0)) > 0", CONTENT)
    with pytest.raises(RuleError, match="too long"):
        evaluate("length(range(1, 99999)) > 0", CONTENT)


def test_each_rules_name_the_broken_items():
    check = {"type": "check", "each": "words", "rule": "length(item) == 3",
             "message": "Every word must have 3 letters."}
    assert failures(check, CONTENT) == ['Every word must have 3 letters. Check item 3 "frog".']
    assert failures(check, {**CONTENT, "words": ["cat", "hen"]}) == []
    many = {**CONTENT, "words": ["frog", "tree", "bird", "fish", "cat"]}
    assert failures(check, many)[0].endswith('item 3 "bird" and 1 more.')
    broken = {"type": "check", "rule": "total / 0 == 1", "message": "Bad sum."}
    assert failures(broken, CONTENT) == ["Bad sum. Studio could not check this rule: The rule divides by zero."]


CHECKS = [
    {"type": "check", "rule": "answer_index < length(choices)",
     "message": "The answer must be one of the choices.", "broken": {"answer_index": 3}},
    {"type": "check", "each": "choices", "rule": "not contains(item, '?')",
     "message": "A choice is an answer, not a question.",
     "broken": {"choices": ["Happy?", "Sad", "Angry"]}},
]


def checked_package(**changes):
    package = feeling_package()
    package["rules"]["assertions"] += CHECKS
    package.update(changes)
    return package


def test_a_block_with_checks_saves_and_refuses_broken_pages():
    package = validate_block_package(checked_package(), **inventory())
    normal = package.manifest()["fixtures"]["normal"]
    assert package.answer(normal) == "B. Sad"

    page = {**normal, "choices": ["Happy?", "Sad", "Angry?"], "answer_index": 3}
    with pytest.raises(BlockPackageValidationError) as caught:
        package.validate_content(page)
    (problem,) = caught.value.diagnostics            # every broken rule, in one message
    messages = problem.message.splitlines()
    assert "The answer must be one of the choices." in messages
    assert 'A choice is an answer, not a question. Check item 1 "Happy?", item 3 "Angry?".' in messages

    definition = package.to_block_definition(icon_renderer=lambda name: "<svg></svg>")
    definition.semantic_validator(normal)
    with pytest.raises(ValueError) as joined:
        definition.semantic_validator(page)
    assert str(joined.value).splitlines() == messages


def test_blocks_without_checks_keep_their_first_message():
    package = validate_block_package(feeling_package(), **inventory())
    definition = package.to_block_definition(icon_renderer=lambda name: "<svg></svg>")
    page = {**package.manifest()["fixtures"]["normal"], "question": " ", "choices": ["Sad", "sad"]}
    with pytest.raises(ValueError) as caught:
        definition.semantic_validator(page)
    assert "\n" not in str(caught.value)


def test_a_fixture_that_breaks_a_check_cannot_be_saved():
    package = checked_package()
    package["fixtures"]["normal"]["choices"] = ["Happy?", "Sad", "Angry"]
    with pytest.raises(BlockPackageValidationError) as caught:
        validate_block_package(package, **inventory())
    found = {(item.code, item.path) for item in caught.value.diagnostics}
    assert ("content.check", "$.fixtures.normal.rules[3]") in found


@pytest.mark.parametrize("check, code", [
    ({"type": "check", "rule": "sum(choice) > 1", "message": "x"}, "rules.check_rule"),
    ({"type": "check", "rule": "length(question) > 0", "message": ""}, "rules.check_message"),
    ({"type": "check", "rule": "length(item) > 0", "message": "x", "each": "question"}, "rules.check_each"),
    ({"type": "check", "rule": "true", "message": "x", "extra": 1}, "field.unknown"),
    ({"type": "check", "message": "x"}, "field.missing"),
])
def test_broken_checks_are_refused(check, code):
    package = feeling_package()
    package["rules"]["assertions"].append(check)
    with pytest.raises(BlockPackageValidationError) as caught:
        validate_block_package(package, **inventory())
    assert code in {item.code for item in caught.value.diagnostics}
    assert "rules.assertion_type" not in {item.code for item in caught.value.diagnostics}


def test_unknown_rule_types_mention_check():
    package = feeling_package()
    package["rules"]["assertions"].append({"type": "chek", "rule": "true"})
    with pytest.raises(BlockPackageValidationError) as caught:
        validate_block_package(package, **inventory())
    assert any("check, calculate, or review" in item.message for item in caught.value.diagnostics)


def test_block_prompt_teaches_checks():
    prompt = build_block_ai_prompt(block_id="sum-it", label="Sum It", goal="Add numbers.",
                                   size="one_third", trims=["6x9"])
    assert "- check: {type, rule, message, broken, each?}" in prompt
    assert "- review: {type, message}" in prompt
    assert "cv_pattern(text)" in prompt
    assert "- calculate: {type, field, formula, each?}" in prompt
    assert "Assertion types: nonblank, distinct, member, equals, check, calculate, review." in prompt
    assert "shuffle(wrong + [correct])" in prompt and "hide(word, gap)" in prompt


def test_a_pasted_batch_that_breaks_a_check_is_refused_with_its_message():
    import copy

    from test_format_v2_runtime import complete_plan, content_for, package_payload, runtime
    from workbook_studio.models import StudioError

    def checked(identifier, size, order):
        payload = package_payload(identifier, size, order)
        payload["rules"]["assertions"].append(
            {"type": "check", "rule": "length(words(instruction)) <= 6",
             "message": "Keep the instruction to six words or fewer.",
             "broken": {"instruction": "Write one word for every animal you see."}})
        return validate_block_package(payload, available_icons=set(), available_fonts=set())

    package_map = {(name, 1): checked(name, size, 10) for name, size in
                   (("quick-practice", "one_fifth"), ("guided-practice", "one_third"),
                    ("project-page", "full"))}
    book = runtime(package_map=package_map)
    expected = complete_plan()["pages"][:8]
    content = content_for(expected)
    assert book._validate_batch(content, expected, "6x9") is content

    broken = copy.deepcopy(content)
    broken["pages"][1]["slots"][0]["content"]["instruction"] = "Write one word for every animal you see."
    with pytest.raises(StudioError) as caught:
        book._validate_batch(broken, expected, "6x9")
    shown = " ".join([caught.value.message, *caught.value.details])
    assert "page 2, slot 1" in shown and "Keep the instruction to six words or fewer." in shown
    assert "- quick-practice: Keep the instruction to six words or fewer." in writer_notes(book)


def test_rule_code_never_becomes_part_of_a_books_fingerprint():
    # A book is pinned to the source file of its blocks' callbacks: they must
    # stay in block_packages, or changing block_checks would lock every book.
    import inspect

    package = validate_block_package(checked_package(), **inventory())
    definition = package.to_block_definition(icon_renderer=lambda name: "<svg></svg>")
    for name in ("renderer", "budget", "semantic_validator", "answer", "mock_factory"):
        assert inspect.getsourcefile(getattr(definition, name)).endswith("block_packages.py"), name
    plain = validate_block_package(feeling_package(), **inventory())
    assert (definition.prompt_contract
            == plain.to_block_definition(icon_renderer=lambda name: "<svg></svg>").prompt_contract)


# --- stage 2: fields Studio works out itself -------------------------------------------------

@pytest.mark.parametrize("rule, expected", [
    ("hide('cat', 1)", "c_t"),
    ("hide('cat', -1, '?')", "ca?"),
    ("characters('a b')", ["a", " ", "b"]),
    ("fixed(3.5, 2)", "3.50"),
    ("fixed(2.345, 2)", "2.35"),
    ("fixed(7, 0)", "7"),
    ("repeat('_ ', 3)", "_ _ _ "),
    ("sort(shuffle([4, 1, 3, 2])) == [1, 2, 3, 4]", True),
    ("shuffle([1, 2, 3, 4, 5, 6]) == shuffle([1, 2, 3, 4, 5, 6])", True),
    ("shuffle([1, 2, 3, 4, 5, 6], 'a') != shuffle([1, 2, 3, 4, 5, 6], 'b')", True),
    ("scramble('cat') != 'cat' and sort(letters(scramble('cat'))) == ['a', 'c', 't']", True),
    ("scramble('aa')", "aa"),
    ("pick([5, 6, 7], 'frog') in [5, 6, 7]", True),
    ("pick(words, 'x') == pick(words, 'x')", True),
])
def test_calculation_functions(rule, expected):
    assert evaluate(rule, CONTENT) == expected


def test_studio_mixes_the_same_way_every_time():
    # Fixed outputs: a rebuild next year must print the same order.
    assert evaluate("shuffle(['a', 'b', 'c', 'd'], 'seed')", {}) == evaluate(
        "shuffle(['a', 'b', 'c', 'd'], 'seed')", {})
    seen = {tuple(evaluate(f"shuffle(['a', 'b', 'c', 'd'], {n})", {})) for n in range(40)}
    assert len(seen) > 10                                  # and it really mixes


def add_up_package(**changes):
    """Three sums; Studio works out every answer and the total."""
    package = {
        "schema_version": 2, "kind": "workbook-block", "id": "add-up", "version": 1,
        "label": "Add Up", "order": 10, "size": "one_third",
        "content_prompt": "Write a short instruction and two to four small sums.",
        "content_schema": {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object", "additionalProperties": False,
            "required": ["question", "problems", "total"],
            "properties": {
                "question": {"type": "string", "minLength": 1, "maxLength": 80},
                "problems": {
                    "type": "array", "minItems": 2, "maxItems": 4,
                    "items": {"type": "object", "additionalProperties": False,
                              "required": ["a", "b", "answer"],
                              "properties": {
                                  "a": {"type": "integer", "minimum": 0, "maximum": 20},
                                  "b": {"type": "integer", "minimum": 0, "maximum": 20},
                                  "answer": {"type": "integer", "minimum": 0, "maximum": 40}}}},
                "total": {"type": "integer", "minimum": 0, "maximum": 160},
            },
        },
        "assets": {"icons": [], "fonts": []},
        "layout": {
            "type": "stack", "style": {"border": "none", "padding": "sm", "gap": "sm"},
            "children": [
                {"type": "text", "source": "question", "style": {"font_size": "body"}},
                {"type": "repeat", "source": "problems", "columns": 2, "template": {
                    "type": "row", "children": [
                        {"type": "text", "source": "$item.a"},
                        {"type": "text", "literal": "+"},
                        {"type": "text", "source": "$item.b"},
                        {"type": "text", "literal": "= ____"}]}},
            ],
        },
        "rules": {
            "answer": {"type": "field", "field": "total"},
            "assertions": [
                {"type": "calculate", "each": "problems", "field": "answer",
                 "formula": "item.a + item.b"},
                {"type": "calculate", "field": "total", "formula": "sum(problems, item.answer)"},
                {"type": "check", "each": "problems", "rule": "item.answer <= 20",
                 "message": "Keep every sum to 20 or less.",
                 "broken": {"problems": [{"a": 15, "b": 9}, {"a": 1, "b": 1}]}},
            ],
        },
        "fixtures": {
            "minimum": {"question": "Add.", "problems": [{"a": 0, "b": 1, "answer": 0},
                                                         {"a": 2, "b": 0, "answer": 0}], "total": 0},
            # wrong on purpose: Studio replaces what the block maker wrote
            "normal": {"question": "Add the numbers.", "problems": [{"a": 2, "b": 3, "answer": 9},
                                                                    {"a": 4, "b": 4, "answer": 1}],
                       "total": 99},
            "maximum": {"question": "Q" * 80, "problems": [{"a": 10, "b": 10, "answer": 0}] * 4,
                        "total": 0},
        },
    }
    package.update(changes)
    return package


def saved(**changes):
    return validate_block_package(add_up_package(**changes), available_icons=set(), available_fonts=set())


def test_the_saved_block_keeps_its_examples_and_prints_studios_values():
    package = saved()
    # Saved exactly as written: a block's fingerprint never depends on Studio's
    # formula code, so changing that code can never lock a book.
    assert package.manifest()["fixtures"] == add_up_package()["fixtures"]
    normal = package.validate_content(package.manifest()["fixtures"]["normal"])
    assert normal["problems"] == [{"a": 2, "b": 3, "answer": 5}, {"a": 4, "b": 4, "answer": 8}]
    assert normal["total"] == 13
    assert package.answer(package.manifest()["fixtures"]["normal"]) == "13"


def test_examples_may_leave_studios_fields_out():
    package = add_up_package()
    for fixture in package["fixtures"].values():
        del fixture["total"]
        for item in fixture["problems"]:
            item.pop("answer", None)
    package["fixtures"]["maximum"]["problems"] = [{"a": 10, "b": 10}] * 4
    assert saved(fixtures=package["fixtures"]).validate_content(package["fixtures"]["maximum"])["total"] == 80

    package["fixtures"]["normal"]["problems"][0]["a"] = 19        # 19 + 3 breaks the block's own rule
    with pytest.raises(BlockPackageValidationError) as caught:
        saved(fixtures=package["fixtures"])
    assert any("Keep every sum to 20 or less" in item.message for item in caught.value.diagnostics)


def test_studio_fills_and_replaces_fields_in_any_page():
    package = saved()
    page = {"question": "Add.", "problems": [{"a": 1, "b": 2}, {"a": 3, "b": 4, "answer": 99}],
            "total": 1}
    assert package.validate_content(page)["total"] == 10
    assert package.answer(page) == "10"
    assert page["total"] == 1                         # the package API does not change its input
    markup = package.render(page)
    assert "= ____" in markup and "99" not in markup

    with pytest.raises(BlockPackageValidationError) as caught:
        package.validate_content({"question": "Add.", "problems": [{"a": 15, "b": 9}, {"a": 1, "b": 1}]})
    assert "Keep every sum to 20 or less. Check item 1" in caught.value.diagnostics[0].message


def test_fill_works_in_order_and_replaces_everything():
    calcs = calculations(add_up_package()["rules"])
    page = {"problems": [{"a": 1, "b": 1, "answer": 7}, {"a": 2, "b": 5}], "total": "x"}
    fill(calcs, page)
    assert page == {"problems": [{"a": 1, "b": 1, "answer": 2}, {"a": 2, "b": 5, "answer": 7}],
                    "total": 9}
    with pytest.raises(RuleError, match="'answer' in item 1 of 'problems': The field 'b' is missing"):
        fill(calcs, {"problems": [{"a": 1}], "total": 0})
    tidy = [{"type": "calculate", "field": "price", "formula": "0.1 + 0.2"}]
    page = {}
    fill(tidy, page)
    assert page == {"price": 0.3}                     # never 0.30000000000000004 in a book


def test_choices_and_their_answer_are_worked_out_together():
    package = feeling_package()
    schema = package["content_schema"]
    schema["properties"]["correct"] = {"type": "string", "minLength": 1, "maxLength": 40}
    schema["properties"]["wrong"] = {"type": "array", "minItems": 1, "maxItems": 3,
                                     "items": {"type": "string", "minLength": 1, "maxLength": 40}}
    schema["required"] += ["correct", "wrong"]
    package["rules"]["assertions"] += [
        {"type": "calculate", "field": "choices", "formula": "shuffle(wrong + [correct])"},
        {"type": "calculate", "field": "answer_index", "formula": "index_of(choices, correct)"},
    ]
    for name, fixture in package["fixtures"].items():
        fixture["correct"] = fixture["choices"][0]
        fixture["wrong"] = fixture["choices"][1:]
    package = validate_block_package(package, **inventory())
    for name, written in package.manifest()["fixtures"].items():
        fixture = package.validate_content(written)
        assert fixture["choices"][fixture["answer_index"]] == fixture["correct"], name
        assert package.answer(written) == f"{'ABCD'[fixture['answer_index']]}. {fixture['correct']}"
    pages = [{"question": "Which one?", "face_icon": "face-sad", "correct": f"Right {n}",
              "wrong": ["Nope", "No"], "choices": ["x"], "answer_index": 0} for n in range(12)]
    positions = {package.validate_content(page)["answer_index"] for page in pages}
    assert len(positions) > 1                          # the right answer is not always first


@pytest.mark.parametrize("assertions, code, words", [
    ([{"type": "calculate", "field": "sum", "formula": "1"}], "rules.calculate_field",
     "no field called 'sum' in content_schema"),
    ([{"type": "calculate", "each": "question", "field": "a", "formula": "1"}],
     "rules.calculate_each", "must name a list field"),
    ([{"type": "calculate", "each": "problems", "field": "c", "formula": "1"}],
     "rules.calculate_field", "includes 'c'"),
    ([{"type": "calculate", "field": "total", "formula": "sum(numbers)"}],
     "rules.calculate_formula", "no field called 'numbers'"),
    ([{"type": "calculate", "field": "total", "formula": "total + 1"}],
     "rules.calculate_order", "cannot use 'total'"),
    ([{"type": "calculate", "field": "total", "formula": "sum(problems, item.answer)"},
      {"type": "calculate", "each": "problems", "field": "answer", "formula": "item.a + item.b"}],
     "rules.calculate_order", "whose items get 'answer' from a calculation further down"),
    ([{"type": "calculate", "each": "problems", "field": "answer", "formula": "item.answer + 1"}],
     "rules.calculate_order", "cannot use item.answer"),
    ([{"type": "calculate", "each": "problems", "field": "answer", "formula": "length(problems)"}],
     "rules.calculate_order", "cannot use 'problems' itself"),
    ([{"type": "calculate", "each": "problems", "field": "answer", "formula": "pick([1, 2], item)"}],
     "rules.calculate_order", "not the whole item"),
    ([{"type": "calculate", "field": "total", "formula": "1"},
      {"type": "calculate", "field": "total", "formula": "2"}], "rules.calculate_twice", "twice"),
    ([{"type": "calculate", "field": "total"}], "field.missing", "formula"),
    ([{"type": "calculate", "field": "total", "formula": "1", "message": "x"}], "field.unknown", "message"),
])
def test_broken_calculations_are_refused_with_reasons(assertions, code, words):
    package = add_up_package()
    package["rules"]["assertions"] = assertions
    with pytest.raises(BlockPackageValidationError) as caught:
        validate_block_package(package, available_icons=set(), available_fonts=set())
    found = [item for item in caught.value.diagnostics if item.code == code]
    assert any(words in item.message for item in found), caught.value.as_dict()
    assert "rules.assertion_type" not in {item.code for item in caught.value.diagnostics}


def test_a_formula_that_fails_on_the_blocks_examples_is_reported_once():
    package = add_up_package()
    package["rules"]["assertions"][0]["formula"] = "item.a / (item.b - item.b)"
    with pytest.raises(BlockPackageValidationError) as caught:
        validate_block_package(package, available_icons=set(), available_fonts=set())
    messages = [item.message for item in caught.value.diagnostics
                if item.path == "$.fixtures.normal"]
    assert messages == ["Studio could not work out 'answer' in item 1 of 'problems': "
                        "The rule divides by zero."]


def test_content_that_skipped_the_filling_is_still_caught():
    from workbook_studio import block_packages

    rules = add_up_package()["rules"]
    page = {"question": "Add.", "problems": [{"a": 1, "b": 2, "answer": 3},
                                             {"a": 1, "b": 1, "answer": 2}], "total": 6}
    (problem,) = block_packages._semantic_problems(rules, page, "$.fixtures.normal")
    assert problem.message == "'total' is worked out by Studio and should be 5, not 6."


def calculated_book_package(identifier, size, order):
    from test_format_v2_runtime import package_payload

    payload = package_payload(identifier, size, order)
    schema = payload["content_schema"]
    schema["properties"]["word_count"] = {"type": "integer", "minimum": 0, "maximum": 80}
    schema["required"].append("word_count")
    payload["rules"]["answer"] = {"type": "field", "field": "word_count"}
    payload["rules"]["assertions"] += [
        {"type": "calculate", "field": "word_count", "formula": "length(words(instruction))"},
        {"type": "check", "rule": "word_count <= 6", "message": "Keep the instruction to six words or fewer.",
         "broken": {"instruction": "Write one word for every animal you see."}},
    ]
    payload["layout"]["children"].append({"type": "text", "source": "word_count"})
    return validate_block_package(payload, available_icons=set(), available_fonts=set())


def test_a_pasted_batch_gets_studios_values_before_it_is_saved():
    import inspect

    from test_format_v2_runtime import complete_plan, content_for, runtime

    package_map = {(name, 1): calculated_book_package(name, size, 10) for name, size in
                   (("quick-practice", "one_fifth"), ("guided-practice", "one_third"),
                    ("project-page", "full"))}
    book = runtime(package_map=package_map)
    expected = complete_plan()["pages"][:8]
    content = content_for(expected)                    # the writer left word_count out
    content["pages"][0]["slots"][1]["content"]["word_count"] = 42     # or got it wrong
    assert book._validate_batch(content, expected, "6x9") is content
    slots = [slot["content"] for page in content["pages"] for slot in page["slots"]]
    assert all(slot["word_count"] == 3 for slot in slots)              # "Write item 1."
    assert book.blocks.answer("quick-practice", {"instruction": "Write two words."}) == "3"
    assert book.blocks.mock("quick-practice")["word_count"] == 3          # "Write one word."
    assert ">2<" in book.blocks.render("quick-practice", {"instruction": "Write it."}).replace(" ", "")

    notes = writer_notes(book)
    assert "- quick-practice: Keep the instruction to six words or fewer." in notes
    assert "Studio works out these fields itself" in notes and "- quick-practice: word_count" in notes

    for block_id in book.blocks.ids:                   # books stay pinned to fixed code only
        definition = book.blocks.definition(block_id)
        for name in ("renderer", "budget", "semantic_validator", "answer", "mock_factory"):
            assert inspect.getsourcefile(getattr(definition, name)).endswith("block_packages.py")


def use_add_up(monkeypatch):
    """Put the add-up block in the fill-4 test book kit; its writer leaves totals out."""
    import fill4_book as kit

    starters, written = kit.starter_blocks, kit.content

    def content(block_id, n):
        if block_id != "add-up":
            return written(block_id, n)
        # the writer leaves the total out and gets one answer wrong
        return {"question": f"Add the numbers on card {n}.",
                "problems": [{"a": n % 10, "b": 2, "answer": 99}, {"a": 3, "b": n % 7}]}

    monkeypatch.setattr(kit, "starter_blocks", lambda: [*starters(), add_up_package()])
    monkeypatch.setattr(kit, "BLOCKS", [*kit.BLOCKS, "add-up"])
    monkeypatch.setattr(kit, "content", content)
    return kit


def test_a_whole_book_keeps_studios_values_through_paste_edit_and_build(tmp_path, monkeypatch):
    import json

    from workbook_studio import Stage
    from workbook_studio import batch_editor

    kit = use_add_up(monkeypatch)
    service, category = kit.install(tmp_path / "books", monkeypatch)
    book = kit.new_book(service, category)
    service.accept_response(book.project_id, Stage.PLAN, json.dumps({
        "schema_version": 2, "sections": [
            {"title": "Short A Words", "pages": 6}, {"title": "Short I Words", "pages": 6},
            {"title": "Short O Words", "pages": 6}]}))
    service.accept_response(book.project_id, Stage.INTRO,
                            json.dumps({"heading": "Hello", "paragraphs": ["Have fun."]}))
    plan = json.loads((book.path / "plan.json").read_text(encoding="utf-8"))

    prompt = service.get_prompt(book.project_id, Stage.CONTENT, batch_number=1)
    assert "- add-up: Keep every sum to 20 or less." in prompt
    assert "- add-up: answer in every item of problems, total" in prompt
    assert prompt.index("Studio works out these fields") < prompt.index("Block contracts:")

    counter: dict = {}
    for number, start in enumerate(range(0, 18, 8), 1):
        service.accept_response(book.project_id, Stage.CONTENT,
                                json.dumps(kit.batch(plan["pages"][start:start + 8], counter)),
                                batch_number=number)

    def add_ups(number):
        saved = json.loads((book.path / "content" / f"batch-{number:02d}.json").read_text("utf-8"))
        return saved, [slot for page in saved["pages"] for slot in page["slots"]
                       if slot["block"]["id"] == "add-up"]

    found = {number: add_ups(number)[1] for number in (1, 2, 3)}
    assert any(found.values()), "the plan should use the add-up block"
    for slots in found.values():
        for slot in slots:
            problems = slot["content"]["problems"]
            assert [item["answer"] for item in problems] == [item["a"] + item["b"] for item in problems]
            assert slot["content"]["total"] == sum(item["answer"] for item in problems)

    # Editing a saved page: Studio's fields are hidden, and worked out again on save.
    number = next(number for number, slots in found.items() if slots)
    view = batch_editor.open_batch(service, book.project_id, number)
    info = next(slot for page in view["pages"] for slot in page["slots"] if slot["block"] == "add-up")
    assert {"problems.answer", "total"} <= set(info["studio_fields"])
    assert ("Studio works out the answer of every item in problems and the total itself, "
            "so they are not shown here.") in info["note"]
    draft = view["batch"]
    slot = next(slot for page in draft["pages"] for slot in page["slots"]
                if slot["block"]["id"] == "add-up")
    slot["content"]["problems"][0]["a"] = 11           # answer and total are now stale
    batch_editor.save_batch(service, book.project_id, number, json.dumps(draft), view["sha256"])
    _, slots = add_ups(number)
    edited = next(item for item in slots if item["content"]["problems"][0]["a"] == 11)
    assert edited["content"]["problems"][0]["answer"] == 11 + edited["content"]["problems"][0]["b"]
    assert edited["content"]["total"] == sum(item["answer"] for item in edited["content"]["problems"])

    # What a build reads, and the answer key.
    service.reload_guided_registry()
    runtime = service._category_for_project(book.path).runtime
    runtime._complete(book.path, runtime._meta(book.path))
    assert runtime.blocks.answer("add-up", edited["content"]) == str(edited["content"]["total"])


@pytest.mark.parametrize("assertion", [
    {"type": ["check"]}, {"type": {"calculate": 1}}, {"type": "calculate", "field": ["x"], "formula": 1},
    {"type": "calculate", "field": "total", "formula": ["1"]}, {"type": "calculate", "each": 3,
                                                               "field": "total", "formula": "1"},
    {"type": "check", "rule": 5, "message": ["x"], "each": {"a": 1}},
])
def test_malformed_rules_are_reported_not_crashed_on(assertion):
    package = add_up_package()
    package["rules"]["assertions"].append(assertion)
    with pytest.raises(BlockPackageValidationError):
        validate_block_package(package, available_icons=set(), available_fonts=set())


def test_a_page_that_is_not_plain_json_gets_studios_usual_message():
    from test_format_v2_runtime import runtime
    from workbook_studio.models import StudioError

    package_map = {(name, 1): calculated_book_package(name, size, 10) for name, size in
                   (("quick-practice", "one_fifth"), ("guided-practice", "one_third"),
                    ("project-page", "full"))}
    book = runtime(package_map=package_map)
    with pytest.raises(StudioError) as caught:
        book.blocks.validate("quick-practice", {"instruction": {1, 2}})
    assert caught.value.code == "invalid_block_json"
    with pytest.raises(StudioError) as caught:
        book.blocks.validate("quick-practice", {"instruction": 5})
    assert caught.value.code == "block_schema_error"


def test_the_dot_grid_shows_the_fields_studio_works_out():
    from test_block_grid import _table_package
    from workbook_studio import block_grid

    package = _table_package()
    schema = package["content_schema"]
    schema["properties"]["big"] = {"type": "array", "minItems": 8, "maxItems": 8,
                                   "items": {"type": "string", "minLength": 1, "maxLength": 9}}
    schema["required"].append("big")
    sources = [item for item in package["layout"]["items"] if item.get("source") == "words"]
    assert sources
    for item in sources:
        item["source"] = "big"
    package["rules"]["assertions"].append(
        {"type": "calculate", "field": "big", "formula": "map(words, upper(item))"})
    saved_block = validate_block_package(package)
    normal = saved_block.manifest()["fixtures"]["normal"]
    assert "big" not in normal                                  # kept as the block maker wrote it
    assert "RAKE" in saved_block.render(normal, layout_revision=2)
    previews = block_grid.package_preview(saved_block.manifest())
    assert any("RAKE" in example["svg"] for example in previews)
    assert not any(example["problems"] for example in previews)


# --- stage 4: every rule proves itself, and Block Lab says what is and is not checked ------

def _with(*assertions, package=None):
    package = package or add_up_package()
    package["rules"]["assertions"] += list(assertions)
    return package


def _refusal(package) -> list:
    with pytest.raises(BlockPackageValidationError) as caught:
        validate_block_package(package, available_icons=set(), available_fonts=set())
    return caught.value.diagnostics


def test_a_rule_that_does_not_catch_its_broken_example_is_refused():
    found = _refusal(_with({"type": "check", "rule": "length(question) > 0",
                            "message": "Write a question.", "broken": {"question": "Hi"}}))
    assert [(item.code, item.path) for item in found] == [
        ("rules.check_broken", "$.rules.assertions[3].broken")]
    assert "does not catch its own broken example" in found[0].message
    assert "Studio works out some fields itself" in found[0].message


def test_a_broken_example_must_still_be_valid_content():
    found = _refusal(_with({"type": "check", "rule": "length(problems) <= 4",
                            "message": "At most four sums.", "broken": {"problems": []}}))
    assert any(item.code == "rules.check_broken" and "must still be valid content" in item.message
               for item in found)


def _sad_face_package(check):
    package = feeling_package()
    package["fixtures"]["maximum"]["choices"][3] = "Sad"
    package["rules"]["assertions"] += [check, {
        "type": "calculate", "field": "answer_index",
        "formula": "index_of(choices, first(filter(choices, item == 'Sad')))"}]
    return package


def test_a_rule_whose_broken_example_leaves_nothing_to_work_out_still_proves_itself():
    # "Exactly one choice is Sad" broken leaves no Sad choice to find: Studio cannot
    # work out the answer either, and refuses that page with this rule's message.
    package = _sad_face_package({
        "type": "check", "rule": "count(choices, item == 'Sad') == 1",
        "message": "Exactly one choice is Sad.", "broken": {"choices": ["Happy", "Glad", "Angry"]}})
    saved = validate_block_package(package, **inventory())
    page = {**package["fixtures"]["normal"], "choices": ["Happy", "Glad", "Angry"]}
    with pytest.raises(BlockPackageValidationError) as caught:
        saved.validate_content(page)
    assert "Exactly one choice is Sad." in caught.value.diagnostics[0].message


def test_a_broken_example_that_only_breaks_a_calculation_is_still_refused():
    package = _sad_face_package({
        "type": "check", "rule": "length(question) > 0", "message": "Write a question.",
        "broken": {"choices": ["Happy", "Glad"]}})
    with pytest.raises(BlockPackageValidationError) as caught:
        validate_block_package(package, **inventory())
    assert [(item.code, item.path) for item in caught.value.diagnostics] == [
        ("rules.check_broken", "$.rules.assertions[2].broken")]
    assert "cannot be worked out" in caught.value.diagnostics[0].message


def test_setting_a_field_studio_works_out_does_not_break_anything():
    found = _refusal(_with({"type": "check", "rule": "total <= 160", "message": "Keep it small.",
                            "broken": {"total": 999}}))
    assert any("Studio works out some fields itself" in item.message for item in found)


@pytest.mark.parametrize("check, code", [
    ({"type": "check", "rule": "total < 50", "message": "Small."}, "field.missing"),
    ({"type": "check", "rule": "total < 50", "message": "Small.", "broken": {}}, "rules.check_broken"),
    ({"type": "check", "rule": "total < 50", "message": "Small.", "broken": {"sum": 1}},
     "rules.check_broken"),
    ({"type": "check", "rule": "total < 50", "message": "Small.", "broken": [1]}, "rules.check_broken"),
    ({"type": "review"}, "field.missing"),
    ({"type": "review", "message": ""}, "rules.review_message"),
    ({"type": "review", "message": "Fun.", "rule": "true"}, "field.unknown"),
])
def test_rules_without_a_working_broken_example_or_message_are_refused(check, code):
    assert code in {item.code for item in _refusal(_with(check))}


def test_block_lab_lists_what_studio_checks_works_out_and_cannot_check():
    from workbook_studio.block_checks import NOT_CHECKED, rules_summary

    package = _with({"type": "review", "message": "The sums suit a 6-year-old."},
                    {"type": "nonblank", "field": "question"})
    saved_block = validate_block_package(package, available_icons=set(), available_fonts=set())
    summary = rules_summary(saved_block.manifest())
    assert summary == {
        "checked": ["Keep every sum to 20 or less. (tested: Studio refuses its broken example)",
                    "'question' is not blank."],
        "calculated": ["answer in every item of problems", "total"],
        "review": ["The sums suit a 6-year-old.", NOT_CHECKED],
    }


def test_the_preview_carries_the_rules(tmp_path, monkeypatch):
    from workbook_studio.definitions import default_registry
    from workbook_studio.guided_manager import GuidedManager

    monkeypatch.setattr(GuidedManager, "_proof_block_package", staticmethod(
        lambda package, **_: {"trims": {}, "fixture": "maximum", "age_bands": ["7-9"],
                              "quality": {}, "previews": []}))
    manager = GuidedManager(tmp_path, default_registry())
    preview = manager.preview_block_package(add_up_package())
    assert preview["rules"]["checked"][0].startswith("Keep every sum to 20 or less.")
    assert preview["rules"]["calculated"] == ["answer in every item of problems", "total"]


def test_the_writer_is_told_what_studio_cannot_check():
    from test_format_v2_runtime import runtime

    def reviewed(identifier, size, order):
        payload = calculated_book_package(identifier, size, order).manifest()
        payload["rules"]["assertions"].append({"type": "review", "message": "Be kind and gentle."})
        return validate_block_package(payload, available_icons=set(), available_fonts=set())

    book = runtime(package_map={(name, 1): reviewed(name, size, 10) for name, size in
                                (("quick-practice", "one_fifth"), ("guided-practice", "one_third"),
                                 ("project-page", "full"))})
    notes = writer_notes(book)
    assert "Studio cannot check these, so take extra care with them:\n- guided-practice: Be kind" in notes
