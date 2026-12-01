# Copied from Multi_Agent_Portfolio_Management_Backend/mizan/llm/ollama.py (commit ac2b73f), adapted: requests -> httpx,
# returns a Pydantic-validated object through app.llm.core.StructuredClient (the corrective retry lives there),
# JSON-schema `format` comes from schema.model_json_schema(), errors are the typed ones in app.llm.errors,
# health() reduced to a reachability + model-pulled check. Kept: <think> stripping (core.extract_json), deterministic-ish
# options, num_ctx/num_predict, keep_alive, 404 = model not pulled (with the `ollama pull` hint), token counts.
"""Ollama (local or on another machine) over httpx: POST /api/chat with a JSON-schema `format`, GET /api/tags for models.

Endpoints as documented at docs.ollama.com/api/chat and /api/errors (see the source file's header for the field list).
"""

import httpx
from pydantic import BaseModel

from app.llm.base import LLMUnavailable, ProviderHealth
from app.llm.core import RawReply, StructuredClient, int_or_none, server_message
from app.llm.errors import ModelNotFound, model_not_found_message


class OllamaClient(StructuredClient):
    def __init__(self, *, model: str, base_url: str = "http://localhost:11434", num_ctx: int = 4096,
                 num_predict: int | None = None, keep_alive: str = "10m", **kwargs):
        super().__init__(provider="ollama", model=model, api_key=None, **kwargs)
        self.base_url = base_url.rstrip("/")
        self.num_ctx, self.keep_alive = num_ctx, keep_alive
        self.num_predict = num_predict if num_predict is not None else self.max_output_tokens

    def _raw_call(self, system: str, user: str, schema: type[BaseModel]) -> RawReply:
        body = {
            "model": self.model, "stream": False, "think": False, "keep_alive": self.keep_alive,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "format": schema.model_json_schema(),
            "options": {"temperature": self.temperature, "num_ctx": self.num_ctx, "num_predict": self.num_predict},
        }
        resp = self._send(lambda: self.http.post(f"{self.base_url}/api/chat", json=body, timeout=self.timeout_s))
        if not resp.is_success:
            self._raise_for(resp)
        data = self._json_body(resp)
        content = (data.get("message") or {}).get("content")
        if not isinstance(content, str):
            raise LLMUnavailable(f"Ollama at {self.base_url} sent an unexpected answer for /api/chat (no message content).")
        return RawReply(text=content, prompt_tokens=int_or_none(data.get("prompt_eval_count")),
                        completion_tokens=int_or_none(data.get("eval_count")), truncated=data.get("done_reason") == "length")

    def _model_not_found(self, said: str = "") -> ModelNotFound:
        try:
            available = self._list_models()
        except Exception:
            available = []
        hint = f" Run `ollama pull {self.model}` on the machine that runs Ollama, then retry."
        return ModelNotFound(model_not_found_message("ollama", self.model, available, server_said=said) + hint, "ollama", available)

    def _list_models(self) -> list[str]:
        resp = self._send(lambda: self.http.get(f"{self.base_url}/api/tags", timeout=self.timeout_s))
        if not resp.is_success:
            raise LLMUnavailable(f"Ollama at {self.base_url} answered HTTP {resp.status_code} for /api/tags: "
                                 f"{server_message(resp)}")
        models = self._json_body(resp).get("models", [])
        return [str(m.get("name") or m.get("model")) for m in models if isinstance(m, dict)]

    def health(self) -> ProviderHealth:
        names = self._list_models()
        available = self.model in names or f"{self.model}:latest" in names
        msg = (f"ollama is reachable at {self.base_url}." if available else
               f"ollama is reachable at {self.base_url} but model '{self.model}' is not pulled "
               f"(run `ollama pull {self.model}`).")
        return ProviderHealth("ollama", self.model, True, available, msg)
