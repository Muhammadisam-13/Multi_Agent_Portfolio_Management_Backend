"""Anthropic Messages API over httpx. Structured output through one forced tool call whose input_schema is the schema."""

import json

import httpx
from pydantic import BaseModel

from app.llm.base import LLMUnavailable, ProviderHealth
from app.llm.core import RawReply, StructuredClient, int_or_none, server_message

BASE_URL = "https://api.anthropic.com"
API_VERSION = "2023-06-01"
TOOL_NAME = "respond"
MAX_TOKENS = 4096


class AnthropicClient(StructuredClient):
    key_env = "ANTHROPIC_API_KEY"

    def __init__(self, *, model: str, api_key: str | None, base_url: str | None = None, **kwargs):
        super().__init__(provider="anthropic", model=model, api_key=api_key, **kwargs)
        self.base_url = (base_url or BASE_URL).rstrip("/")
        self._send_temperature = True                # some newer models reject the parameter: dropped once if so

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self._api_key, "anthropic-version": API_VERSION, "content-type": "application/json"}

    def _raw_call(self, system: str, user: str, schema: type[BaseModel]) -> RawReply:
        while True:
            body: dict = {
                "model": self.model, "max_tokens": MAX_TOKENS, "system": system,
                "messages": [{"role": "user", "content": user}],
                "tools": [{"name": TOOL_NAME, "description": f"Return the answer as a {schema.__name__} object.",
                           "input_schema": schema.model_json_schema()}],
                "tool_choice": {"type": "tool", "name": TOOL_NAME},
            }
            if self._send_temperature:
                body["temperature"] = self.temperature
            resp = self._send(lambda: self.http.post(f"{self.base_url}/v1/messages", headers=self._headers(), json=body,
                                                     timeout=self.timeout_s))
            if resp.is_success:
                return self._reply(resp)
            said = server_message(resp)
            if resp.status_code == 400 and "temperature" in said.lower() and self._send_temperature:
                self._send_temperature = False
                continue
            self._raise_for(resp, said)

    def _reply(self, resp: httpx.Response) -> RawReply:
        data = self._json_body(resp)
        blocks = data.get("content") or []
        tool = next((b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_use"), None)
        if tool is None:
            raise LLMUnavailable("anthropic answered without the forced tool call (no structured output).")
        usage = data.get("usage") or {}
        return RawReply(text=json.dumps(tool.get("input", {})), prompt_tokens=int_or_none(usage.get("input_tokens")),
                        completion_tokens=int_or_none(usage.get("output_tokens")),
                        truncated=data.get("stop_reason") == "max_tokens")

    def _list_models(self) -> list[str]:
        resp = self._send(lambda: self.http.get(f"{self.base_url}/v1/models", headers=self._headers(),
                                                params={"limit": 100}, timeout=self.timeout_s))
        if resp.status_code in (401, 403):
            self._raise_for(resp)
        if not resp.is_success:
            raise LLMUnavailable(f"anthropic answered HTTP {resp.status_code} for its model list: "
                                 f"{self._m(server_message(resp))}")
        return [str(m["id"]) for m in self._json_body(resp).get("data", []) if isinstance(m, dict) and "id" in m]

    def health(self) -> ProviderHealth:
        names = self._list_models()
        available = self.model in names if names else None
        msg = ("anthropic is reachable." if available is not False else
               f"anthropic is reachable but model '{self.model}' is not in its model list (check LLM_MODEL).")
        return ProviderHealth("anthropic", self.model, True, available, msg)
