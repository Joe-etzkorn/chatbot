from autotyper.text.sanitizer import (
    Category,
    Finding,
    clean,
    default_fixes,
    resolve_blocking,
    scan,
)


def ascii_only(char: str) -> bool:
    return char.isascii() and char.isprintable()


def only(findings: tuple[Finding, ...]) -> Finding:
    assert len(findings) == 1
    return findings[0]


def test_plain_text_and_code_are_clean() -> None:
    text = "def f(x):\n\treturn x + 1  # ok\n\nHello, world!"
    assert scan(text, code=False, can_type=ascii_only).is_clean
    assert scan("def f():\n    return 1\n", code=True, can_type=ascii_only).is_clean


def test_acceptance_sample_is_flagged_at_exact_positions() -> None:
    text = (
        "zero\u200bwidth\n"
        "no\u00a0break\n"
        "\ufeffbom\n"
        "x\u202ey\n"
        "\u201cquoted\u201d\n"
        "p\u0430ypal"
    )
    report = scan(text, code=False)
    by_category = {f.category: f for f in report.findings if f.category is not Category.TYPOGRAPHIC}

    invisible = report.of(Category.INVISIBLE)
    assert [(f.line, f.column, f.text) for f in invisible] == [(1, 5, "\u200b"), (3, 1, "\ufeff")]
    assert (
        by_category[Category.UNUSUAL_SPACE].line,
        by_category[Category.UNUSUAL_SPACE].column,
    ) == (
        2,
        3,
    )
    assert (by_category[Category.BIDI].line, by_category[Category.BIDI].column) == (4, 2)
    assert [(f.line, f.column) for f in report.of(Category.TYPOGRAPHIC)] == [(5, 1), (5, 8)]
    lookalike = only(report.of(Category.LOOKALIKE))
    assert (lookalike.line, lookalike.column, lookalike.replacement) == (6, 2, "a")


def test_default_clean_fixes_everything_except_flag_only_lookalikes() -> None:
    text = "zero\u200bwidth no\u00a0break \ufeffbom x\u202ey \u201cq\u201d p\u0430ypal"
    result = clean(text, default_fixes(code=False), code=False)
    assert result.text == 'zerowidth no break bom xy "q" p\u0430ypal'
    assert result.changes[Category.INVISIBLE] == 2
    assert result.changes[Category.BIDI] == 1
    assert result.changes[Category.UNUSUAL_SPACE] == 1
    assert result.changes[Category.TYPOGRAPHIC] == 2
    assert Category.LOOKALIKE not in result.changes
    remaining = scan(result.text, code=False)
    assert remaining.counts() == {Category.LOOKALIKE: 1}


def test_lookalikes_are_replaced_when_selected() -> None:
    result = clean("p\u0430yp\u0430l \u041erder", {Category.LOOKALIKE}, code=False)
    assert result.text == "paypal Order"


def test_pure_cyrillic_words_are_not_lookalikes() -> None:
    report = scan("\u043f\u0440\u0438\u0432\u0435\u0442 world", code=False)
    assert report.is_clean


def test_untypeable_characters_block_and_fold_to_ascii() -> None:
    report = scan("caf\u00e9 \u4e2d", code=False, can_type=ascii_only)
    assert report.blocking
    accent, han = report.of(Category.UNTYPEABLE)
    assert (accent.replacement, han.replacement) == ("e", "")
    result = clean("caf\u00e9 \u4e2d", {Category.UNTYPEABLE}, code=False, can_type=ascii_only)
    assert result.text == "cafe "
    assert not scan(result.text, code=False, can_type=ascii_only).blocking


def test_uncleaned_untypeable_lookalike_still_blocks() -> None:
    report = scan("p\u0430ypal", code=False, can_type=ascii_only)
    finding = only(report.findings)
    assert finding.category is Category.LOOKALIKE
    assert finding.blocks
    assert report.blocking


def test_newlines_and_tabs_never_block() -> None:
    assert not scan("a\n\tb", code=True, can_type=ascii_only).blocking


def test_control_characters_and_crlf() -> None:
    text = "one\r\ntwo\x07three\rfour\u2028five"
    report = scan(text, code=False)
    assert len(report.of(Category.CONTROL)) == 4
    result = clean(text, {Category.CONTROL}, code=False)
    assert result.text == "one\ntwothreefour\nfive"


