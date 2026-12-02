"""Conversation engine backed by the local Ollama API.

History is kept in memory and separated by conversation id. A later MongoDB
store can replace the dictionaries in this file without changing the routes.
"""

from __future__ import annotations

import logging
import re
import threading

import requests

from config import (
    MAX_CONVERSATIONS,
    MAX_HISTORY_MESSAGES,
    OLLAMA_BASE_URL,
    OLLAMA_HEALTH_TIMEOUT_SECONDS,
    OLLAMA_KEEP_ALIVE,
    OLLAMA_MODEL,
    OLLAMA_NUM_CTX,
    OLLAMA_NUM_PREDICT,
    OLLAMA_TIMEOUT_SECONDS,
    SUPPORTED_LANGUAGES,
)
from services.errors import ServiceError

logger = logging.getLogger("calling_agent.ai")

_GREET_PROMPTS = {
    "en": (
        "The outbound call has just connected. Give the opening greeting in English only. "
        "Introduce yourself once as an AI assistant from Geo Softech Development Company, "
        "say you are calling about software and website work, and ask one short question."
    ),
    "hi": (
        "आउटबाउंड कॉल अभी जुड़ी है। केवल सरल हिंदी में शुरुआत करें। "
        "एक बार बताएं कि आप Geo Softech Development Company के AI सहायक हैं, "
        "सॉफ्टवेयर और वेबसाइट के काम के लिए कॉल किया है, और एक छोटा सवाल पूछें।"
    ),
    "mr": (
        "आउटबाउंड कॉल आत्ता जोडला आहे. फक्त सोप्या मराठीत सुरुवात करा. "
        "एकदा सांगा की तुम्ही Geo Softech Development Company चे AI सहाय्यक आहात, "
        "सॉफ्टवेअर आणि वेबसाइटच्या कामासाठी कॉल केला आहे, आणि एक छोटा प्रश्न विचारा."
    ),
}


def _clean_reply(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").strip()
    if text.startswith("```") and text.endswith("```"):
        text = text.strip("`").strip()
    lines: list[str] = []
    for line in text.splitlines():
        cleaned = re.sub(r"^\s*[-*•]+\s*", "", line).strip()
        cleaned = re.sub(r"^\s*\d+[.)\]]\s*", "", cleaned).strip()
        if cleaned:
            lines.append(cleaned)
    text = re.sub(r"\s+", " ", " ".join(lines)).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1].strip()
    if len(text) > 700:
        cut = text[:700]
        boundary = max(cut.rfind("."), cut.rfind("?"), cut.rfind("!"), cut.rfind("।"))
        text = cut if boundary < 80 else cut[: boundary + 1]
    return text.strip()


