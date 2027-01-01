"""The step: one pass over a reading, in its order (SPEC-telegram-media.md, Behaviours 3 to 9, 14 and 20 to 22; decisions 1, 6, 8, 9, 11, 13, 14 and 15).

A document on every run, a voice note and a photo only for a message the
coverage does not hold; every line with its text after the bracket word it
begins with; a cache so no model is called twice. Nothing the step returns,
prints or journalls holds a path, a name or a text: ids and counts alone.
"""

import asyncio
import os
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from memory_of_you.files import Skipped, kind_of, read_file
from memory_of_you.files.text_file import FileText, split
from memory_of_you.ingest.source import Reading
from memory_of_you.media import Left, MediaError
from memory_of_you.media.cache import MediaCache, text_key
from memory_of_you.media.documents import NAME_MAX_CHARS, conversation
from memory_of_you.media.files import image_type, read_medium
from memory_of_you.media.paths import medium_path
from memory_of_you.media.text import tidy
from memory_of_you.media.vision import PROMPT_VERSION, ollama
from memory_of_you.media.voice import ENGINE_HINT, VoiceReader
from memory_of_you.telegram_export import Export
from memory_of_you.telegram_export.model import Message

if TYPE_CHECKING:
    from memory_of_you.ingest.settings import IngestSettings

# The cache lives beside the journal, under the data directory.
CACHE_FILE = "media-cache.db"
# The one media_type a message with a file key is read for; every other kind
# of document keeps its line as it is, and is counted by nothing.
VOICE_MEDIA_TYPE = "voice_message"
# The type a photo's first bytes name, as the data url names it for the model.
IMAGE_MIME = {
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
}


@dataclass(frozen=True, slots=True)
class MediaAccount:
    """What the step did, by counts alone: no path, no name, no text."""

    documents: int = 0  # read into a conversation
    pieces: int = 0
    episodes: int = 0  # the documents' episodes, a real run
    episodes_done: int = 0
    episodes_failed: int = 0
    documents_not_read: Mapping[str, int] = field(default_factory=dict)
    voice_notes: int = 0  # transcribed; to read in a dry run
    voice_seconds: int = 0
    voice_cut: int = 0  # cut at the cap
    voice_not_read: Mapping[str, int] = field(default_factory=dict)
    photos: int = 0  # described; to read in a dry run
    photos_not_read: Mapping[str, int] = field(default_factory=dict)
    to_read: bool = False  # a dry run counts what a real run would read


@dataclass(frozen=True, slots=True)
class MediaResult:
    """The stream with the documents and the media text, and what the step did."""

    reading: Reading
    account: MediaAccount


class MediaReader:
    """The step a source with media carries: the fakes of the tests stand in through its four factories."""

    def __init__(
        self,
        *,
        read_text: Callable[..., FileText] = read_file,
        cut_text: Callable[..., list[str]] = split,
        voice: Callable[..., object] = VoiceReader,
        describer: Callable[..., object] = ollama,
    ) -> None:
        self._read_text = read_text
        self._cut_text = cut_text
        self._voice_factory = voice
        self._describer_factory = describer

    async def read(
        self,
        folder: Path,
        reading: Reading,
        settings: "IngestSettings",
        *,
        covered: Mapping[int, Counter[int]] | None,
        read: bool = True,
    ) -> MediaResult:
        """One pass over the reading: documents first, on every run, then the voice notes and the photos of the messages the coverage does not hold. `covered` `None` reads nothing, adds nothing and changes no line (Behaviour 18)."""
        if covered is None:
            return MediaResult(reading, MediaAccount())
        step = _Step(self, folder, reading, settings, covered, read)
        await step.open_cache()
        await step.documents()
        await step.media()
        return step.result()


@dataclass
class _Counts:
    """What one pass did, while it runs; the account is built from it, sorted."""

    documents: int = 0
    pieces: int = 0
    documents_not_read: dict[str, int] = field(default_factory=dict)
    voice_notes: int = 0
    voice_seconds: int = 0
    voice_cut: int = 0
    voice_not_read: dict[str, int] = field(default_factory=dict)
    photos: int = 0
    photos_not_read: dict[str, int] = field(default_factory=dict)
    to_read: bool = False

    def count(self, bucket: dict[str, int], reason: str) -> None:
        bucket[reason] = bucket.get(reason, 0) + 1


