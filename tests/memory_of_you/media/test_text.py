"""A model's answer or a file's name, tidied for a line (SPEC-telegram-media.md, Task 6): line breaks to spaces, control characters dropped, whitespace collapsed, and a cut at a word's end."""

from memory_of_you.media.text import tidy


def test_line_breaks_become_spaces():
    assert tidy("a\r\nb\nc\rd") == "a b c d"


def test_control_characters_are_dropped():
    assert tidy("a\x00b\x07c\x08d\x7fe") == "abcde"


def test_a_control_character_that_is_whitespace_becomes_a_space():
    assert tidy("a\x1db") == "a b"


def test_whitespace_collapses_to_one_space():
    assert tidy("  a\tb\x0bc \x0c d  ") == "a b c d"


def test_an_answer_of_nothing_tidies_to_nothing():
    assert tidy(" \r\n \x07 ") == ""


def test_a_description_is_cut_to_600_at_a_words_end():
    answer = "word " * 200

    tidied = tidy(answer, 600)

    assert tidied == " ".join(["word"] * 120)
    assert len(tidied) == 599
    assert not tidied.endswith(" ")


def test_a_single_long_word_is_cut_at_the_cap():
    assert tidy("x" * 700, 600) == "x" * 600


def test_a_transcript_is_not_cut():
    transcript = " ".join(["word"] * 200)

    assert tidy(transcript) == transcript
    assert tidy(transcript, 10_000) == transcript


def test_a_name_is_cut_to_120():
    assert tidy("n" * 300, 120) == "n" * 120
    assert tidy("a " * 80, 120) == " ".join(["a"] * 60)
