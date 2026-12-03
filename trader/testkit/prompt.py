"""Render the baseline prompt for a question: the text between the two marker lines of baseline_prompt.md with the question's fields filled in.

Reads questions.jsonl and the template. It never opens outcomes.jsonl.
"""

import argparse
import sys

from testkit.schema import PROMPT_TEMPLATE, Question, load_questions, sha256_text

START = "--- PASTE FROM THE NEXT LINE ---"
STOP = "--- STOP PASTING AT THE PREVIOUS LINE ---"


def template_text(path=PROMPT_TEMPLATE) -> str:
    text = path.read_text(encoding="utf-8")
    if START not in text or STOP not in text:
        raise ValueError(f"{path.name} must contain the lines {START!r} and {STOP!r}")
    return text.split(START, 1)[1].split(STOP, 1)[0].strip("\n") + "\n"


def render(q: Question, template: str | None = None) -> str:
    out = template if template is not None else template_text()
    for key, value in (("{{AS_OF}}", q.as_of.isoformat()), ("{{TICKER}}", q.ticker), ("{{HORIZON_DAYS}}", str(q.horizon_days)), ("{{QUESTION}}", q.question)):
        out = out.replace(key, value)
    if "{{" in out:
        raise ValueError("the template has a field this module does not fill")
    return out


def prompt_sha(q: Question) -> str:
    return sha256_text(render(q))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("question_id")
    a = p.parse_args(argv)
    qs = load_questions()
    if a.question_id not in qs:
        print(f"unknown question {a.question_id}; known: {', '.join(qs)}", file=sys.stderr)
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(render(qs[a.question_id]), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
