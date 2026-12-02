"""Microphone transcription with Faster-Whisper on CPU.

One recording is processed at a time. Temporary audio is removed afterwards.
A later text-to-speech module can sit beside this file without changing it.
"""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from pathlib import Path

from config import (
    ALLOWED_AUDIO_SUFFIXES,
    MIN_AUDIO_BYTES,
    MIN_LANGUAGE_PROBABILITY,
    SUPPORTED_LANGUAGES,
    TEMP_DIR,
    WHISPER_COMPUTE_TYPE,
    WHISPER_CPU_THREADS,
    WHISPER_DEVICE,
    WHISPER_MODEL_SIZE,
)
from services.errors import ServiceError

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("OMP_NUM_THREADS", str(WHISPER_CPU_THREADS))
os.environ.setdefault("CT2_VERBOSE", "0")

logger = logging.getLogger("calling_agent.speech")


class SpeechService:
    def __init__(self) -> None:
        self._model = None
        self._lock = threading.Lock()
        self._status = "not_loaded"
        self._error: str | None = None

    def status(self) -> dict:
        return {
            "whisper_status": self._status,
            "whisper_error": self._error,
            "whisper_model": WHISPER_MODEL_SIZE,
        }

    def transcribe(self, audio_bytes: bytes, suffix: str) -> dict:
        if not audio_bytes or len(audio_bytes) < MIN_AUDIO_BYTES:
            raise ServiceError(
                "No speech was recorded. Speak a little longer and try again.",
                400,
            )
        if suffix.lower() not in ALLOWED_AUDIO_SUFFIXES:
            raise ServiceError(
                "This audio format is not supported. Record again from the Chrome page.",
                415,
            )

        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(prefix="call-", suffix=suffix, dir=TEMP_DIR)
        os.close(handle)
        path = Path(name)
        path.write_bytes(audio_bytes)
        try:
            return self._transcribe_file(path)
        finally:
            self._delete_temp(path)

    def _transcribe_file(self, path: Path) -> dict:
        with self._lock:
            model = self._load()
            try:
                return self._run(model, path, vad_filter=True)
            except ServiceError:
                raise
            except Exception as exc:
                logger.exception("Transcription failed")
                message = str(exc).lower()
                if "vad" in message or "onnx" in message:
                    logger.warning("Retrying transcription without voice activity detection")
                    try:
                        return self._run(model, path, vad_filter=False)
                    except ServiceError:
                        raise
                    except Exception as retry_exc:
                        logger.exception("Transcription retry failed")
                        raise self._decode_error(retry_exc) from retry_exc
                raise self._decode_error(exc) from exc

    def _load(self):
        if self._model is not None:
            return self._model
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            self._status = "error"
            self._error = "faster-whisper is not installed."
            raise ServiceError(
                "Speech recognition is not installed. From the virtual environment, run: pip install -r requirements.txt",
                503,
            ) from exc

        self._status = "loading"
        try:
            self._model = WhisperModel(
                WHISPER_MODEL_SIZE,
                device=WHISPER_DEVICE,
                compute_type=WHISPER_COMPUTE_TYPE,
                cpu_threads=WHISPER_CPU_THREADS,
                num_workers=1,
            )
        except Exception as exc:
            self._model = None
            self._status = "error"
            self._error = "The speech model could not be loaded."
            logger.exception("Whisper model load failed")
            raise self._load_error(exc) from exc

        self._status = "loaded"
        self._error = None
        logger.info(
            "Loaded Whisper %s on %s (%s)",
            WHISPER_MODEL_SIZE,
            WHISPER_DEVICE,
            WHISPER_COMPUTE_TYPE,
        )
        return self._model

    def _run(self, model, path: Path, vad_filter: bool) -> dict:
        audio = _decode_audio(path)
        segments, info = model.transcribe(
            audio,
            beam_size=1,
            best_of=1,
            vad_filter=vad_filter,
            condition_on_previous_text=False,
            temperature=0.0,
            without_timestamps=True,
        )
        parts: list[str] = []
        for segment in segments:
            piece = (segment.text or "").strip()
            if piece:
                parts.append(piece)
        transcript = " ".join(parts).strip()
        language = (getattr(info, "language", None) or "").lower().strip()
        probability = float(getattr(info, "language_probability", 0.0) or 0.0)
        logger.info(
            "Transcription finished language=%s probability=%.2f chars=%s",
            language or "unknown",
            probability,
            len(transcript),
        )

        if not transcript:
            raise ServiceError(
                "I could not understand the recording. Please speak a little closer to the microphone and try again.",
                422,
            )
        if probability < MIN_LANGUAGE_PROBABILITY:
            raise ServiceError(
                "Speech was unclear, so the language could not be detected reliably. Please try again.",
                422,
            )
        if language not in SUPPORTED_LANGUAGES:
            detected = language or "unknown"
            raise ServiceError(
                f"Detected language ({detected}) is not supported. Please speak in Hindi, Marathi, or English.",
                422,
            )
        return {
            "transcript": transcript,
            "detected_language": language,
            "language_name": SUPPORTED_LANGUAGES[language],
            "language_probability": round(probability, 2),
        }

    def _load_error(self, exc: Exception) -> ServiceError:
        message = str(exc).lower()
        if "symlink" in message or "privilege" in message or "winerror 1314" in message:
            return ServiceError(
                "The speech model download was blocked by a Windows symlink permission. Turn on Developer Mode, or rerun the download, then try again.",
                503,
            )
        if any(word in message for word in ("download", "huggingface", "connection", "timed out", "network", "certificate", "getaddrinfo")):
            return ServiceError(
                "The speech model could not be downloaded. Connect to the internet once so the base model can download, then try again.",
                503,
            )
        if "cuda" in message or "gpu" in message:
            return ServiceError(
                "Speech recognition is configured for the CPU. Restart the app and try again.",
                503,
            )
        if "int8" in message:
            return ServiceError(
                "This computer could not run the INT8 speech model. The prototype stays on CPU INT8 to keep memory use low.",
                503,
            )
        return ServiceError("The speech model could not be loaded on this computer.", 503)

    def _decode_error(self, exc: Exception) -> ServiceError:
        message = str(exc).lower()
        if any(word in message for word in ("invalid data", "invalid", "format", "codec", "demux", "decoder", "failed to load audio", "no backend", "end of file")):
            return ServiceError(
                "This audio format is not supported. Record again from the Chrome page.",
                415,
            )
        return ServiceError("Speech could not be transcribed. Please try again.", 422)

    def _delete_temp(self, path: Path) -> None:
        for _ in range(3):
            try:
                path.unlink(missing_ok=True)
                return
            except OSError:
                time.sleep(0.2)
        logger.warning("Could not delete temporary audio file %s", path.name)


