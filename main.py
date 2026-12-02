"""Local AI calling agent for Geo Softech Development Company.

Run with: python main.py
The server listens on 127.0.0.1 only.
"""

from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException

from config import (
    ALLOWED_AUDIO_SUFFIXES,
    CONTENT_TYPE_SUFFIXES,
    HOST,
    MAX_AUDIO_BYTES,
    MIN_AUDIO_BYTES,
    OLLAMA_BASE_URL,
    OLLAMA_MODEL,
    PORT,
    STATIC_DIR,
    SUPPORTED_LANGUAGES,
    TEMP_DIR,
    WHISPER_COMPUTE_TYPE,
    WHISPER_DEVICE,
)
from services.ai_service import AIService
from services.errors import ServiceError
from services.speech_service import SpeechService
from services.tts_service import TTSService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("calling_agent")

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}

speech_service = SpeechService()
ai_service = AIService()
tts_service = TTSService()
_busy_flag = False
_busy_owner = 0


def _assert_local_ollama() -> None:
    parsed = urlparse(OLLAMA_BASE_URL)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "http" or host not in _LOOPBACK_HOSTS:
        raise RuntimeError("Ollama must stay on localhost. Refusing to start.")


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    normalized = host.split("%", 1)[0].lower()
    if normalized.startswith("::ffff:"):
        normalized = normalized.removeprefix("::ffff:")
    return normalized in _LOOPBACK_HOSTS


def _require_id(value: str) -> str:
    cleaned = (value or "").strip()
    if not _ID_RE.fullmatch(cleaned):
        raise HTTPException(
            status_code=400,
            detail="The conversation id is missing or invalid. Refresh the page and try again.",
        )
    return cleaned


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _assert_local_ollama()
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    for leftover in TEMP_DIR.glob("call-*"):
        leftover.unlink(missing_ok=True)
    logger.info("Listening on http://%s:%s", HOST, PORT)
    yield


app = FastAPI(title="Geo Softech Local AI Calling Agent", lifespan=lifespan)


class ResetRequest(BaseModel):
    conversation_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")


class GreetRequest(BaseModel):
    conversation_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")
    language: str = "en"


class TtsRequest(BaseModel):
    text: str = Field(min_length=1, max_length=800)
    language: str
    gender: str = "auto"


@app.middleware("http")
async def local_only(request: Request, call_next):
    client_host = request.client.host if request.client else None
    if not _is_loopback(client_host):
        return JSONResponse(
            status_code=403,
            content={"detail": "This prototype accepts connections only from this computer."},
        )
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(ServiceError)
async def service_error_handler(_request: Request, exc: ServiceError):
    body = {"detail": exc.detail, **exc.extra}
    return JSONResponse(status_code=exc.status_code, content=body)


@app.exception_handler(RequestValidationError)
async def validation_handler(_request: Request, exc: RequestValidationError):
    logger.info("Rejected an invalid request: %s", exc.errors())
    missing: list[str] = []
    for error in exc.errors():
        missing.extend(str(part) for part in error.get("loc", ()) if part not in {"body", "query", "form"})
    if "audio" in missing and "conversation_id" in missing:
        message = "The request needs a recording and a conversation id."
    elif "audio" in missing:
        message = "No recording was attached. Speak, then stop the recording."
    elif "conversation_id" in missing:
        message = "The conversation id is missing. Refresh the page and try again."
    elif "text" in missing:
        message = "Enter a sentence to speak."
    elif "language" in missing:
        message = "Choose Hindi, Marathi, or English."
    else:
        message = "Some information sent to the server was invalid."
    return JSONResponse(status_code=422, content={"detail": message})


@app.exception_handler(HTTPException)
async def http_handler(_request: Request, exc: HTTPException):
    if exc.status_code == 404:
        message = "That page is not part of the local calling agent."
    elif isinstance(exc.detail, str) and exc.detail.strip():
        message = exc.detail
    else:
        message = "The request could not be completed."
    return JSONResponse(status_code=exc.status_code, content={"detail": message})


@app.exception_handler(Exception)
async def unhandled_handler(_request: Request, exc: Exception):
    logger.exception("Unhandled server error")
    return JSONResponse(
        status_code=500,
        content={"detail": "Something went wrong on the local server. Please try again."},
    )


@app.get("/")
def index():
    page = STATIC_DIR / "index.html"
    if not page.is_file():
        raise HTTPException(status_code=500, detail="The calling page is missing from the static folder.")
    return FileResponse(page)


@app.get("/health")
def health():
    ollama = ai_service.check_ollama()
    whisper = speech_service.status()
    return {
        "backend": "ok",
        "ollama_reachable": ollama["ollama_reachable"],
        "model_ready": ollama["model_ready"],
        "model_name": OLLAMA_MODEL,
        "whisper_model": whisper["whisper_model"],
        "whisper_device": WHISPER_DEVICE,
        "whisper_compute_type": WHISPER_COMPUTE_TYPE,
        "whisper_status": whisper["whisper_status"],
        "whisper_message": whisper["whisper_error"],
        "tts_engine": tts_service.get_tts_status()["active_engine"],
        "tts_neural_loaded": False,
        "message": ollama["message"],
    }


@app.get("/voices")
def voices(language: str = "en", gender: str = "auto"):
    return tts_service.get_available_voices(language, gender)


@app.get("/tts/status")
def tts_status():
    return tts_service.get_tts_status()


@app.post("/tts/test")
async def tts_test(body: TtsRequest):
    return await _to_thread(tts_service.generate_speech, body.text, body.language, body.gender)


@app.get("/tts/audio/{file_id}")
def tts_audio(file_id: str):
    return FileResponse(tts_service.audio_path(file_id), media_type="audio/wav")


