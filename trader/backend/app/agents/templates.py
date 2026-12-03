"""Versioned prompt templates (Prompt 6): `prompts/{bull,bear,judge}.md`, each starting with a front-matter block holding its version string.

A template is loaded once, its text normalised to LF (so a Windows checkout and a Linux one hash the same) and hashed with sha256. The version
and the hash are stored with every run, so a stored run says exactly which wording produced it; changing a word changes the hash, and the
version string says by hand when the change was deliberate.
"""

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PROMPT_DIR = Path(__file__).parent / "prompts"
NAMES = ("bull", "bear", "judge")
_FRONT = re.compile(r"\A---\n(?P<head>.*?)\n---\n(?P<body>.*)\Z", re.DOTALL)


@dataclass(frozen=True)
class PromptTemplate:
    name: str
    version: str
    system: str            # the text sent as the system message
    sha256: str            # of the whole file (front matter included), line endings normalised


def parse_template(name: str, raw: str) -> PromptTemplate:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    m = _FRONT.match(text)
    if not m:
        raise ValueError(f"prompt {name}: the file must start with a front-matter block (--- / version: ... / ---)")
    versions = [ln.split(":", 1)[1].strip() for ln in m.group("head").splitlines() if ln.startswith("version:")]
    if len(versions) != 1 or not versions[0]:
        raise ValueError(f"prompt {name}: the front matter needs exactly one non-empty 'version:' line")
    return PromptTemplate(name, versions[0], m.group("body").strip(), hashlib.sha256(text.encode("utf-8")).hexdigest())


@lru_cache(maxsize=None)
def load_template(name: str) -> PromptTemplate:
    if name not in NAMES:
        raise ValueError(f"unknown prompt template {name!r}; the templates are {', '.join(NAMES)}")
    return parse_template(name, (PROMPT_DIR / f"{name}.md").read_text(encoding="utf-8"))
