"""What an entry says, as one plain string. Text is rendered here and never read for meaning."""

RICH_MESSAGE_TEXT = "[rich message]"


def render_text(raw: dict[str, object]) -> str:
    """The text of one entry: `text` as it stands, else what `text_entities` renders to, else the placeholder of a rich message."""
    text = raw.get("text")
    if isinstance(text, str):
        return text
    if isinstance(text, list):
        return _render_parts(text)
    entities = raw.get("text_entities")
    if isinstance(entities, list):
        return _render_parts(entities)
    if "rich_message" in raw:
        return RICH_MESSAGE_TEXT
    return ""


def _render_parts(parts: list[object]) -> str:
    """What the parts of a text add up to: each follows the one before, as they split one whole."""
    return "".join(_render_part(part) for part in parts)


def _render_part(part: object) -> str:
    if isinstance(part, str):
        return part
    if isinstance(part, dict):
        return _render_entity(part)
    # Anything else in a text is no part this version reads, so it says nothing.
    return ""


def _render_entity(entity: dict[str, object]) -> str:
    """What one entity contributes: its text as it stands, with a link's target in brackets after it; a type never seen is no different."""
    text = entity.get("text")
    if not isinstance(text, str):
        return ""
    if entity.get("type") == "text_link":
        href = entity.get("href")
        if isinstance(href, str) and href != text:
            return f"{text} ({href})"
    return text
