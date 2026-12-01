"""Helpers for the LLM tests: a mocked httpx transport (no sockets), canned provider answers, a sample schema."""

import json

import httpx
from pydantic import BaseModel

KEY = "gsk_TESTKEY1234567890abcdef"


class Verdict(BaseModel):
    action: str
    confidence: float


GOOD = {"action": "BUY", "confidence": 0.6}


def chat_ok(content, prompt=11, completion=7, finish="stop"):
    body = content if isinstance(content, str) else json.dumps(content)
    return httpx.Response(200, json={"choices": [{"message": {"content": body}, "finish_reason": finish}],
                                     "usage": {"prompt_tokens": prompt, "completion_tokens": completion}})


def error(status, message, headers=None):
    return httpx.Response(status, json={"error": {"message": message}}, headers=headers or {})


class Server:
    """Serves queued responses in order for every request (an Exception is raised) and records the requests."""

    def __init__(self, *responses, models=None):
        self.responses, self.requests, self.models = list(responses), [], models

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "GET" and self.models is not None:
            return httpx.Response(200, json={"data": [{"id": m} for m in self.models]})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def bodies(self):
        return [json.loads(r.content) for r in self.requests if r.method == "POST"]

    def http(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))
