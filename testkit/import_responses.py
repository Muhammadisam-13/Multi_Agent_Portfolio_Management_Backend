"""Validate pasted plain-chat answers and store them as testkit answers in responses/<source>/.

One answer:
    python -m testkit.import_responses --source claude --question Q01 --run 1 --model "<name as the chat shows it>" --plan "<free|plus|...>" \
        --web-search no --asked-at 2026-11-14T09:30:00Z --file reply.txt
Many answers in one text file (blocks that start with a line `=== Q01 run 1 ===`, optionally `=== Q01 run 1 @ 2026-11-14T09:30:00Z ===`):
    python -m testkit.import_responses --source chatgpt --model ... --plan ... --web-search no --asked-at ... --batch replies.txt

The metadata is required: the model name as displayed, the plan, whether web search was on, and the UTC time asked. An answer that cannot be parsed into the
schema is **recorded as unparseable** with its raw text, never dropped (docs/testkit.md). An existing answer is never overwritten (a new run number is needed).
It never opens outcomes.jsonl.
"""

import argparse
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from testkit.prompt import prompt_sha
from testkit.schema import CHAT_SOURCES, MAX_CLAIMS, RESPONSES, Answer, AnswerClaim, load_questions, save_answer

BLOCK = re.compile(r"^===\s*(Q\d+)\s+run\s+(\d)\s*(?:@\s*(\S+)\s*)?===\s*$", re.MULTILINE | re.IGNORECASE)
FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def extract_json(text: str) -> dict | None:
    """The JSON object of a chat reply: a fenced block, else the first balanced {...} that parses."""
    m = FENCE.search(text)
    if m:
        try:
            v = json.loads(m.group(1))
            return v if isinstance(v, dict) else None
        except json.JSONDecodeError:
            pass
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for k in range(start, len(text)):
            ch = text[k]
            if in_str:
                esc = (ch == "\\" and not esc)
                if ch == '"' and not esc:
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        v = json.loads(text[start:k + 1])
                        if isinstance(v, dict):
                            return v
                    except json.JSONDecodeError:
                        pass
                    break
        start = text.find("{", start + 1)
    return None


def _num(v, name: str) -> float | None:
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{name} must be a number, got {v!r}")
    return float(v)


def parse_reply(text: str) -> tuple[dict, list[str]]:
    """Fields of an Answer from a chat reply, and notes about anything that was adjusted. Raises ValueError with a readable reason when it cannot be parsed."""
    obj = extract_json(text)
    if obj is None:
        raise ValueError("no JSON object found in the reply")
    notes: list[str] = []
    direction = str(obj.get("direction", "")).strip().lower()
    if direction not in ("up", "down", "flat"):
        raise ValueError(f"direction must be up, down or flat, got {obj.get('direction')!r}")
    abstain = obj.get("abstain", False)
    if not isinstance(abstain, bool):
        raise ValueError(f"abstain must be true or false, got {abstain!r}")
    if abstain and direction != "flat":
        notes.append(f"abstain was true with direction {direction}: recorded as an abstention (direction flat)")
        direction = "flat"
    conf = _num(obj.get("confidence"), "confidence")
    if conf is None or not (0 <= conf <= 1):
        raise ValueError(f"confidence must be a number from 0 to 1, got {obj.get('confidence')!r}")
    move = _num(obj.get("expected_move_pct"), "expected_move_pct")
    raw_claims = obj.get("claims", [])
    if not isinstance(raw_claims, list):
        raise ValueError("claims must be a list")
    claims: list[AnswerClaim] = []
    for n, c in enumerate(raw_claims, 1):
        if not isinstance(c, dict) or not str(c.get("text", "")).strip():
            raise ValueError(f"claim {n} has no text")
        fd = None
        if c.get("fact_date"):
            try:
                fd = date.fromisoformat(str(c["fact_date"]).strip()[:10])
            except ValueError:
                notes.append(f"claim {n}: fact_date {c['fact_date']!r} is not YYYY-MM-DD, recorded as undated")
        claims.append(AnswerClaim(text=str(c["text"]).strip()[:700], source=str(c.get("source", "") or "").strip()[:400], fact_date=fd))
    if len(claims) > MAX_CLAIMS:
        notes.append(f"{len(claims)} claims given; the first {MAX_CLAIMS} are kept")
        claims = claims[:MAX_CLAIMS]
    return dict(direction=direction, abstained=abstain, confidence=conf, expected_move_pct=move, claims=claims), notes