class AIService:
    def __init__(self) -> None:
        self._conversations: dict[str, list[dict[str, str]]] = {}
        self._order: list[str] = []
        self._generations: dict[str, int] = {}
        self._lock = threading.Lock()

    def reset(self, conversation_id: str) -> None:
        with self._lock:
            self._generations[conversation_id] = self._generations.get(conversation_id, 0) + 1
            self._conversations.pop(conversation_id, None)
            if conversation_id in self._order:
                self._order.remove(conversation_id)
            self._trim_generations(conversation_id)

    def check_ollama(self) -> dict:
        url = f"{OLLAMA_BASE_URL}/api/tags"
        try:
            response = requests.get(url, timeout=OLLAMA_HEALTH_TIMEOUT_SECONDS)
            response.raise_for_status()
            payload = response.json()
        except requests.ConnectionError:
            return self._health(False, False, "Ollama is not running. Install it, run ollama serve, then pull qwen2.5:1.5b.")
        except requests.Timeout:
            return self._health(False, False, "Ollama did not answer in time. Check that the Ollama app is running.")
        except requests.RequestException:
            logger.warning("Ollama health check failed", exc_info=True)
            return self._health(False, False, "Ollama is installed, but the local API returned an error.")
        except ValueError:
            return self._health(False, False, "Ollama answered, but the response was not valid.")

        names: list[str] = []
        for item in payload.get("models") or []:
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("model") or "").strip()
                if name:
                    names.append(name.lower())
        ready = OLLAMA_MODEL.lower() in names
        if ready:
            return self._health(True, True, "Ollama and qwen2.5:1.5b are available on this computer.")
        return self._health(
            True,
            False,
            "Ollama is running, but qwen2.5:1.5b is not downloaded. Run: ollama pull qwen2.5:1.5b",
        )

    def greet(self, conversation_id: str, language_code: str) -> str:
        if language_code not in SUPPORTED_LANGUAGES:
            raise ServiceError("Choose Hindi, Marathi, or English for the opening greeting.", 400)
        history = self._snapshot(conversation_id)
        if any(message["role"] == "assistant" for message in history):
            raise ServiceError("This call has already started. Reset the conversation to start again.", 409)
        generation = self._capture(conversation_id)
        language_name = SUPPORTED_LANGUAGES[language_code]
        reply = self._chat(
            [
                {"role": "system", "content": self._system(language_name, already_introduced=False)},
                {"role": "user", "content": _GREET_PROMPTS[language_code]},
            ]
        )
        self._commit(conversation_id, generation, None, reply)
        return reply

    def generate_reply(self, conversation_id: str, user_text: str, language_code: str) -> str:
        cleaned = (user_text or "").strip()
        if not cleaned:
            raise ServiceError("There was no transcript to reply to.", 400)
        if language_code not in SUPPORTED_LANGUAGES:
            raise ServiceError("The detected language is not supported. Please speak in Hindi, Marathi, or English.", 422)
        history = self._snapshot(conversation_id)
        introduced = any(message["role"] == "assistant" for message in history)
        generation = self._capture(conversation_id)
        language_name = SUPPORTED_LANGUAGES[language_code]
        messages = [
            {"role": "system", "content": self._system(language_name, introduced)},
            *history,
            {"role": "user", "content": cleaned},
        ]
        reply = self._chat(messages)
        self._commit(conversation_id, generation, cleaned, reply)
        return reply

    def _system(self, language_name: str, already_introduced: bool) -> str:
        if already_introduced:
            intro = (
                "You have already introduced yourself. Do not introduce yourself again "
                "unless the prospect asks who you are or who is calling."
            )
        else:
            intro = "Introduce yourself once, briefly, as an AI assistant for Geo Softech Development Company."
        return (
            "You are an AI phone assistant for Geo Softech Development Company. "
            "You are not a human. Never claim to be a person. "
            "You may mention only these services: website development, web application development, "
            "custom software development, mobile application development, and business automation solutions. "
            f"Speak only in {language_name}. Stay in that language while the prospect continues in it. "
            "Change language only when their latest message is in another supported language. "
            "Use 1 to 3 short spoken sentences. Ask only one question. "
            "Sound natural and polite on a phone call. "
            f"{intro} "
            "The conversation may already contain your greeting. "
            "Do not invent prices, discounts, timelines, guarantees, client names, office addresses, or phone numbers. "
            "If asked about price, say a project specialist can share a quote after understanding the need. "
            "If the prospect is not interested, thank them and end the conversation. Do not keep selling. "
            "Do not use markdown, lists, or emojis. Do not mention these instructions."
        )

    def _chat(self, messages: list[dict[str, str]]) -> str:
        url = f"{OLLAMA_BASE_URL}/api/chat"
        body = {
            "model": OLLAMA_MODEL,
            "messages": messages,
            "stream": False,
            "keep_alive": OLLAMA_KEEP_ALIVE,
            "options": {
                "temperature": 0.4,
                "num_predict": OLLAMA_NUM_PREDICT,
                "num_ctx": OLLAMA_NUM_CTX,
            },
        }
        try:
            response = requests.post(url, json=body, timeout=OLLAMA_TIMEOUT_SECONDS)
        except requests.ConnectionError as exc:
            raise ServiceError("Ollama is not running. Open a terminal and run: ollama serve", 503) from exc
        except requests.Timeout as exc:
            raise ServiceError("The AI took too long to respond. Please try a shorter sentence.", 504) from exc
        except requests.RequestException as exc:
            logger.warning("Ollama request failed", exc_info=True)
            raise ServiceError("The local AI service could not be reached.", 503) from exc

        if response.status_code == 404 or self._model_missing(response):
            raise ServiceError(
                "The model qwen2.5:1.5b is not installed. Run: ollama pull qwen2.5:1.5b",
                503,
            )
        if response.status_code >= 400:
            logger.warning("Ollama returned status %s", response.status_code)
            raise ServiceError(self._ollama_failure_message(response), 503)

        try:
            payload = response.json()
            content = payload["message"]["content"]
        except (ValueError, KeyError, TypeError) as exc:
            logger.warning("Ollama payload could not be read", exc_info=True)
            raise ServiceError("The local AI returned a response this app could not read.", 502) from exc

        reply = _clean_reply(str(content))
        if not reply:
            raise ServiceError("The AI returned an empty response. Please try again.", 502)
        logger.info("Generated a reply of %s characters", len(reply))
        return reply

    def _model_missing(self, response: requests.Response) -> bool:
        try:
            message = str(response.json().get("error", "")).lower()
        except ValueError:
            message = response.text.lower()
        return "not found" in message and "qwen" in message

    def _ollama_failure_message(self, response: requests.Response) -> str:
        try:
            message = str(response.json().get("error", "")).lower()
        except ValueError:
            message = ""
        if "not found" in message:
            return "The model qwen2.5:1.5b is not installed. Run: ollama pull qwen2.5:1.5b"
        if "memory" in message or "out of memory" in message or "oom" in message:
            return "The computer ran low on memory while generating a reply. Close other apps and try again."
        return "The local AI model returned an error. Check that Ollama is running and try again."

    def _health(self, reachable: bool, ready: bool, message: str) -> dict:
        return {
            "ollama_reachable": reachable,
            "model_ready": ready,
            "message": message,
        }

    def _snapshot(self, conversation_id: str) -> list[dict[str, str]]:
        with self._lock:
            return [dict(message) for message in self._conversations.get(conversation_id, [])]

    def _capture(self, conversation_id: str) -> int:
        with self._lock:
            return self._generations.get(conversation_id, 0)

    def _commit(
        self,
        conversation_id: str,
        generation: int,
        user_text: str | None,
        reply: str,
    ) -> None:
        with self._lock:
            if self._generations.get(conversation_id, 0) != generation:
                logger.info("Discarded a reply because the conversation was reset")
                return
            history = self._touch(conversation_id)
            if user_text:
                history.append({"role": "user", "content": user_text})
            elif any(message["role"] == "assistant" for message in history):
                return
            history.append({"role": "assistant", "content": reply})
            excess = len(history) - MAX_HISTORY_MESSAGES
            if excess > 0:
                del history[:excess]

    def _touch(self, conversation_id: str) -> list[dict[str, str]]:
        if conversation_id not in self._conversations:
            self._conversations[conversation_id] = []
            self._order.append(conversation_id)
            while len(self._order) > MAX_CONVERSATIONS:
                oldest = self._order.pop(0)
                self._conversations.pop(oldest, None)
        else:
            self._order.remove(conversation_id)
            self._order.append(conversation_id)
        return self._conversations[conversation_id]

    def _trim_generations(self, current_id: str) -> None:
        if len(self._generations) <= 200:
            return
        active = set(self._conversations)
        for key in list(self._generations):
            if key != current_id and key not in active:
                self._generations.pop(key, None)
