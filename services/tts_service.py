"""Local speech output for Hindi, Marathi, and English.

Indic-Speak and Indic Parler-TTS were checked against their published model
cards and are not loaded: their weights do not fit this 8 GB computer once
Windows, Whisper, and Ollama are running. Playback uses an installed Windows
voice when one matches the language. Otherwise the browser speaks, and that
browser voice is never described as an AI4Bharat voice.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import threading
import time
import uuid
import wave
from pathlib import Path

from config import SUPPORTED_LANGUAGES, TEMP_DIR
from services.errors import ServiceError

logger = logging.getLogger("calling_agent.tts")

TTS_CACHE_DIR = TEMP_DIR / "tts-cache"
TTS_CACHE_LIMIT = 20
TTS_TIMEOUT_SECONDS = 45
VOICE_CACHE_SECONDS = 60
CREATE_NO_WINDOW = 0x08000000

NEURAL_ENGINES = [
    {
        "id": "indic-parler-tts",
        "name": "AI4Bharat Indic Parler-TTS",
        "repository": "ai4bharat/indic-parler-tts",
        "loaded": False,
        "license": "Apache-2.0",
        "disk_gb": 3.8,
        "parameters": "938 million, float32",
        "languages": ["hi", "mr", "en"],
        "named_speakers": {
            "hi": ["Rohit", "Divya", "Aman", "Rani"],
            "mr": ["Sanjay", "Sunita", "Nikhil", "Radha", "Varun", "Isha"],
            "en_recommended": ["Thoma", "Mary"],
        },
        "gender_labels": (
            "The model card names speakers and shows pronouns in a few caption examples. "
            "It does not publish a gender for every speaker, so this app does not assign one."
        ),
        "reason": (
            "The published checkpoint is about 3.8 GB of float32 weights. CPU inference of this "
            "model has been reported to consume much more memory than the weight file. It is not "
            "downloaded on this 8 GB computer."
        ),
    },
    {
        "id": "indic-speak",
        "name": "Indic-Speak",
        "repository": "bodhan-ai/indic-speak",
        "loaded": False,
        "license": "Indic Open Model License v1, gated download. The hosted Bodhan API is paid and is not used.",
        "disk_gb": 7.6,
        "parameters": "3.78 billion, bfloat16, based on Llama-3.2-3B",
        "languages": ["hi", "mr", "en"],
        "named_speakers": {
            "hi": ["Amit", "Kavya"],
            "mr": ["Anagha", "Chinmay"],
            "en": "44 named English speakers are listed. The card does not label their gender.",
        },
        "gender_labels": (
            "The model card says most languages have one male and one female voice, but it does "
            "not say which name is which. Those names are not labeled male or female here."
        ),
        "reason": (
            "The speech model file alone is about 7.6 GB before the Vocos decoder and PyTorch. "
            "It does not fit in 8 GB of RAM together with Windows, Whisper, and Ollama, so it is "
            "not downloaded."
        ),
    },
]

_LIST_SCRIPT = r"""
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$items = foreach ($installed in $synth.GetInstalledVoices()) {
    if (-not $installed.Enabled) { continue }
    $info = $installed.VoiceInfo
    [PSCustomObject]@{
        name = $info.Name
        culture = $info.Culture.Name
        gender = [string]$info.Gender
        age = [string]$info.Age
    }
}
$synth.Dispose()
if ($null -eq $items) { $items = @() }
$items | ConvertTo-Json -Depth 4 | Set-Content -Encoding utf8 $env:TTS_LIST
"""

_SPEAK_SCRIPT = r"""
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$synth.SelectVoice($env:TTS_VOICE)
$synth.SetOutputToWaveFile($env:TTS_OUTPUT)
$text = [System.IO.File]::ReadAllText($env:TTS_INPUT, [System.Text.Encoding]::UTF8)
$synth.Speak($text)
$synth.Dispose()
"""


def _reported_gender(value: str) -> str:
    lowered = (value or "").strip().lower()
    if lowered == "female":
        return "female"
    if lowered == "male":
        return "male"
    return "unspecified"


class TTSService:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._voices: list[dict] | None = None
        self._voices_checked_at = 0.0
        self._voice_error: str | None = None

    def get_tts_status(self) -> dict:
        voices = self._installed_voices()
        return {
            "active_engine": "windows-speech",
            "active_engine_name": "Windows System.Speech",
            "neural_tts_loaded": False,
            "browser_fallback": True,
            "installed_voice_count": len(voices),
            "voice_error": self._voice_error,
            "message": (
                "Windows System.Speech is the active local voice engine. "
                "Indic Parler-TTS and Indic-Speak are not loaded. "
                "When Windows has no voice for a language, the browser speaks instead."
            ),
            "neural_engines": NEURAL_ENGINES,
        }

    def get_available_voices(self, language: str = "en", gender: str = "auto") -> dict:
        language = self._language(language) if language != "auto" else "en"
        gender = self._gender_preference(gender)
        return {
            "active_engine": "windows-speech",
            "active_engine_name": "Windows System.Speech",
            "neural_tts_loaded": False,
            "browser_fallback": True,
            "note": (
                "The voices below are installed Windows voices. Browser voices are chosen separately "
                "and are not AI4Bharat voices. Indic Parler-TTS and Indic-Speak are not installed."
            ),
            "voices": self._installed_voices(),
            "selection": self.select_voice(language, gender),
            "neural_engines": NEURAL_ENGINES,
        }

    def select_voice(self, language: str, gender: str) -> dict:
        language = self._language(language)
        gender = self._gender_preference(gender)
        matches = [
            voice
            for voice in self._installed_voices()
            if voice["language"].split("-", 1)[0].lower() == language
        ]
        language_name = SUPPORTED_LANGUAGES[language]
        if not matches:
            return self._missing(
                language,
                gender,
                f"No {language_name} voice is installed in Windows. The browser can try its own {language_name} voice. That browser voice is not an AI4Bharat voice.",
            )
        if gender in {"male", "female"}:
            gendered = [voice for voice in matches if voice["gender"] == gender]
            if not gendered:
                return self._missing(
                    language,
                    gender,
                    f"No installed {language_name} voice reports itself as {gender}. Another gender was not substituted.",
                )
            matches = gendered
        chosen = self._prefer_indian_locale(matches, language)
        return {
            "available": True,
            "engine": "windows-speech",
            "engine_name": "Windows System.Speech",
            "language": language,
            "language_name": language_name,
            "requested_gender": gender,
            "voice_name": chosen["name"],
            "voice_gender": chosen["gender"],
            "voice_language": chosen["language"],
            "fallback": None,
        }

    def generate_speech(self, text: str, language: str, gender: str) -> dict:
        cleaned = " ".join((text or "").split())
        if not cleaned:
            raise ServiceError("Enter a sentence to speak.", 400)
        if len(cleaned) > 800:
            raise ServiceError("That sentence is too long to speak in one turn.", 400)
        selection = self.select_voice(language, gender)
        if not selection["available"]:
            return {
                **selection,
                "audio_url": None,
                "generation_ms": 0,
                "duration_ms": 0,
                "cached": False,
                "audio_status": "unavailable",
            }
        if not self._lock.acquire(blocking=False):
            raise ServiceError("Please wait. Another voice is still being prepared.", 429)
        try:
            return self._synthesize(cleaned, selection)
        finally:
            self._lock.release()

    def audio_path(self, file_id: str) -> Path:
        if len(file_id) != 64 or any(character not in "0123456789abcdef" for character in file_id):
            raise ServiceError("That speech clip is not available.", 404)
        path = TTS_CACHE_DIR / f"{file_id}.wav"
        if not path.is_file():
            raise ServiceError("That speech clip is no longer available.", 404)
        return path

    def _synthesize(self, text: str, selection: dict) -> dict:
        TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(f"{selection['voice_name']}\n{text}".encode("utf-8")).hexdigest()
        wav_path = TTS_CACHE_DIR / f"{digest}.wav"
        meta_path = TTS_CACHE_DIR / f"{digest}.json"
        if wav_path.is_file() and meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            return self._result(selection, digest, meta["generation_ms"], meta["duration_ms"], cached=True)

        source_path = TTS_CACHE_DIR / f"{digest}.txt"
        source_path.write_text(text, encoding="utf-8-sig")
        started = time.perf_counter()
        try:
            self._run_powershell(
                _SPEAK_SCRIPT,
                {
                    "TTS_VOICE": selection["voice_name"],
                    "TTS_INPUT": str(source_path),
                    "TTS_OUTPUT": str(wav_path),
                },
            )
        finally:
            source_path.unlink(missing_ok=True)
        generation_ms = int((time.perf_counter() - started) * 1000)
        if not wav_path.is_file() or wav_path.stat().st_size < 1000:
            wav_path.unlink(missing_ok=True)
            raise ServiceError("Windows could not create the speech audio. Try the sentence again.", 502)
        duration_ms = self._duration_ms(wav_path)
        meta_path.write_text(
            json.dumps({"generation_ms": generation_ms, "duration_ms": duration_ms}),
            encoding="utf-8",
        )
        self._trim_cache()
        logger.info(
            "Spoke with %s in %sms, audio %sms",
            selection["voice_name"],
            generation_ms,
            duration_ms,
        )
        return self._result(selection, digest, generation_ms, duration_ms, cached=False)

    def _result(self, selection: dict, digest: str, generation_ms: int, duration_ms: int, cached: bool) -> dict:
        return {
            **selection,
            "audio_url": f"/tts/audio/{digest}",
            "generation_ms": generation_ms,
            "duration_ms": duration_ms,
            "cached": cached,
            "audio_status": "ready",
        }

    def _installed_voices(self) -> list[dict]:
        now = time.monotonic()
        if self._voices is not None and now - self._voices_checked_at < VOICE_CACHE_SECONDS:
            return self._voices
        voices, error = self._query_windows_voices()
        self._voices = voices
        self._voice_error = error
        self._voices_checked_at = now
        return voices

    def _query_windows_voices(self) -> tuple[list[dict], str | None]:
        TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        list_path = TTS_CACHE_DIR / f"voices-{uuid.uuid4().hex}.json"
        try:
            self._run_powershell(_LIST_SCRIPT, {"TTS_LIST": str(list_path)})
            raw = list_path.read_text(encoding="utf-8-sig")
        except (OSError, ServiceError) as exc:
            logger.warning("Windows voice query failed: %s", exc)
            return [], "Windows speech voices could not be listed on this computer."
        finally:
            list_path.unlink(missing_ok=True)
        try:
            payload = json.loads(raw) if raw.strip() else []
        except json.JSONDecodeError:
            return [], "Windows returned a voice list this app could not read."
        if isinstance(payload, dict):
            payload = [payload]
        voices: list[dict] = []
        for item in payload:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            culture = str(item.get("culture") or "")
            voices.append(
                {
                    "name": str(item["name"]),
                    "language": culture,
                    "language_code": culture.split("-", 1)[0].lower(),
                    "gender": _reported_gender(str(item.get("gender") or "")),
                    "age": str(item.get("age") or ""),
                    "engine": "windows-speech",
                    "engine_name": "Windows System.Speech",
                }
            )
        return voices, None

    def _run_powershell(self, script: str, variables: dict[str, str]) -> None:
        environment = os.environ.copy()
        environment.update(variables)
        try:
            completed = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True,
                timeout=TTS_TIMEOUT_SECONDS,
                env=environment,
                check=False,
                creationflags=CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired as exc:
            raise ServiceError("Windows took too long to prepare the voice.", 504) from exc
        except OSError as exc:
            raise ServiceError("Windows speech could not be started.", 503) from exc
        if completed.returncode != 0:
            logger.warning("Windows speech exited %s", completed.returncode)
            raise ServiceError("Windows could not speak with the selected voice.", 502)

    def _duration_ms(self, path: Path) -> int:
        with wave.open(str(path), "rb") as handle:
            rate = handle.getframerate() or 1
            return int(handle.getnframes() / rate * 1000)

    def _trim_cache(self) -> None:
        wavs = sorted(TTS_CACHE_DIR.glob("*.wav"), key=lambda item: item.stat().st_mtime, reverse=True)
        for stale in wavs[TTS_CACHE_LIMIT:]:
            stale.unlink(missing_ok=True)
            stale.with_suffix(".json").unlink(missing_ok=True)

    def _prefer_indian_locale(self, voices: list[dict], language: str) -> dict:
        regional = [voice for voice in voices if voice["language"].lower() == f"{language}-in"]
        return regional[0] if regional else voices[0]

    def _missing(self, language: str, gender: str, fallback: str) -> dict:
        return {
            "available": False,
            "engine": "browser-speech-synthesis",
            "engine_name": "Browser SpeechSynthesis",
            "language": language,
            "language_name": SUPPORTED_LANGUAGES[language],
            "requested_gender": gender,
            "voice_name": None,
            "voice_gender": "unspecified",
            "voice_language": None,
            "fallback": fallback,
        }

    def _language(self, language: str) -> str:
        code = (language or "").strip().lower()
        if code not in SUPPORTED_LANGUAGES:
            raise ServiceError("Choose Hindi, Marathi, or English.", 400)
        return code

    def _gender_preference(self, gender: str) -> str:
        value = (gender or "auto").strip().lower()
        if value not in {"auto", "male", "female"}:
            raise ServiceError("Choose automatic, male, or female for the voice.", 400)
        return value
