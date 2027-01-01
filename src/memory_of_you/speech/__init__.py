"""The speech package: a question asked by speaking, transcribed on this machine."""

from memory_of_you.speech.engine import Recognizer, RecognizerFactory, whisper
from memory_of_you.speech.settings import SpeechHealth, SpeechSettings, SpeechState
from memory_of_you.speech.text import QUESTION_MAX_CHARS, clean
from memory_of_you.speech.transcriber import SpeechError, Transcriber

__all__ = [
    "QUESTION_MAX_CHARS",
    "Recognizer",
    "RecognizerFactory",
    "SpeechError",
    "SpeechHealth",
    "SpeechSettings",
    "SpeechState",
    "Transcriber",
    "clean",
    "whisper",
]