@app.post("/reset")
def reset(body: ResetRequest):
    conversation_id = _require_id(body.conversation_id)
    ai_service.reset(conversation_id)
    return {"ok": True, "conversation_id": conversation_id}


@app.post("/greet")
async def greet(body: GreetRequest):
    conversation_id = _require_id(body.conversation_id)
    language = (body.language or "").strip().lower()
    if language not in SUPPORTED_LANGUAGES:
        raise HTTPException(status_code=400, detail="Choose Hindi, Marathi, or English for the opening greeting.")
    owner = await _try_begin()
    if owner is None:
        raise HTTPException(status_code=429, detail="Please wait. Another recording is still being processed.")
    try:
        reply = await _to_thread(
            ai_service.greet,
            conversation_id,
            language,
        )
    finally:
        await _end(owner)
    return {
        "ai_response": reply,
        "conversation_id": conversation_id,
        "language": language,
        "language_name": SUPPORTED_LANGUAGES[language],
    }


@app.post("/chat")
async def chat(
    audio: UploadFile = File(...),
    conversation_id: str = Form(...),
    stream: int = Query(0),
):
    conversation_id = _require_id(conversation_id)
    if stream not in (0, 1):
        raise HTTPException(status_code=400, detail="The stream flag must be 0 or 1.")
    suffix = _suffix_for_upload(audio)
    audio_bytes = await _read_audio(audio)
    owner = await _try_begin()
    if owner is None:
        raise HTTPException(status_code=429, detail="Please wait. Another recording is still being processed.")
    if stream == 1:
        try:
            return StreamingResponse(
                _stream_chat(conversation_id, audio_bytes, suffix, owner),
                media_type="application/x-ndjson; charset=utf-8",
            )
        except Exception:
            await _end(owner)
            raise
    try:
        return await _run_chat(conversation_id, audio_bytes, suffix)
    finally:
        await _end(owner)


async def _run_chat(conversation_id: str, audio_bytes: bytes, suffix: str) -> dict:
    speech = await _to_thread(speech_service.transcribe, audio_bytes, suffix)
    try:
        reply = await _to_thread(
            ai_service.generate_reply,
            conversation_id,
            speech["transcript"],
            speech["detected_language"],
        )
    except ServiceError as exc:
        exc.extra = _speech_payload(conversation_id, speech)
        raise
    return {
        **_speech_payload(conversation_id, speech),
        "ai_response": reply,
    }


async def _stream_chat(conversation_id: str, audio_bytes: bytes, suffix: str, owner: int):
    try:
        speech = await _to_thread(speech_service.transcribe, audio_bytes, suffix)
        yield _ndjson({"stage": "transcript", **_speech_payload(conversation_id, speech)})
        try:
            reply = await _to_thread(
                ai_service.generate_reply,
                conversation_id,
                speech["transcript"],
                speech["detected_language"],
            )
        except ServiceError as exc:
            yield _ndjson({"stage": "error", "detail": exc.detail, "status_code": exc.status_code})
            return
        yield _ndjson(
            {
                "stage": "done",
                **_speech_payload(conversation_id, speech),
                "ai_response": reply,
            }
        )
    except ServiceError as exc:
        yield _ndjson({"stage": "error", "detail": exc.detail, "status_code": exc.status_code})
    except Exception:
        logger.exception("Streaming chat failed")
        yield _ndjson(
            {
                "stage": "error",
                "detail": "Something went wrong while handling this recording. Please try again.",
                "status_code": 500,
            }
        )
    finally:
        await _end(owner)


def _speech_payload(conversation_id: str, speech: dict) -> dict:
    return {
        "transcript": speech["transcript"],
        "detected_language": speech["detected_language"],
        "language_name": speech["language_name"],
        "language_probability": speech["language_probability"],
        "conversation_id": conversation_id,
    }


def _ndjson(payload: dict) -> str:
    import json

    return json.dumps(payload, ensure_ascii=False) + "\n"


def _suffix_for_upload(upload: UploadFile) -> str:
    content_type = (upload.content_type or "").split(";", 1)[0].strip().lower()
    if content_type.startswith("text/") or content_type.startswith("image/") or content_type in {
        "application/json",
        "application/pdf",
        "application/zip",
    }:
        raise HTTPException(
            status_code=415,
            detail="This audio format is not supported. Record again from the Chrome page.",
        )
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix in ALLOWED_AUDIO_SUFFIXES:
        return suffix
    mapped = CONTENT_TYPE_SUFFIXES.get(content_type)
    if mapped in ALLOWED_AUDIO_SUFFIXES:
        return mapped
    raise HTTPException(
        status_code=415,
        detail="This audio format is not supported. Record again from the Chrome page.",
    )


async def _read_audio(upload: UploadFile) -> bytes:
    chunks: list[bytes] = []
    size = 0
    try:
        while True:
            chunk = await upload.read(256 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_AUDIO_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="The recording is too large. Keep each turn under 30 seconds.",
                )
            chunks.append(chunk)
    finally:
        await upload.close()
    data = b"".join(chunks)
    if len(data) < MIN_AUDIO_BYTES:
        raise HTTPException(status_code=400, detail="No speech was recorded. Speak a little longer and try again.")
    return data


async def _try_begin() -> int | None:
    global _busy_flag, _busy_owner
    if _busy_flag:
        return None
    _busy_owner += 1
    _busy_flag = True
    return _busy_owner


async def _end(owner: int | None) -> None:
    global _busy_flag
    if owner is not None and owner == _busy_owner:
        _busy_flag = False


async def _to_thread(func, *args):
    import asyncio

    return await asyncio.to_thread(func, *args)


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


if __name__ == "__main__":
    import uvicorn

    print(f"Geo Softech calling agent: http://{HOST}:{PORT}")
    print("This server accepts connections from this computer only.")
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
