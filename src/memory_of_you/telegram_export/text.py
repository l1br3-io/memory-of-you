"""What an entry says, as one plain string. Text is rendered here and never read for meaning."""

RICH_MESSAGE_TEXT = "[rich message]"

# The key that marks each kind of media, with the word it stands as. A file
# stands apart, as its word is its `media_type` when it has one.
MEDIA = (
    ("photo", "photo"),
    ("contact_information", "contact"),
    ("location_information", "location"),
    ("poll", "poll"),
    ("game_title", "game"),
    ("invoice_information", "invoice"),
    ("todo_list", "todo list"),
    ("giveaway_information", "giveaway"),
    ("giveaway_results", "giveaway"),
)


def message_text(raw: dict[str, object]) -> str:
    """What one message says: the word its media stands as in front of its text, or its text alone when it has none."""
    return " ".join(part for part in (_media_word(raw), render_text(raw)) if part)


def service_line(raw: dict[str, object]) -> str:
    """What one service entry says: its action and who did it, the members after them, or its information text when it names no action."""
    action = string_of(raw, "action")
    if action is None:
        return f"[service: {string_of(raw, 'information_text') or ''}]"
    line = f"[service: {action}"
    # The exporter writes several actions with no actor, so the actor has a part only when there is one.
    actor = string_of(raw, "actor")
    if actor is not None:
        line += f" by {actor}"
    members = raw.get("members")
    if isinstance(members, list):
        names = [member for member in members if isinstance(member, str)]
        if names:
            line += ": " + ", ".join(names)
    return line + "]"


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


def _media_word(raw: dict[str, object]) -> str:
    """The bracketed word a message's media stands as, and nothing for a message with none; what a path says is never read."""
    if "file" in raw:
        media_type = string_of(raw, "media_type")
        return f"[{media_type}]" if media_type else "[file]"
    return next((f"[{word}]" for key, word in MEDIA if key in raw), "")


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


def string_of(holder: dict[str, object], key: str) -> str | None:
    """A string the holder may carry; absent or of another type reads as absent."""
    value = holder.get(key)
    return value if isinstance(value, str) else None
