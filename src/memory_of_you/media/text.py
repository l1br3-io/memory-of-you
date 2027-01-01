"""A model's answer or a file's name, tidied for a line (SPEC-telegram-media.md, Behaviours 5 and 13).

What a model wrote is untrusted text: it is tidied before it reaches a
message, so it carries no line break, no control character and no run of
whitespace that could break the body's form.
"""

import unicodedata


def tidy(text: str, max_chars: int | None = None) -> str:
    """`text` on one line: every line break and run of whitespace to one space, every control character dropped; with `max_chars`, cut at a word's end, to at most that many characters."""
    tidied = " ".join("".join(ch for ch in text if not _control(ch)).split())
    if max_chars is not None:
        tidied = _cut_to(tidied, max_chars)
    return tidied


def _control(ch: str) -> bool:
    """Whether a character is a control character and no whitespace: a line break is whitespace, and becomes a space."""
    return unicodedata.category(ch) == "Cc" and not ch.isspace()


def _cut_to(text: str, max_chars: int) -> str:
    """`text` cut to at most `max_chars`, at a word's end when there is one before the cap, else at the cap itself."""
    if len(text) <= max_chars:
        return text
    end = text.rfind(" ", 0, max_chars)
    return text[:end] if end != -1 else text[:max_chars]
