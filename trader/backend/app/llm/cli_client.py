"""Model providers that run a signed-in command-line tool instead of calling an HTTP API with a key.

- `claude_cli`: Claude Code (`claude -p`), signed in with a Claude Pro/Max subscription (`claude` then `/login`) or an API key.
- `codex_cli`: OpenAI Codex CLI (`codex exec`), signed in with a ChatGPT Plus/Pro plan (`codex login`) or an API key.

Each call starts the tool once, in an empty temporary folder, with no tools for the model to use (Claude: `--tools ""`; Codex: read-only sandbox),
no saved session, and the prompt on stdin. The JSON schema goes into the prompt; the base class validates the answer with Pydantic and re-asks once
(the same path as every other provider). The tool's own login is used: this app never reads or stores those credentials.

Flags checked against `claude --help` (Claude Code 2.1.337) and `codex exec --help` (codex-cli 0.174.0) on 2026-12-05. Output formats:
`claude -p --output-format json` prints one JSON object (`result`, `is_error`, `usage`, optional `structured_output`); `codex exec --json` prints JSONL
events (`item.completed` with an `agent_message`, `turn.completed` with `usage`, `error` / `turn.failed`) and `-o FILE` writes the last message.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from app.llm.base import LLMUnavailable, ProviderHealth
from app.llm.core import SCHEMA_NOTE, RawReply, StructuredClient, int_or_none
from app.llm.errors import AuthError, ProviderUnreachable, RateLimited

_AUTH = re.compile(r"not (signed|logged) in|log ?in|authenticat|unauthori[sz]ed|\b401\b|invalid api key|oauth|credential", re.I)
_LIMIT = re.compile(r"usage limit|rate.?limit|\b429\b|quota|too many requests|limit reached|hit your limit", re.I)
_MODEL = re.compile(r"model.{0,40}(not found|not exist|not supported|invalid|unknown|not available)|unknown model|invalid model", re.I)


@dataclass(frozen=True)
class CLIResult:
    returncode: int
    stdout: str
    stderr: str


Runner = Callable[[list[str], str, float, Path], CLIResult]


def run_subprocess(cmd: list[str], stdin: str, timeout_s: float, cwd: Path) -> CLIResult:
    """The real runner: no shell, prompt on stdin, UTF-8 both ways.

    On Windows npm installs the tools as `codex.cmd` / `claude.cmd`; CreateProcess does not look for those by bare name, so the binary is
    resolved first with `shutil.which` (which honours PATHEXT) and the full path is run."""
    resolved = shutil.which(cmd[0])
    if resolved:
        cmd = [resolved, *cmd[1:]]
    proc = subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_s,
                          cwd=str(cwd), env=os.environ.copy())
    return CLIResult(proc.returncode, proc.stdout or "", proc.stderr or "")


class CLIClient(StructuredClient):
    """Shared path: build the command, run it in an empty temp folder, map failures to the typed errors."""

    tool = ""            # what the person installs, for messages
    login_hint = ""      # how the person signs in, for messages

    def __init__(self, *, provider: str, model: str, binary: str, use_schema_flag: bool = False, runner: Runner | None = None, **kwargs):
        kwargs.pop("http", None)
        super().__init__(provider=provider, model=model, api_key=None, **kwargs)
        self.binary = binary
        self.use_schema_flag = use_schema_flag
        self._runner = runner or run_subprocess

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.model or 'default'}"

    def _run(self, cmd: list[str], stdin: str, workdir: Path) -> CLIResult:
        try:
            return self._runner(cmd, stdin, self.timeout_s, workdir)
        except FileNotFoundError as exc:
            raise LLMUnavailable(f"The {self.tool} ('{self.binary}') was not found. Install it and sign in ({self.login_hint}), "
                                 f"or set {self.provider.upper()}_PATH in backend/.env to its full path.") from exc
        except subprocess.TimeoutExpired as exc:
            raise ProviderUnreachable(f"The {self.tool} did not answer within {self.timeout_s:g} s (raise CLI_TIMEOUT_S if the model is slow).",
                                      self.provider) from exc

    def _fail(self, said: str, code: int | None = None) -> None:
        said = (said or "").strip()[:400] or f"exit code {code}"
        if _AUTH.search(said):
            raise AuthError(f"The {self.tool} is not signed in or its login has expired: {said}. Sign in on this machine ({self.login_hint}) "
                            f"as the same user that runs the backend, then retry.", self.provider)
        if _LIMIT.search(said):
            raise RateLimited(f"The {self.tool} hit a usage or rate limit: {said}. Wait for your plan's limit to reset, or switch backend.",
                              self.provider)
        if _MODEL.search(said):
            raise self._model_not_found(said)
        raise LLMUnavailable(f"The {self.tool} failed: {said}")

    def _list_models(self) -> list[str]:
        return []                                    # neither CLI lists models without a model call

    def health(self) -> ProviderHealth:
        """Cheap: the binary runs and prints its version. Whether it is signed in shows on the first real call."""
        with tempfile.TemporaryDirectory(prefix="ft-cli-") as tmp:
            res = self._run([self.binary, "--version"], "", Path(tmp))
        if res.returncode != 0:
            self._fail(res.stderr or res.stdout, res.returncode)
        version = (res.stdout or res.stderr).strip().splitlines()[0] if (res.stdout or res.stderr).strip() else "unknown version"
        return ProviderHealth(self.provider, self.model or "default", True, None,
                              f"{self.tool} found ({version}). Sign-in is checked on the first debate call.")


class ClaudeCLIClient(CLIClient):
    tool = "Claude Code CLI"
    login_hint = "run `claude` once and use /login, or `claude setup-token`"

    def __init__(self, *, model: str, binary: str = "claude", **kwargs):
        super().__init__(provider="claude_cli", model=model, binary=binary, **kwargs)

    def command(self, system: str, schema: type[BaseModel]) -> list[str]:
        cmd = [self.binary, "-p", "--output-format", "json", "--system-prompt", system, "--tools", "", "--no-session-persistence",
               "--strict-mcp-config"]
        if self.model:
            cmd += ["--model", self.model]
        if self.use_schema_flag:
            cmd += ["--json-schema", json.dumps(schema.model_json_schema())]
        return cmd

    def _raw_call(self, system: str, user: str, schema: type[BaseModel]) -> RawReply:
        system = system + SCHEMA_NOTE.format(schema=json.dumps(schema.model_json_schema()))
        with tempfile.TemporaryDirectory(prefix="ft-claude-") as tmp:
            res = self._run(self.command(system, schema), user, Path(tmp))
        data = _last_json_object(res.stdout)
        if data is None:
            self._fail(res.stderr or res.stdout, res.returncode)
            raise LLMUnavailable("The Claude Code CLI printed no JSON result.")       # _fail always raises; this keeps type checkers calm
        if data.get("is_error") or res.returncode != 0:
            self._fail(str(data.get("result") or data.get("error") or res.stderr), res.returncode)
        structured = data.get("structured_output")
        text = json.dumps(structured) if isinstance(structured, dict) else str(data.get("result") or "")
        usage = data.get("usage") or {}
        prompt = int_or_none(usage.get("input_tokens"))
        if prompt is not None:
            prompt += sum(int_or_none(usage.get(k)) or 0 for k in ("cache_creation_input_tokens", "cache_read_input_tokens"))
        return RawReply(text=text, prompt_tokens=prompt, completion_tokens=int_or_none(usage.get("output_tokens")),
                        truncated=data.get("stop_reason") == "max_tokens")


class CodexCLIClient(CLIClient):
    tool = "Codex CLI"
    login_hint = "run `codex login`"

    def __init__(self, *, model: str, binary: str = "codex", effort: str = "", **kwargs):
        # The recorded model name carries the effort ("default (effort low)"): it shows in the run details and keeps cached answers apart.
        label = f"{model or 'default'} (effort {effort})" if effort else model
        super().__init__(provider="codex_cli", model=label, binary=binary, **kwargs)
        self.cli_model = model
        self.effort = effort

    def command(self, workdir: Path, out_file: Path, schema_file: Path | None) -> list[str]:
        cmd = [self.binary, "exec", "--json", "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only", "--color", "never",
               "-C", str(workdir), "-o", str(out_file)]
        if self.cli_model:
            cmd += ["-m", self.cli_model]
        if self.effort:
            cmd += ["-c", f"model_reasoning_effort={self.effort}"]      # `codex exec -c key=value`: TOML, else the raw string
        if schema_file is not None:
            cmd += ["--output-schema", str(schema_file)]
        return cmd + ["-"]

    def _raw_call(self, system: str, user: str, schema: type[BaseModel]) -> RawReply:
        # Codex exec has no system-prompt flag: the instructions lead the prompt, clearly marked.
        prompt = ("# Instructions\n" + system + SCHEMA_NOTE.format(schema=json.dumps(schema.model_json_schema())) +
                  "\nDo not run commands or read files: everything you need is below.\n\n# Task\n" + user)
        with tempfile.TemporaryDirectory(prefix="ft-codex-") as tmp:
            workdir = Path(tmp)
            out_file = workdir / "last_message.txt"
            schema_file = None
            if self.use_schema_flag:
                schema_file = workdir / "schema.json"
                schema_file.write_text(json.dumps(schema.model_json_schema()), encoding="utf-8")
            res = self._run(self.command(workdir, out_file, schema_file), prompt, workdir)
            last = out_file.read_text(encoding="utf-8") if out_file.exists() else ""
        text, prompt_tokens, completion_tokens, error = _parse_codex_events(res.stdout)
        if error or (res.returncode != 0 and not (last or text)):
            self._fail(error or res.stderr or res.stdout, res.returncode)
        return RawReply(text=last.strip() or text, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)


def _last_json_object(stdout: str) -> dict | None:
    """The result object of `claude -p --output-format json` (the whole stdout, or its last JSON line)."""
    stdout = stdout.strip()
    if not stdout:
        return None
    try:
        data = json.loads(stdout)
        return data if isinstance(data, dict) else None
    except ValueError:
        pass
    for line in reversed(stdout.splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _parse_codex_events(stdout: str) -> tuple[str, int | None, int | None, str]:
    """From `codex exec --json` JSONL: the last agent message, the summed token usage and the first error message."""
    text, error = "", ""
    prompt: int | None = None
    completion: int | None = None
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        kind = ev.get("type", "")
        if kind == "item.completed":
            item = ev.get("item") or {}
            if item.get("type") in ("agent_message", "assistant_message") and isinstance(item.get("text"), str):
                text = item["text"]
        elif kind == "turn.completed":
            usage = ev.get("usage") or {}
            p, c = int_or_none(usage.get("input_tokens")), int_or_none(usage.get("output_tokens"))
            prompt = p if prompt is None else prompt + (p or 0)
            completion = c if completion is None else completion + (c or 0)
        elif kind in ("error", "turn.failed") and not error:
            err = ev.get("error")
            error = str((err.get("message") if isinstance(err, dict) else err) or ev.get("message") or kind)
    return text, prompt, completion, error


def cli_available(binary: str) -> bool:
    return shutil.which(binary) is not None
