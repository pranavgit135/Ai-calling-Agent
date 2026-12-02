"""Local-only settings for the Geo Softech calling prototype.

The servers here stay on this computer. Do not point them at a public host.
"""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
STATIC_DIR = BASE_DIR / "static"

HOST = "127.0.0.1"
PORT = 8000

OLLAMA_BASE_URL = "http://127.0.0.1:11434"
OLLAMA_MODEL = "qwen2.5:1.5b"
OLLAMA_TIMEOUT_SECONDS = 90
OLLAMA_HEALTH_TIMEOUT_SECONDS = 2.5
OLLAMA_KEEP_ALIVE = "10m"
OLLAMA_NUM_CTX = 2048
OLLAMA_NUM_PREDICT = 140

WHISPER_MODEL_SIZE = "base"
WHISPER_DEVICE = "cpu"
WHISPER_COMPUTE_TYPE = "int8"
WHISPER_CPU_THREADS = 2

SUPPORTED_LANGUAGES = {
    "en": "English",
    "hi": "Hindi",
    "mr": "Marathi",
}

MAX_AUDIO_BYTES = 8 * 1024 * 1024
MAX_HISTORY_MESSAGES = 10
MAX_CONVERSATIONS = 20
MIN_LANGUAGE_PROBABILITY = 0.10
MIN_AUDIO_BYTES = 1000

ALLOWED_AUDIO_SUFFIXES = {
    ".wav",
    ".webm",
    ".ogg",
    ".mp3",
    ".m4a",
    ".mp4",
    ".flac",
    ".mpeg",
    ".mpga",
}

CONTENT_TYPE_SUFFIXES = {
    "audio/wav": ".wav",
    "audio/wave": ".wav",
    "audio/x-wav": ".wav",
    "audio/webm": ".webm",
    "video/webm": ".webm",
    "audio/ogg": ".ogg",
    "application/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/flac": ".flac",
    "audio/x-flac": ".flac",
    "application/octet-stream": ".wav",
}