def test_typographic_replacements() -> None:
    result = clean("\u2018a\u2019 \u2013 \u2014 \u2026 \u2212", {Category.TYPOGRAPHIC}, code=False)
    assert result.text == "'a' - -- ... -"


def test_trailing_whitespace_and_mixed_indent_only_in_code_mode() -> None:
    text = "def f():  \n \tx = 1\n\t\n"
    assert scan(text, code=False).is_clean

    report = scan(text, code=True)
    trailing = report.of(Category.TRAILING_WHITESPACE)
    assert [(f.line, f.column, f.text) for f in trailing] == [(1, 9, "  "), (3, 1, "\t")]
    mixed = only(report.of(Category.MIXED_INDENT))
    assert (mixed.line, mixed.text, mixed.replacement) == (2, " \t", None)

    result = clean(text, default_fixes(code=True), code=True)
    assert result.text == "def f():\n \tx = 1\n\n"
    assert scan(result.text, code=True).counts() == {Category.MIXED_INDENT: 1}


def test_trailing_whitespace_left_by_other_fixes_is_removed_too() -> None:
    result = clean("x = 1 \u00a0\nend", default_fixes(code=True), code=True)
    assert result.text == "x = 1\nend"


def test_clean_is_idempotent() -> None:
    text = "a\u200b\u00a0b\u201c \nc\u2014d  \n"
    once = clean(text, default_fixes(code=True), code=True).text
    twice = clean(once, default_fixes(code=True), code=True)
    assert twice.text == once
    assert not twice.changes


def test_default_fixes_by_mode() -> None:
    assert Category.TRAILING_WHITESPACE in default_fixes(code=True)
    assert Category.TRAILING_WHITESPACE not in default_fixes(code=False)
    for mode in (True, False):
        fixes = default_fixes(code=mode)
        assert Category.LOOKALIKE not in fixes
        assert Category.UNTYPEABLE not in fixes
        assert Category.MIXED_INDENT not in fixes


def test_finding_descriptions_and_labels() -> None:
    finding = only(scan("a\u200bb", code=False).findings)
    assert finding.description == "U+200B ZERO WIDTH SPACE"
    assert Category.INVISIBLE.label
    trailing = only(scan("a   \n", code=True).findings)
    assert trailing.description == "3 characters"


BLOCKED = "caf\u00e9 no\u00a0break p\u0430ypal \u4e2d \u201cq\u201d ok"


def test_resolve_blocking_replaces_with_typeable_text() -> None:
    result = resolve_blocking(BLOCKED, code=False, can_type=ascii_only, replace=True)
    assert result.text == 'cafe no break paypal  "q" ok'
    assert not scan(result.text, code=False, can_type=ascii_only).blocking
    assert result.changes == {
        Category.UNTYPEABLE: 2,
        Category.UNUSUAL_SPACE: 1,
        Category.LOOKALIKE: 1,
        Category.TYPOGRAPHIC: 2,
    }


def test_resolve_blocking_can_remove_instead() -> None:
    result = resolve_blocking(BLOCKED, code=False, can_type=ascii_only, replace=False)
    assert result.text == "caf nobreak pypal  q ok"
    assert not scan(result.text, code=False, can_type=ascii_only).blocking


def test_resolve_blocking_leaves_typeable_findings_alone() -> None:
    text = "a\u200bb   \n"
    result = resolve_blocking(text, code=True, can_type=lambda c: True, replace=True)
    assert result.text == text
    assert not result.changes


def test_lines_indented_against_the_file_style_are_mixed() -> None:
    text = "def total(items):\n    result = 0\n\tresult += 1\n    return result\n"
    mixed = scan(text, code=True).of(Category.MIXED_INDENT)
    assert [(f.line, f.text) for f in mixed] == [(3, "\t")]

    tabs_win = "a:\n\tb\n\tc\n    d\n"
    assert [f.line for f in scan(tabs_win, code=True).of(Category.MIXED_INDENT)] == [4]

    tie = "a:\n\tb\n    c\n"
    assert [f.line for f in scan(tie, code=True).of(Category.MIXED_INDENT)] == [2]

    consistent = "a:\n\tb\n\t\tc\n"
    assert not scan(consistent, code=True).of(Category.MIXED_INDENT)
    assert not scan(text, code=False).of(Category.MIXED_INDENT)