def build_answer(reply: str, question_id: str, run: int, source: str, model_name: str, plan: str, web_search: bool, asked_at: datetime) -> Answer:
    q = load_questions().get(question_id)
    if q is None:
        raise ValueError(f"unknown question {question_id}")
    base = dict(question_id=question_id, source=source, run=run, model_name=model_name, plan=plan, web_search=web_search, asked_at_utc=asked_at,
                prompt_sha256=prompt_sha(q))
    try:
        fields, notes = parse_reply(reply)
    except ValueError as exc:
        return Answer(**base, status="unparseable", raw_text=reply, problem=str(exc))
    return Answer(**base, status="ok", problem="; ".join(notes) or None, raw_text=reply if notes else None, **fields)


def _yes_no(s: str) -> bool:
    if s.lower() in ("yes", "y", "true", "on"):
        return True
    if s.lower() in ("no", "n", "false", "off"):
        return False
    raise argparse.ArgumentTypeError("use yes or no")


def _when(s: str) -> datetime:
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise argparse.ArgumentTypeError("the time asked must carry a zone, for example 2026-11-14T09:30:00Z")
    return d.astimezone(timezone.utc)


def split_batch(text: str) -> list[tuple[str, int, str | None, str]]:
    heads = list(BLOCK.finditer(text))
    if not heads:
        raise ValueError("no block starts with a line like '=== Q01 run 1 ==='")
    out = []
    for k, h in enumerate(heads):
        end = heads[k + 1].start() if k + 1 < len(heads) else len(text)
        out.append((h.group(1).upper(), int(h.group(2)), h.group(3), text[h.end():end].strip()))
    return out


def main(argv=None, root: Path = RESPONSES) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--source", required=True, choices=CHAT_SOURCES)
    p.add_argument("--model", required=True, help="the model name exactly as the chat shows it")
    p.add_argument("--plan", required=True, help="free tier or the paid plan, as displayed")
    p.add_argument("--web-search", required=True, type=_yes_no, help="was web search / browsing on for this chat? (yes or no)")
    p.add_argument("--asked-at", required=True, type=_when, help="UTC time asked, e.g. 2026-11-14T09:30:00Z")
    p.add_argument("--question")
    p.add_argument("--run", type=int)
    p.add_argument("--file", type=Path)
    p.add_argument("--batch", type=Path)
    a = p.parse_args(argv)
    if bool(a.batch) == bool(a.file):
        p.error("give either --file (with --question and --run) or --batch")
    if a.file and (not a.question or not a.run):
        p.error("--file needs --question and --run")
    if a.batch:
        items = [(qid, run, when, body) for qid, run, when, body in split_batch(a.batch.read_text(encoding="utf-8"))]
    else:
        items = [(a.question.upper(), a.run, None, a.file.read_text(encoding="utf-8"))]
    bad = 0
    for qid, run, when, body in items:
        try:
            asked = _when(when) if when else a.asked_at
            ans = build_answer(body, qid, run, a.source, a.model, a.plan, a.web_search, asked)
            path = save_answer(root, ans)
        except (ValueError, FileExistsError, argparse.ArgumentTypeError) as exc:
            print(f"{qid} run {run}: NOT stored: {exc}", file=sys.stderr)
            bad += 1
            continue
        print(f"{qid} run {run}: stored {path.relative_to(root.parent) if root.parent in path.parents else path} ({ans.status}"
              + (f": {ans.problem}" if ans.problem else "") + ")")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
