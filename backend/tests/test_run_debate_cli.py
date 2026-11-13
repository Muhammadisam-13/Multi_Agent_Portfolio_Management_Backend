"""The command line: it prints the bundle size, every claim, the verdicts, the prediction, tokens and seconds, and stores the run."""

import pytest

from app.agents.run_debate import main
from app.agents.storage import DebateRepository
from app.db import make_engine
from app.llm import FakeLLM, QuotaExhausted
from tests.debate_helpers import AS_OF, bear_arg, bull_arg, context, dsettings, make_debate_store
from tests.test_debate import scripted


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return make_debate_store(tmp_path_factory.mktemp("cli-store"))


def test_the_report_has_everything_the_brief_asks_for(store, tmp_path, capsys):
    st = dsettings(tmp_path)
    code = main(["--ticker", "OGDC", "--as-of", str(AS_OF), "--horizon", "2"], settings=st, llm=FakeLLM(scripted(store, tmp_path)), store=store)
    out = capsys.readouterr().out
    assert code == 0
    for needle in ("bundle:", "shown to the agents:", "BULL  confidence", "BEAR  confidence", "B1 [quant]", "R2 [quant]", "JUDGE  direction up", "B1: partly", "R2: partly",
                   "PREDICTION  up, expected", "before fees", "tokens 0", "attempts 3", " s", "This is AI. It can be wrong and you can lose money."):
        assert needle in out, needle
    runs = DebateRepository(make_engine(st)).list("OGDC")
    assert len(runs) == 1 and runs[0].status == "ok"


def test_no_save_and_a_failed_run_have_their_own_exit_codes(store, tmp_path, capsys):
    st = dsettings(tmp_path)
    ctx = context(store, tmp_path)
    quota = QuotaExhausted("The daily token budget is used up. It resets at 00:00 UTC.", "groq", "m", "x")
    code = main(["--ticker", "OGDC", "--as-of", str(AS_OF), "--horizon", "2", "--no-save"], settings=st, llm=FakeLLM([bull_arg(ctx), quota]), store=store)
    out = capsys.readouterr().out
    assert code == 1 and "FAILED at bear: [quota_exhausted]" in out and "resets at 00:00 UTC" in out
    assert DebateRepository(make_engine(st)).list() == []
    assert main(["--ticker", "OGDC", "--as-of", "2030-01-01", "--horizon", "2"], settings=st, llm=FakeLLM([]), store=store) == 2
    assert "cannot debate" in capsys.readouterr().err
