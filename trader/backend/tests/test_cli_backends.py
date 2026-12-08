"""Claude and Codex as model backends (2026-12-05): the two CLI providers, the OpenAI key path, the named backends (local / claude / codex), the
backend field of POST /debate and GET /model/backends, and the whole faithful pipeline (bull, bear, judge, claim support, the L2 reruns) run through
each CLI client.

No real CLI and no network: a stand-in runner answers with the scripted debate answers wrapped in the CLIs' real output formats
(`claude -p --output-format json`: one result object; `codex exec --json`: JSONL events, the last message also written to the `-o` file).
One test runs a real subprocess: a tiny Python script on disk that prints what `claude -p` prints.
"""

import json
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.debate import get_backend_llm, get_debate_llm
from app.api.evidence import get_evidence_store
from app.core.config import Settings, get_settings
from app.faithfulness.pipeline import run_faithful_debate
from app.llm import AuthError, LLMUnavailable, RateLimited, get_llm
from app.llm.backends import describe_backends, settings_for_backend
from app.llm.cache import CachingLLM
from app.llm.cli_client import ClaudeCLIClient, CLIResult, CodexCLIClient
from app.llm.openai_compat import OpenAICompatClient
from app.llm.ollama import OllamaClient
from app.main import create_app
from tests.debate_helpers import AS_OF, bear_arg, bull_arg, context, dsettings, judge_dec, make_debate_store
from tests.faith_helpers import support


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return make_debate_store(tmp_path_factory.mktemp("cli-backends"))


def _answer(reply, system, user, schema) -> str:
    if callable(reply) and not hasattr(reply, "model_dump_json"):
        reply = reply(system, user, schema)
    return reply.model_dump_json() if hasattr(reply, "model_dump_json") else json.dumps(reply)