class _Step:
    """One pass, with its working copy of the stream and its lazy cache, engine and client."""

    def __init__(
        self,
        reader: MediaReader,
        folder: Path,
        reading: Reading,
        settings: "IngestSettings",
        covered: Mapping[int, Counter[int]],
        read: bool,
    ) -> None:
        self._reader = reader
        self._folder = folder
        self._reading = reading
        self._settings = settings
        self._covered = covered
        self._read = read
        self._chats = list(reading.export.chats)
        self._messages = {
            chat.id: tuple(reading.export.messages(chat.id))
            for chat in reading.export.chats
        }
        self._claimed = {chat.id for chat in reading.export.chats}
        self._conversations: dict[str, int] = {}  # a path, to the id it became
        self._total = 0
        self.counts = _Counts()
        self._cache: MediaCache | None = None
        self._voice_instance = None
        self._describer_instance = None
        self._speech_digests: str | None = None

    async def open_cache(self) -> None:
        """The cache at the start of the step, before a document is read: a real run's is made on first use, a dry run's is read-only and none at all when it cannot be opened."""
        path = self._settings.data_dir / CACHE_FILE
        if not self._read:
            if not path.is_file():
                return
            try:
                self._cache = MediaCache(path, read_only=True)
            except MediaError:
                self._cache = None
            return
        self._cache = MediaCache(path)

    async def documents(self) -> None:
        """Every document of the stream, on every run: the file read and cut, or counted under its reason, and the name on the line either way."""
        for chat in list(self._chats):
            for message in self._messages[chat.id]:
                media = message.media
                if media is not None and media.key == "file" and not message.media_type:
                    await self._document(message, media)

    async def media(self) -> None:
        """The voice notes and the photos of the stream, one at a time, in its order."""
        for chat in list(self._chats):
            for message in self._messages[chat.id]:
                media = message.media
                if media is None:
                    continue
                if media.key == "file" and message.media_type == VOICE_MEDIA_TYPE:
                    await self._voice(message, media)
                elif media.key == "photo":
                    await self._photo(message, media)

    def result(self) -> MediaResult:
        """The stream with the documents' conversations and the new lines, and the account, its counts sorted by name."""
        export = Export.of(self.reading_owner(), self._chats, self._messages)
        reading = Reading(
            export,
            self._reading.account,
            self._reading.read_with,
        )
        account = MediaAccount(
            documents=self.counts.documents,
            pieces=self.counts.pieces,
            documents_not_read=_sorted(self.counts.documents_not_read),
            voice_notes=self.counts.voice_notes,
            voice_seconds=self.counts.voice_seconds,
            voice_cut=self.counts.voice_cut,
            voice_not_read=_sorted(self.counts.voice_not_read),
            photos=self.counts.photos,
            photos_not_read=_sorted(self.counts.photos_not_read),
            to_read=self.counts.to_read,
        )
        return MediaResult(reading, account)

    def reading_owner(self) -> int | None:
        return self._reading.export.owner_id

    # ---- Documents ----

    async def _document(self, message: Message, media) -> None:
        name = None if media.name is None else _tidied_name(media.name)
        line = _after_bracket(message.text, name)
        if media.path in self._conversations:
            # One conversation, the first message's: the name alone goes on the line.
            self._set_line(message, line)
            return
        try:
            medium = medium_path(self._folder, media.path)
        except Left as left:
            self.counts.count(self.counts.documents_not_read, left.reason)
            self._set_line(message, line)
            return
        kind = kind_of(media.path)
        if kind is None:
            self.counts.count(self.counts.documents_not_read, "other kind")
            self._set_line(message, line)
            return
        size = await asyncio.to_thread(os.lstat, medium)
        if self._total + size.st_size > self._settings.files_max_total_bytes:
            self.counts.count(self.counts.documents_not_read, "over the total")
            self._set_line(message, line)
            return
        try:
            file_text = await asyncio.to_thread(
                self._reader._read_text, medium, kind, self._settings
            )
        except Skipped as skipped:
            self.counts.count(self.counts.documents_not_read, skipped.reason)
            self._set_line(message, line)
            return
        if not file_text.text.strip():
            self.counts.count(self.counts.documents_not_read, "no text")
            self._set_line(message, line)
            return
        chat, messages = conversation(message, file_text, self._settings)
        if chat.id in self._claimed:
            raise MediaError(
                "MEDIA_ID_CLASH",
                "Two conversations would share one id",
                "The id is the first bytes of a path's digest; nothing was written",
            )
        self._claimed.add(chat.id)
        self._conversations[media.path] = chat.id
        self._chats.append(chat)
        self._messages[chat.id] = tuple(messages)
        self._total += size.st_size
        self.counts.documents += 1
        self.counts.pieces += len(messages)
        self._set_line(message, line)

    # ---- Voice notes and photos ----

    def _held(self, message: Message) -> bool:
        """Whether the coverage holds the message: nothing of it is opened."""
        held = self._covered.get(message.chat_id)
        return held is not None and held[message.id] > 0

    async def _voice(self, message: Message, media) -> None:
        if self._held(message):
            self.counts.count(self.counts.voice_not_read, "in the graph")
            return
        try:
            medium_path(self._folder, media.path)
            read = await asyncio.to_thread(
                read_medium, self._folder, media.path, self._settings
            )
        except Left as left:
            self.counts.count(self.counts.voice_not_read, left.reason)
            return
        if not read.data.startswith(b"OggS"):
            self.counts.count(self.counts.voice_not_read, "not Ogg")
            return
        health = self._voice_reader().state()
        if health.state == "OFF":
            self.counts.count(self.counts.voice_not_read, "speech off")
            return
        cap = self._settings.media_voice_max_seconds
        over = media.duration is not None and media.duration > cap
        if health.state == "NOT_READY":
            if self._read:
                raise MediaError(
                    "MEDIA_ENGINE_FAILED",
                    "The speech engine is not set up",
                    ENGINE_HINT,
                )
            self._to_read_voice(media, cap, over)
            return
        key = text_key("voice", await self._speech_reader(), read.sha256)
        text = await self._cached(key)
        if text is None:
            if not self._read:
                self._to_read_voice(media, cap, over)
                return
            try:
                text = await self._voice_reader().transcribe(
                    read.data, seconds=media.duration
                )
            except Left as left:
                self.counts.count(self.counts.voice_not_read, left.reason)
                return
            self._keep(key, text)
        self.counts.voice_notes += 1
        self.counts.voice_seconds += media.duration or 0
        if over:
            self.counts.voice_cut += 1
        self._set_line(message, _after_bracket(message.text, text))

    async def _photo(self, message: Message, media) -> None:
        if self._held(message):
            self.counts.count(self.counts.photos_not_read, "in the graph")
            return
        try:
            medium_path(self._folder, media.path)
            read = await asyncio.to_thread(
                read_medium, self._folder, media.path, self._settings
            )
        except Left as left:
            self.counts.count(self.counts.photos_not_read, left.reason)
            return
        if not self._settings.media_vision_model:
            self.counts.count(self.counts.photos_not_read, "off")
            return
        named = image_type(read.data)
        if named is None:
            self.counts.count(self.counts.photos_not_read, "format")
            return
        key = text_key(
            "photo",
            f"{self._settings.media_vision_model}:{PROMPT_VERSION}",
            read.sha256,
        )
        text = await self._cached(key)
        if text is None:
            if not self._read:
                self._to_read_photo()
                return
            try:
                text = await self._describer().describe(read.data, IMAGE_MIME[named])
            except Left as left:
                self.counts.count(self.counts.photos_not_read, left.reason)
                return
            self._keep(key, text)
        self.counts.photos += 1
        self._set_line(message, _after_bracket(message.text, text))

    def _to_read_voice(self, media, cap: int, over: bool) -> None:
        self.counts.to_read = True
        self.counts.voice_notes += 1
        self.counts.voice_seconds += media.duration or 0
        if over:
            self.counts.voice_cut += 1

    def _to_read_photo(self) -> None:
        self.counts.to_read = True
        self.counts.photos += 1

    # ---- The lazy parts ----

    def _voice_reader(self):
        if self._voice_instance is None:
            self._voice_instance = self._reader._voice_factory(self._settings)
        return self._voice_instance

    def _describer(self):
        if self._describer_instance is None:
            self._describer_instance = self._reader._describer_factory(self._settings)
        return self._describer_instance

    async def _speech_reader(self) -> str:
        """What read a voice note: the digest of each of the three speech model files, read once a run."""
        if self._speech_digests is None:

            def digests() -> str:
                parts = []
                for path in (
                    self._settings.speech_encoder,
                    self._settings.speech_decoder,
                    self._settings.speech_tokens,
                ):
                    try:
                        parts.append(sha256(path.read_bytes()).hexdigest())
                    except OSError:
                        raise MediaError(
                            "MEDIA_ENGINE_FAILED",
                            "The speech engine cannot be read",
                            ENGINE_HINT,
                        ) from None
                return ":".join(parts)

            self._speech_digests = await asyncio.to_thread(digests)
        return self._speech_digests

    async def _cached(self, key: str) -> str | None:
        if self._cache is None:
            return None
        return await asyncio.to_thread(self._cache.get, key)

    def _keep(self, key: str, text: str) -> None:
        """The text under its key, after the read; a row that cannot be written changes nothing."""
        if self._cache is not None:
            self._cache.put(key, text)

    # ---- Lines ----

    def _set_line(self, message: Message, text: str) -> None:
        if text == message.text:
            return
        replaced = replace(message, text=text)
        chat = self._messages[message.chat_id]
        self._messages[message.chat_id] = tuple(
            replaced if item is message else item for item in chat
        )


def _sorted(counts: dict[str, int]) -> dict[str, int]:
    return dict(sorted(counts.items()))


def _tidied_name(name: str) -> str:
    return tidy(name, NAME_MAX_CHARS)


def _after_bracket(text: str, insertion: str | None) -> str:
    """The line with the text after the bracket word it begins with; nothing to insert leaves the line as it was."""
    if not insertion:
        return text
    end = text.find("]")
    if end == -1:
        return text
    return f"{text[: end + 1]} {insertion}{text[end + 1 :]}"
