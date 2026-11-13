"""Which qualitative sources may be called, and why (D29). The terms switch: a source marked disallowed is never called.

Each entry records what was read, when, and the decision. `allowed=False` entries are kept on purpose (with their reason) so
the manifest and the API can say what was skipped. Extra sources can be switched off in `backend/.env` with
QUAL_DISABLED_SOURCES=psx_announcements,gdelt_tone without touching code.
"""

from dataclasses import dataclass

from app.core.config import Settings


class SourceDisallowed(Exception):
    """A source is switched off (terms, refusal, or setting). Raised instead of making any request."""


@dataclass(frozen=True)
class QualSource:
    id: str
    name: str
    group: str                 # sources run by one operator: a refusal by one stops the others of the group for this run
    allowed: bool
    credibility: float         # default credibility of its items (docs/data-sources.md)
    terms_read_on: str | None
    decision: str              # one-line reason, shown in the manifest and docs
    snippet_chars: int = 0     # most characters of the source's own description we keep (0 = headline, link and date only)
    attribution: str = ""      # shown with every item and card from this source (Dawn's permission, D31): "Source: Dawn"
    quote_chars: int = 0       # Prompt 4b: most characters a signal card may quote from this source's stored text (0 = no quote).
                               # PSX and Dawn: 200, under the same open terms decision as D29 (the API already serves that text)


READ = "2026-11-12"

_PSX_TERMS = ("Terms of Use (dps.psx.com.pk footer and psx.com.pk/psx/terms-of-use) forbid spiders, robots and systematic retrieval "
              "to build databases without written permission, and caching by linking sites. Permission received (written, 2026-11-12, as relayed; "
              "docs/permissions.md, D32); rate limit, project User-Agent, the token the page itself provides and the LIVE_FETCH switch stay as "
              "before, no CAPTCHA handling. Switch off with QUAL_DISABLED_SOURCES.")

SOURCES: dict[str, QualSource] = {s.id: s for s in [
    QualSource("psx_announcements", "PSX Data Portal company announcements", "psx", True, 0.95, READ, _PSX_TERMS, quote_chars=200),
    QualSource("psx_company_page", "PSX Data Portal company page (announcement tabs)", "psx", True, 0.95, READ,
               "Same terms and the same permission as psx_announcements; read only for the tab each announcement is listed under."),
    QualSource("psx_results", "PSX financial results table (psx.com.pk)", "psx", True, 1.0, READ,
               "robots.txt allows everything but /cgi-bin/; same Terms of Use and the same permission; one page per refresh."),   # no quote: the item title is ours
    QualSource("dawn_business", "Dawn business RSS", "dawn", True, 0.7, READ,
               "robots.txt does not mention feeds; the terms forbid copying and republishing content except for personal "
               "non-commercial use and say nothing about feeds or automated access. Permission received (written, date to be added, as relayed; "
               "docs/permissions.md, D32). We keep the headline, link, date and at most 200 characters of the feed description, with "
               "\"Source: Dawn\" on every item and card.", snippet_chars=200, quote_chars=200,
               attribution="Source: Dawn"),
    QualSource("tribune_business", "Express Tribune business RSS", "tribune", False, 0.7, READ,
               "SKIPPED: tribune.com.pk/copyrights says re-use of its content is not permitted without prior written consent, and the "
               "footer says the material may not be rewritten, redistributed or derived from."),
    QualSource("brecorder_business", "Business Recorder RSS", "brecorder", False, 0.7, READ,
               "SKIPPED: its home page answered the automated fetch with HTTP 403; terms and feed were not read. Not retried."),
    QualSource("profit_business", "Profit by Pakistan Today", "profit", False, 0.7, READ,
               "SKIPPED: no feed (HTTP 404 on /feed, no RSS link on the home page) and no terms page found."),
    QualSource("mettis_business", "Mettis Global", "mettis", False, 0.7, READ,
               "SKIPPED: no feed (HTTP 404 on /feed, no RSS link) and no terms page found."),
    QualSource("thenews_business", "The News International", "thenews", False, 0.7, READ,
               "SKIPPED: no business or economy feed is advertised (only a general News feed) and no terms page was found."),
    QualSource("fipi_lipi", "Foreign / local investor flows (NCCPL, scstrade)", "flows", False, 0.9, READ,
               "SKIPPED: nccpl.com.pk answered with HTTP 403; pakistan.scstrade.com does not exist in DNS; "
               "www.scstrade.com/FIPILIPI.aspx loads its rows by JavaScript (an undocumented endpoint) and its only data-use text is "
               "'use the data for the purpose of information only'. Not reverse-engineered."),
    QualSource("gdelt_tone", "GDELT DOC 2.0 daily tone and article counts", "gdelt", True, 0.5, READ,
               "gdeltproject.org/about.html: free for any academic, commercial or governmental use and redistribution allowed, "
               "but any use must cite the GDELT Project and link https://www.gdeltproject.org/. The API covers only the last 3 months."),
]}

CITATION = "Source: The GDELT Project (https://www.gdeltproject.org/)"


class SourceGuard:
    """Decides whether a source may be called; the collector asks before every source and never calls a refused one."""

    def __init__(self, settings: Settings, sources: dict[str, QualSource] | None = None):
        self.sources = sources if sources is not None else SOURCES
        self.disabled = settings.disabled_sources
        self.blocked_groups: dict[str, str] = {}          # group -> why (a refusal during this run)

    def check(self, source_id: str) -> QualSource:
        src = self.sources.get(source_id)
        if src is None:
            raise SourceDisallowed(f"{source_id}: not in the source registry")
        if not src.allowed:
            raise SourceDisallowed(f"{source_id}: not allowed ({src.decision})")
        if source_id in self.disabled:
            raise SourceDisallowed(f"{source_id}: switched off by QUAL_DISABLED_SOURCES")
        if src.group in self.blocked_groups:
            raise SourceDisallowed(f"{source_id}: not called, {self.blocked_groups[src.group]}")
        return src

    def block_group(self, source_id: str, why: str) -> None:
        self.blocked_groups[self.sources[source_id].group] = f"its operator refused an earlier request in this run ({why})"