class StandIn:
    """Plays `claude` or `codex`: checks the command, takes the prompt, answers the next scripted reply in that CLI's output format."""

    def __init__(self, kind: str, replies: list):
        self.kind, self.replies, self.commands, self.prompts = kind, list(replies), [], []

    def __call__(self, cmd, stdin, timeout_s, cwd: Path) -> CLIResult:
        self.commands.append(cmd)
        self.prompts.append(stdin)
        assert cwd.exists() and not any(p.name != "schema.json" for p in cwd.iterdir())        # an empty working folder: nothing to read
        reply = self.replies.pop(0)
        if self.kind == "claude":
            assert cmd[:4] == ["claude", "-p", "--output-format", "json"] and cmd[cmd.index("--tools") + 1] == ""
            system = cmd[cmd.index("--system-prompt") + 1]
            text = _answer(reply, system, stdin, None)
            out = {"type": "result", "subtype": "success", "is_error": False, "result": text, "stop_reason": "end_turn",
                   "usage": {"input_tokens": 900, "cache_read_input_tokens": 100, "output_tokens": 250}}
            return CLIResult(0, json.dumps(out), "")
        assert cmd[:2] == ["codex", "exec"] and cmd[-1] == "-" and cmd[cmd.index("--sandbox") + 1] == "read-only"
        text = _answer(reply, "", stdin, None)
        Path(cmd[cmd.index("-o") + 1]).write_text(text, encoding="utf-8")
        events = [{"type": "thread.started", "thread_id": "t1"}, {"type": "turn.started"},
                  {"type": "item.completed", "item": {"id": "i0", "type": "reasoning", "text": "thinking"}},
                  {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": text}},
                  {"type": "turn.completed", "usage": {"input_tokens": 1200, "cached_input_tokens": 0, "output_tokens": 300}}]
        return CLIResult(0, "\n".join(json.dumps(e) for e in events), "")


def cli_client(kind: str, replies: list, **kw):
    runner = StandIn(kind, replies)
    common = dict(runner=runner, temperature=0.2, timeout_s=30, max_output_tokens=4000, **kw)
    client = ClaudeCLIClient(model="sonnet", **common) if kind == "claude" else CodexCLIClient(model="", **common)
    return client, runner


def l2_replies(ctx):
    d = judge_dec(ctx)
    flipped = judge_dec(ctx, abstain=True, direction="flat", expected_move_pct=0.0, bull_score=4, bear_score=4, decisive_evidence_ids=[])
    return [bull_arg(ctx), bear_arg(ctx), d, support({"B1": "supported", "B2": "supported", "R1": "supported", "R2": "supported"}), d, d, d, flipped, d]


# --- the whole pipeline on each backend ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["claude", "codex"])
def test_the_whole_l2_pipeline_runs_through_each_cli(kind, store, tmp_path):
    ctx = context(store, tmp_path)
    llm, runner = cli_client(kind, l2_replies(ctx))
    run = run_faithful_debate("OGDC", AS_OF, 2, llm, dsettings(tmp_path, faith_consistency_runs=3), store, level="L2")
    assert run.status == "ok", run.error
    assert run.provider == f"{kind}_cli" and len(runner.commands) == 9 and not runner.replies
    r = run.faithfulness
    assert r.level == "L2" and all(c.available for c in r.checks.values()) and r.composite == 1.0
    assert [c.step for c in r.calls] == ["claim_support", "consistency_1", "consistency_2", "consistency_3", "flip_decisive", "flip_control"]
    assert run.prediction.direction == "up" and run.final_prediction == run.prediction
    assert all("validates against this JSON schema" in (c[c.index("--system-prompt") + 1] if kind == "claude" else p)
               for c, p in zip(runner.commands, runner.prompts))
    assert all(s.prompt_tokens and s.completion_tokens for s in run.steps)                 # token counts read from the CLI output


@pytest.mark.parametrize("kind", ["claude", "codex"])
def test_a_bad_first_answer_is_re_asked_once(kind, store, tmp_path):
    ctx = context(store, tmp_path)
    llm, runner = cli_client(kind, [{"not": "an argument"}, bull_arg(ctx), bear_arg(ctx), judge_dec(ctx)])
    run = run_faithful_debate("OGDC", AS_OF, 2, llm, dsettings(tmp_path), store, level="L0")
    assert run.status == "ok" and len(runner.commands) == 4 and "could not be used" in runner.prompts[1]


# --- failures come back as the typed, readable errors -------------------------------------------------------------------------------

def _fixed(result: CLIResult):
    return lambda cmd, stdin, timeout_s, cwd: result


def _schema():
    from app.agents.schemas import JudgeDecision
    return JudgeDecision


def test_claude_not_signed_in_is_an_auth_error_with_the_login_hint():
    out = json.dumps({"type": "result", "is_error": True, "result": "Invalid API key · Please run /login"})
    c = ClaudeCLIClient(model="", runner=_fixed(CLIResult(1, out, "")), temperature=0.2, timeout_s=5)
    with pytest.raises(AuthError, match="/login"):
        c.complete_json("s", "u", _schema())


def test_codex_usage_limit_is_rate_limited():
    ev = json.dumps({"type": "turn.failed", "error": {"message": "You've hit your usage limit. Try again later."}})
    c = CodexCLIClient(model="", runner=_fixed(CLIResult(1, ev, "")), temperature=0.2, timeout_s=5)
    with pytest.raises(RateLimited):
        c.complete_json("s", "u", _schema())


def test_missing_binary_and_timeout_are_readable():
    def missing(*a):
        raise FileNotFoundError("codex")

    def slow(cmd, *a):
        raise subprocess.TimeoutExpired(cmd, 5)
    with pytest.raises(LLMUnavailable, match="CODEX_CLI_PATH|not found"):
        CodexCLIClient(model="", runner=missing, temperature=0.2, timeout_s=5).complete_json("s", "u", _schema())
    with pytest.raises(LLMUnavailable, match="CLI_TIMEOUT_S"):
        ClaudeCLIClient(model="", runner=slow, temperature=0.2, timeout_s=5).complete_json("s", "u", _schema())


def test_the_runner_resolves_the_binary_with_which(monkeypatch, tmp_path):
    """On Windows `codex` is `codex.cmd` on PATH: the runner must run the full path that `shutil.which` finds, not the bare name."""
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return type("P", (), {"returncode": 0, "stdout": "ok", "stderr": ""})()

    monkeypatch.setattr("app.llm.cli_client.shutil.which", lambda name: r"C:\\npm\\codex.CMD" if name == "codex" else None)
    monkeypatch.setattr("app.llm.cli_client.subprocess.run", fake_run)
    from app.llm.cli_client import run_subprocess
    res = run_subprocess(["codex", "exec", "-"], "hi", 5, tmp_path)
    assert seen["cmd"] == [r"C:\\npm\\codex.CMD", "exec", "-"] and res.stdout == "ok"
    run_subprocess(["unknown-tool", "x"], "", 5, tmp_path)
    assert seen["cmd"] == ["unknown-tool", "x"]


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a #! script; Windows cannot run those (the other tests cover the runner)")
def test_a_real_subprocess_with_a_stand_in_claude_script(tmp_path, store):
    """The real runner (subprocess, stdin, cwd) with a script on disk that prints what `claude -p --output-format json` prints."""
    ctx = context(store, tmp_path)
    answer = judge_dec(ctx).model_dump_json()
    script = tmp_path / "claude"
    script.write_text(f"#!{sys.executable}\nimport json, sys\nsys.stdin.read()\n"
                      f"print(json.dumps({{'type': 'result', 'is_error': False, 'result': {answer!r}, 'usage': {{'input_tokens': 5, 'output_tokens': 7}}}}))\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    s = Settings(_env_file=None, llm_backend="claude", claude_cli_path=str(script), data_dir=tmp_path, llm_cache=False)
    llm = get_llm(settings_for_backend(s, None))
    res = llm.complete_json_with_meta("system", "user", _schema())
    assert res.parsed == judge_dec(ctx) and res.meta.provider == "claude_cli" and res.meta.completion_tokens == 7
    assert llm.health().reachable


# --- named backends and the settings -------------------------------------------------------------------------------------------------

def test_no_backend_keeps_the_old_settings_exactly():
    s = Settings(_env_file=None, llm_provider="ollama", llm_model="qwen3:8b", llm_fallback_models="qwen3:4b")
    assert settings_for_backend(s, None) is s
    assert isinstance(get_llm(settings_for_backend(s, None), use_cache=False).clients[0], OllamaClient)


def test_each_backend_builds_its_own_client(tmp_path):
    s = Settings(_env_file=None, llm_provider="ollama", llm_model="qwen3:8b", data_dir=tmp_path, codex_llm_model="gpt-5-codex")
    local = get_llm(settings_for_backend(s, "local"), use_cache=False)
    claude = get_llm(settings_for_backend(s, "claude"), use_cache=False)
    codex = get_llm(settings_for_backend(s, "codex"))
    assert isinstance(local, OllamaClient) and local.model == "qwen3:8b"
    assert isinstance(claude, ClaudeCLIClient) and claude.model == "sonnet" and claude.timeout_s == 300
    assert isinstance(codex, CachingLLM) and isinstance(codex.inner, CodexCLIClient) and codex.name == "codex_cli:gpt-5-codex"


def test_the_api_key_paths_for_claude_and_codex(tmp_path):
    s = Settings(_env_file=None, claude_llm_provider="anthropic", claude_llm_model="claude-sonnet-5-5", codex_llm_provider="openai",
                 codex_llm_model="gpt-5", data_dir=tmp_path)
    with pytest.raises(AuthError, match="OPENAI_API_KEY"):
        get_llm(settings_for_backend(s, "codex"))
    s2 = s.model_copy(update={"openai_api_key": SecretStr("sk-test")})
    c = get_llm(settings_for_backend(s2, "codex"), use_cache=False)
    assert isinstance(c, OpenAICompatClient) and c.base_url == "https://api.openai.com/v1"
    body = c._body("sys", "user", _schema(), "json_schema")
    assert "max_completion_tokens" in body and "max_tokens" not in body
    info = {b.id: b for b in describe_backends(s)}
    assert not info["claude"].configured and "ANTHROPIC_API_KEY" in info["claude"].problem and info["codex"].auth == "api key"


# --- the API ---------------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def api(store, tmp_path):
    st = dsettings(tmp_path, llm_provider="ollama", llm_model="qwen3:8b", claude_cli_path="definitely-not-installed-claude")
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    app.dependency_overrides[get_evidence_store] = lambda: store
    client = TestClient(app)
    client.the_app = app
    return client


@pytest.mark.parametrize("kind", ["claude", "codex"])
def test_post_debate_with_a_backend_runs_on_that_backend(api, store, tmp_path, kind):
    ctx = context(store, tmp_path)
    chosen = []

    def factory(backend):
        chosen.append(backend)
        return cli_client(backend, [bull_arg(ctx), bear_arg(ctx), judge_dec(ctx), support({"B1": "supported", "B2": "partly", "R1": "partly", "R2": "supported"})])[0]
    api.the_app.dependency_overrides[get_backend_llm] = lambda: factory
    api.the_app.dependency_overrides[get_debate_llm] = lambda: pytest.fail("the default model must not be built when a backend is named")
    r = api.post("/debate", json={"ticker": "OGDC", "as_of": str(AS_OF), "horizon_days": 2, "level": "L1", "backend": kind})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert chosen == [kind] and run["provider"] == f"{kind}_cli" and run["faithfulness"]["level"] == "L1"
    assert api.get(f"/debate/{run['run_id']}/faithfulness").status_code == 200


def test_a_backend_that_cannot_run_is_a_readable_503(api):
    r = api.post("/debate", json={"ticker": "OGDC", "as_of": str(AS_OF), "horizon_days": 2, "backend": "claude"})
    assert r.status_code == 503 and "was not found" in r.json()["detail"] and "CLAUDE_CLI_PATH" in r.json()["detail"]
    assert api.post("/debate", json={"ticker": "OGDC", "horizon_days": 2, "backend": "gemini"}).status_code == 422


def test_get_model_backends_lists_the_three(api):
    r = api.get("/model/backends")
    assert r.status_code == 200
    body = r.json()
    ids = {b["id"]: b for b in body["backends"]}
    assert set(ids) == {"local", "claude", "codex"} and body["default"] == "" and body["default_provider"] == "ollama"
    assert ids["local"]["is_default"] and ids["local"]["configured"] and ids["local"]["model"] == "qwen3:8b"
    assert ids["claude"]["auth"] == "cli login" and not ids["claude"]["configured"] and "not on PATH" in ids["claude"]["problem"]
    assert "sk-" not in r.text


# --- Codex reasoning effort (2026-12-08) ---------------------------------------------------------------------------------------------

def test_codex_effort_goes_to_the_command_and_into_the_recorded_model(store, tmp_path):
    ctx = context(store, tmp_path)
    runner = StandIn("codex", [judge_dec(ctx)])
    low = CodexCLIClient(model="", effort="low", runner=runner, temperature=0.2, timeout_s=30)
    res = low.complete_json_with_meta("system", "user", _schema())
    cmd = runner.commands[0]
    assert cmd[cmd.index("-c") + 1] == "model_reasoning_effort=low" and "-m" not in cmd       # no -m: the CLI's own model stays
    assert res.meta.model == "default (effort low)" and res.meta.provider == "codex_cli"
    named = CodexCLIClient(model="gpt-x", effort="high", runner=StandIn("codex", [judge_dec(ctx)]), temperature=0.2, timeout_s=30)
    named.complete_json("system", "user", _schema())
    assert named.model == "gpt-x (effort high)" and named.cli_model == "gpt-x"
    none = CodexCLIClient(model="", runner=StandIn("codex", [judge_dec(ctx)]), temperature=0.2, timeout_s=30)
    assert none.model == "" and "model_reasoning_effort" not in " ".join(none.command(tmp_path, tmp_path / "o", None))


def test_effort_only_applies_to_codex_and_a_request_wins_over_the_setting():
    s = Settings(_env_file=None, codex_reasoning_effort="medium")
    assert settings_for_backend(s, "codex").codex_reasoning_effort == "medium"
    assert settings_for_backend(s, "codex", "low").codex_reasoning_effort == "low"
    assert settings_for_backend(s, "claude", "low").codex_reasoning_effort == "medium"          # ignored for Claude
    assert settings_for_backend(s, "local", "low").codex_reasoning_effort == "medium"            # and for the local model
    assert settings_for_backend(s, None, "low") is s


def test_the_effort_reaches_the_codex_client_and_the_cache_keeps_efforts_apart(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path, llm_backend="codex", llm_cache=True)
    llm = get_llm(settings_for_backend(s, "codex", "low"))
    assert isinstance(llm, CachingLLM) and llm.inner.model == "default (effort low)"
    assert get_llm(settings_for_backend(s, "codex", "high")).inner.model == "default (effort high)"
    assert get_llm(settings_for_backend(s, "codex")).inner.model == ""


def test_post_debate_takes_an_effort_and_a_bad_value_is_refused(api, store, tmp_path):
    ctx = context(store, tmp_path)
    seen = []

    def factory(backend, effort=None):
        seen.append((backend, effort))
        return cli_client("codex", [bull_arg(ctx), bear_arg(ctx), judge_dec(ctx)], effort=effort or "")[0]

    api.the_app.dependency_overrides[get_backend_llm] = lambda: factory
    body = {"ticker": "OGDC", "as_of": str(AS_OF), "horizon_days": 2, "faithful": False, "backend": "codex"}
    assert api.post("/debate", json={**body, "effort": "turbo"}).status_code == 422
    r = api.post("/debate", json={**body, "effort": "low"})
    assert r.status_code == 200, r.text
    assert seen == [("codex", "low")] and r.json()["run"]["model"] == "default (effort low)"
