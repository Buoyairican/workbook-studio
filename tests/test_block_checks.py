import pytest

from workbook_studio.block_checks import RuleError, evaluate, failures, rule_problems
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
])
def test_formulas(rule, expected):
    assert evaluate(rule, CONTENT) is expected


@pytest.mark.parametrize("rule, words", [
    ("sum(numbers) ==", "stops too early"),
    ("sum(numbers) total", "did not expect more"),
    ("total ; 1", "does not understand ';'"),
    ("x" * 501, "at most 500"),
    ("(" * 60 + "1" + ")" * 60, "nested too deeply"),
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
     "message": "The answer must be one of the choices."},
    {"type": "check", "each": "choices", "rule": "not contains(item, '?')",
     "message": "A choice is an answer, not a question."},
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
    messages = [item.message for item in caught.value.diagnostics]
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
    assert any("or check" in item.message for item in caught.value.diagnostics)


def test_block_prompt_teaches_checks():
    prompt = build_block_ai_prompt(block_id="sum-it", label="Sum It", goal="Add numbers.",
                                   size="one_third", trims=["6x9"])
    assert "- check: {type, rule, message, each?}" in prompt
    assert "cv_pattern(text)" in prompt


def test_a_pasted_batch_that_breaks_a_check_is_refused_with_its_message():
    import copy

    from test_format_v2_runtime import complete_plan, content_for, package_payload, runtime
    from workbook_studio.models import StudioError

    def checked(identifier, size, order):
        payload = package_payload(identifier, size, order)
        payload["rules"]["assertions"].append(
            {"type": "check", "rule": "length(words(instruction)) <= 6",
             "message": "Keep the instruction to six words or fewer."})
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
    assert "- Keep the instruction to six words or fewer." in book.blocks.definition("quick-practice").prompt_contract
