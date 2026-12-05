"""One client for any OpenAI-compatible chat endpoint (Groq, Gemini, OpenRouter, OpenAI) over httpx.

Structured output, best first: JSON-schema response_format, then JSON mode with the schema in the prompt, then plain text
with the schema in the prompt. A 400/422 that is not about the model name moves down one step (remembered for the life of
the client). Whatever comes back is validated with Pydantic by the base class, with one corrective retry.
"""

import json
import re

import httpx
from pydantic import BaseModel

from app.llm.base import LLMUnavailable, ProviderHealth
from app.llm.core import SCHEMA_NOTE, RawReply, StructuredClient, int_or_none, is_model_error, server_message

BASE_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "openrouter": "https://openrouter.ai/api/v1",
    "openai": "https://api.openai.com/v1",
}
KEY_ENV = {"groq": "GROQ_API_KEY", "gemini": "GEMINI_API_KEY", "openrouter": "OPENROUTER_API_KEY", "openai": "OPENAI_API_KEY"}
MODES = ("json_schema", "json_object", "text")


def _bare(name: str) -> str:
    return name.removeprefix("models/")


class OpenAICompatClient(StructuredClient):
    def __init__(self, *, provider: str, model: str, api_key: str | None, base_url: str | None = None, **kwargs):
        super().__init__(provider=provider, model=model, api_key=api_key, **kwargs)
        self.base_url = (base_url or BASE_URLS[provider]).rstrip("/")
        self.key_env = KEY_ENV.get(provider, "")
        self.mode = MODES[0]                         # the best structured-output mode not yet rejected
        self._send_temperature = True                # OpenAI reasoning models reject it: dropped once if so

    # --- chat ---------------------------------------------------------------------------------
    def _raw_call(self, system: str, user: str, schema: type[BaseModel]) -> RawReply:
        while True:
            body = self._body(system, user, schema, self.mode)
            resp = self._send(lambda: self.http.post(f"{self.base_url}/chat/completions", headers=self._headers(),
                                                     json=body, timeout=self.timeout_s))
            if resp.is_success:
                return self._reply(resp)
            said = server_message(resp)
            if resp.status_code == 400 and "temperature" in said.lower() and self._send_temperature:
                self._send_temperature = False
                continue
            if resp.status_code in (400, 422) and not is_model_error(said) and self.mode != MODES[-1]:
                self.mode = MODES[MODES.index(self.mode) + 1]       # provider or model rejected this mode: step down
                continue
            self._raise_for(resp, said)

    def _body(self, system: str, user: str, schema: type[BaseModel], mode: str) -> dict:
        schema_json = schema.model_json_schema()
        if mode != "json_schema":
            system = system + SCHEMA_NOTE.format(schema=json.dumps(schema_json))
        body: dict = {"model": self.model,
                      "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if self._send_temperature:
            body["temperature"] = self.temperature
        # OpenAI's own API replaced max_tokens with max_completion_tokens (newer models refuse the old name)
        body["max_completion_tokens" if self.provider == "openai" else "max_tokens"] = self.max_output_tokens
        if mode == "json_schema":
            name = re.sub(r"[^A-Za-z0-9_-]", "_", schema.__name__)[:64]
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": name, "schema": schema_json, "strict": False}}
        elif mode == "json_object":
            body["response_format"] = {"type": "json_object"}
        return body

    def _reply(self, resp: httpx.Response) -> RawReply:
        data = self._json_body(resp)
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMUnavailable(f"{self.provider} sent an unexpected answer (no message content).") from exc
        usage = data.get("usage") or {}
        return RawReply(text=content or "", prompt_tokens=int_or_none(usage.get("prompt_tokens")),
                        completion_tokens=int_or_none(usage.get("completion_tokens")),
                        truncated=choice.get("finish_reason") == "length")

    # --- models and health ----------------------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

    def _list_models(self) -> list[str]:
        resp = self._send(lambda: self.http.get(f"{self.base_url}/models", headers=self._headers(), timeout=self.timeout_s))
        if not resp.is_success:
            self._raise_for_list(resp)
        data = self._json_body(resp)
        items = data.get("data") or data.get("models") or []
        return [_bare(str(m.get("id") or m.get("name"))) for m in items if isinstance(m, dict)]

    def _raise_for_list(self, resp: httpx.Response) -> None:
        """A failed model-list request is an auth or availability problem, never 'model not found'."""
        if resp.status_code in (401, 403):
            self._raise_for(resp)
        raise LLMUnavailable(f"{self.provider} answered HTTP {resp.status_code} for its model list: "
                             f"{self._m(server_message(resp))}")

    def health(self) -> ProviderHealth:
        names = self._list_models()
        available = _bare(self.model) in names if names else None
        if available is False:
            msg = f"{self.provider} is reachable but model '{self.model}' is not in its model list (check LLM_MODEL)."
        else:
            msg = f"{self.provider} is reachable."
        return ProviderHealth(self.provider, self.model, True, available, msg)
