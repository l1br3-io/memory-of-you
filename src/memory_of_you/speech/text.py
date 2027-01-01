"""The transcript's check: model output is untrusted text, and it is checked before the page sees it."""

import unicodedata

# The question's limit, as api/schemas.py has it. A test pins the two equal,
# so the transcript a field can hold is the question it can be asked with.
QUESTION_MAX_CHARS = 500


def clean(text: str) -> str:
    """Trim the transcript, turn each run of whitespace into one space, drop every control character, and cut it to `QUESTION_MAX_CHARS`.

    Nothing is added and nothing is refused for what it says: silence cleans
    to the empty string, which is a legitimate outcome and not a failure.

    The whitespace controls (`\\n`, `\\t` and their kind) are themselves in
    the control category, and they are kept: they take part in the run that
    becomes one space. Only the controls that are not whitespace are dropped.
    """
    kept = "".join(
        character
        for character in text
        if character.isspace() or unicodedata.category(character) != "Cc"
    )
    return " ".join(kept.split())[:QUESTION_MAX_CHARS]
