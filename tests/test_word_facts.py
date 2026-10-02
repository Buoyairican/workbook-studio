"""Stage 3: what Studio knows about English words, for the rules blocks carry."""
import pytest

from workbook_studio import word_facts
from workbook_studio.block_checks import RuleError, evaluate, rule_problems
from workbook_studio.block_packages import BlockPackageValidationError, validate_block_package

from test_block_packages import feeling_package, inventory


@pytest.mark.parametrize("text, expected", [
    ("cat", True), ("Cat", True), ("don’t", True), ("dog's", True), ("ice-cream", True),
    ("butterfly wings", True), ("colour", True), ("zab", False), ("mip", False), ("", False),
    ("10", False), ("Sam", False),
])
def test_real_words(text, expected):
    assert word_facts.is_word(text) is expected


def test_how_common_a_word_is():
    assert word_facts.word_level("the cat") == 10
    assert 10 < word_facts.word_level("aardvark") <= 70
    assert word_facts.word_level("cat aardvark") == word_facts.word_level("aardvark")
    assert word_facts.word_level("zab") == word_facts.UNKNOWN_LEVEL


@pytest.mark.parametrize("text, count", [
    ("cat", 1), ("happy", 2), ("butterfly", 3), ("cake", 1), ("table", 2), ("zab", 1),
    ("zabbit", 2), ("big red ball", 3),
])
def test_syllables(text, count):
    assert word_facts.syllables(text) == count


@pytest.mark.parametrize("first, second, expected", [
    ("cat", "hat", True), ("cake", "break", True), ("moon", "spoon", True), ("cat", "dog", False),
    ("cat", "cat", False), ("zab", "cab", True), ("red ball", "tall", True), ("bear", "hair", True),
])
def test_rhymes(first, second, expected):
    assert word_facts.rhymes(first, second) is expected


@pytest.mark.parametrize("text, expected", [
    ("cat", ["short a"]), ("bed", ["short e"]), ("pig", ["short i"]), ("hot", ["short o"]),
    ("dog", ["short o"]), ("cup", ["short u"]), ("cake", ["long a"]), ("tree", ["long e"]),
    ("kite", ["long i"]), ("boat", ["long o"]), ("cute", ["long u"]), ("moon", ["long oo"]),
    ("book", ["short oo"]), ("car", ["ar"]), ("fork", ["or"]), ("bird", ["er"]),
    ("saw", ["aw"]), ("cow", ["ow"]), ("boy", ["oy"]), ("happy", ["short a", "long e"]),
    ("zab", ["short a"]), ("mipe", ["long i"]),
])
def test_vowel_sounds(text, expected):
    assert word_facts.vowel_sounds(text) == expected


def test_sounds_and_what_studio_cannot_know():
    assert word_facts.sounds("ship") == ["SH", "IH", "P"]
    with pytest.raises(word_facts.WordError, match="does not know how 'zab' sounds"):
        word_facts.sounds("zab")
    with pytest.raises(word_facts.WordError, match="does not know how 'zoobaloo' sounds"):
        word_facts.vowel_sounds("zoobaloo")


@pytest.mark.parametrize("word, picture, expected", [
    ("apple", "red-apple", True), ("apples", "red-apple", True), ("red apple", "red-apple", True),
    ("Apple!", "apple", True), ("berries", "berry", True), ("dog", "red-apple", False),
    ("pear", "apple-2", False), ("apple", "apple-2", True),
])
def test_words_that_name_a_picture(word, picture, expected):
    assert word_facts.names_picture(word, picture) is expected


def test_word_helpers_in_formulas():
    content = {"words": ["cat", "hat", "zab"], "left": "cake", "right": "lake"}
    assert evaluate("all(words, 'short a' in vowel_sounds(item))", content) is True
    assert evaluate("count(words, is_word(item))", content) == 2
    assert evaluate("rhymes(left, right) and syllables(left) == 1", content) is True
    assert evaluate("first(sounds('ship')) == 'SH'", content) is True
    assert evaluate("picture_words('red-apple')", content) == ["red", "apple", "red apple"]
    with pytest.raises(RuleError, match="does not know how 'zab' sounds"):
        evaluate("sounds('zab')", content)
    assert rule_problems("rhymes(left)", set(content))       # wrong number of values


def test_a_block_whose_answer_must_name_its_picture():
    package = feeling_package()
    package["rules"]["assertions"].append(
        {"type": "check", "rule": "names_picture(choices[answer_index], face_icon)",
         "message": "The right answer must name the face.", "broken": {"answer_index": 0}})
    package["fixtures"]["maximum"]["choices"][3] = "Happy"
    saved = validate_block_package(package, **inventory())
    page = {**package["fixtures"]["normal"], "answer_index": 0}          # "Happy" for a sad face
    with pytest.raises(BlockPackageValidationError) as caught:
        saved.validate_content(page)
    assert "The right answer must name the face." in caught.value.diagnostics[0].message

    package["fixtures"]["maximum"]["choices"][3] = "D" * 40
    with pytest.raises(BlockPackageValidationError) as caught:
        validate_block_package(package, **inventory())
    assert any(item.path == "$.fixtures.maximum.rules[2]" for item in caught.value.diagnostics)


def test_the_word_data_carries_its_licences():
    notice = (word_facts.DATA.parent / "LICENSE.txt").read_text(encoding="utf-8")
    assert "Kevin Atkinson" in notice and "Carnegie Mellon University" in notice
    assert len(word_facts._table()) > 100_000