def _decode_audio(path: Path):
    """Decode speech to 16 kHz mono float32 without the removed PyAV argument.

    Faster-Whisper 1.2 still passes ``metadata_errors`` to PyAV, and PyAV 19
    no longer accepts it. Decoding here keeps CPU transcription working.
    """
    import gc
    import io

    import av
    import numpy as np

    resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
    raw_buffer = io.BytesIO()
    dtype = None
    try:
        container = av.open(str(path), mode="r")
    except av.error.FFmpegError as exc:
        raise ServiceError(
            "This audio format is not supported. Record again from the Chrome page.",
            415,
        ) from exc

    try:
        frames = container.decode(audio=0)
        frames = _ignore_invalid_frames(frames)
        frames = _group_frames(frames, 500000)
        frames = _resample_frames(frames, resampler)
        for frame in frames:
            array = frame.to_ndarray()
            dtype = array.dtype
            raw_buffer.write(array)
    except av.error.FFmpegError as exc:
        raise ServiceError(
            "This audio format is not supported. Record again from the Chrome page.",
            415,
        ) from exc
    finally:
        container.close()

    del resampler
    gc.collect()
    if dtype is None or raw_buffer.tell() == 0:
        raise ServiceError(
            "I could not understand the recording. Please speak a little closer to the microphone and try again.",
            422,
        )
    audio = np.frombuffer(raw_buffer.getbuffer(), dtype=dtype).copy()
    return audio.astype(np.float32) / 32768.0


def _ignore_invalid_frames(frames):
    import av

    iterator = iter(frames)
    while True:
        try:
            yield next(iterator)
        except StopIteration:
            break
        except av.error.InvalidDataError:
            continue


def _group_frames(frames, num_samples: int):
    import av

    fifo = av.audio.fifo.AudioFifo()
    for frame in frames:
        frame.pts = None
        fifo.write(frame)
        if fifo.samples >= num_samples:
            yield fifo.read()
    if fifo.samples > 0:
        yield fifo.read()


def _resample_frames(frames, resampler):
    import itertools

    for frame in itertools.chain(frames, [None]):
        yield from resampler.resample(frame)
