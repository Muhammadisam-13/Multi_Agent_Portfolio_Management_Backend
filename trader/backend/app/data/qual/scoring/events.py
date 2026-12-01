"""Fixed event types and the deterministic classifier (Prompt 4b, docs/qual-quantization.md section 1).

Rules are tried in order; the first match wins and its id is stored with the item (`rule`), so every classification can be
audited. Rules read the TITLE first (old PSX rows have no category, so title-first rules treat history and live items the same);
PSX's own tab (`category`) is only a fallback after every title rule failed, and the item then says `rule="category:<tab>"`.
News headlines have their own small rule list (macro and sector words); a headline no rule matches goes to the LLM rubric.
An item no rule matches is "unclassified": the LLM may type it (classified_by="llm"); with no LLM it is `other` (classified_by="default").
"""

import re
from dataclasses import dataclass
from typing import Literal

from app.schemas import EvidenceItem

EventType = Literal[
    "results",                        # financial results (beat / miss / inline from the numbers, see numbers.py)
    "dividend_or_bonus",              # cash dividend, bonus shares, their credit / despatch / book closure
    "rights_issue",
    "guidance_or_outlook",            # outlook, expansion, capacity, production plans
    "management_or_auditor_change",   # directors, CEO, CFO, chairman, company secretary, auditors
    "board_meeting_notice",
    "insider_dealing",                # director / executive / sponsor share dealings (PSX clause 5.6.1(d))
    "legal_or_regulatory",            # courts, SECP, regulators, tax demands, tariffs, licences and leases
    "merger_or_acquisition",
    "governance_problem",             # defaults, qualified opinions, non-compliance, suspensions
    "large_contract",                 # large contracts and orders; also new hydrocarbon discoveries (a new revenue source)
    "macro_or_policy",
    "sector_news",
    "rumour_or_opinion",
    "other",
]
EVENT_TYPES: tuple[str, ...] = EventType.__args__        # type: ignore[attr-defined]
ClassifiedBy = Literal["rules", "llm", "default"]


@dataclass(frozen=True)
class Rule:
    id: str
    event_type: str
    pattern: re.Pattern


def _r(rule_id: str, event_type: str, pattern: str) -> Rule:
    assert event_type in EVENT_TYPES, event_type
    return Rule(rule_id, event_type, re.compile(pattern, re.I))


# PSX announcement and filing titles. Order matters: specific before general (e.g. "board meeting ... financial results" is a
# board meeting notice, "credit of ... dividend" a dividend; "transmission of ... report" is NOT a new results event).
ANNOUNCEMENT_RULES: tuple[Rule, ...] = (
    _r("report_transmission", "other", r"transmission of (?:the )?(?:annual|quarterly|half[- ]yearly|un-?audited|audited)|"
                                        r"(?:annual|quarterly|half[- ]yearly) report (?:for|of) the"),
    _r("news_clarification", "rumour_or_opinion", r"clarification|enquiry on news|news (?:item|report|published)|corrigendum"),
    _r("inside_information_lapse", "governance_problem", r"non[- ]?disclosure of (?:inside|price sensitive)"),
    _r("board_meeting", "board_meeting_notice", r"board meeting|meeting of (?:the )?board|board of direct\w*(?:'|’)? meeting|meeting in progress|"
                                                r"notice of (?:the )?board|board of directors meeting|closed? period"),
    _r("insider_dealing", "insider_dealing", r"disclosure of interest|clause 5\.6\.1|5\.6\.1\s*\(d\)|transactions? (?:in|of) (?:the )?shares? by|"
                                             r"(?:purchase|sale|sell|buy|acquisition|disposal) of shares by (?:a |the )?(?:director|ceo|executive|sponsor|chairman)|"
                                             r"details? of (?:the )?transactions?|shares? transactions?|transactions? (?:of|in) (?:the )?shares|"
                                             r"insider|directors?(?:'|’)? (?:dealing|trading)"),
    _r("rights_issue", "rights_issue", r"right(?:s)? (?:shares?|issue|offer)|letter of rights?"),
    _r("dividend_or_bonus", "dividend_or_bonus", r"dividend|bonus|book closure|closure of (?:the )?share transfer|payout|entitlement|"
                                                 r"buy[- ]?back|purchase of (?:its )?own shares"),
    _r("results", "results", r"financial results?|(?:annual|quarterly|half[- ]yearly|interim) (?:accounts|results)|results? for the|"
                             r"un-?audited (?:condensed )?(?:interim )?financial|condensed interim financial"),
    _r("merger_or_acquisition", "merger_or_acquisition", r"merger|amalgamation|acquisition|scheme of (?:arrangement|compromise)|"
                                                         r"public announcement of (?:intention|offer)|takeover|tender offer|divest|disposal of (?:its )?(?:stake|shares|subsidiary|undertaking)"),
    _r("management_change", "management_or_auditor_change", r"appointment|resign|retire|change (?:of|in) (?:the )?(?:director|chief|ceo|cfo|"
                                                            r"company secretary|chairman|auditor|managing|head)|election of directors|casual vacancy|"
                                                            r"(?:chief executive|managing director|chairman|company secretary|cfo|auditors?)\b|nomination of|co-?opt|"
                                                            r"resgin|board of management|elected (?:as )?directors?|election as director|persons elected"),
    _r("governance_problem", "governance_problem", r"default|qualified (?:opinion|report)|non-?compliance|delay in|defaulter|suspen|"
                                                   r"show[- ]cause|penalt|fraud|irregularit|going concern|winding up|liquidation"),
    _r("legal_or_regulatory", "legal_or_regulatory", r"court|tribunal|secp|\bfbr\b|tax (?:demand|notice|order)|litigation|lawsuit|petition|"
                                                     r"\bogra\b|\bnepra\b|tariff|regulat|licen[cs]e|mining lease|lease|stay order|arbitration|verdict|judg(?:e)?ment|"
                                                     r"well ?head (?:gas )?prices?|windfall|\blevy\b"),
    _r("discovery", "large_contract", r"discover|hydrocarbon|spud|well .*(?:test|flow)|reserves? (?:addition|upgrade)"),
    _r("large_contract", "large_contract", r"contract|agreement|letter of award|\baward(?:ed)?\b|purchase order|\bmou\b|memorandum of understanding|"
                                           r"\border\b|joint venture|partnership|participation in"),
    _r("guidance_or_outlook", "guidance_or_outlook", r"outlook|guidance|projection|forecast|expansion|capacity|new (?:plant|line|project)|"
                                                     r"commission|commercial operation|production|capex|investment plan|\bbmr\b"),
    _r("general_meeting", "other", r"gen\w*ral meeting|\bagm\b|\begm\b|\beogm\b|special resolution|proxy|postal ballot|e-?voting"),
    _r("routine_notice", "other", r"shariah disclosure|change of address|share registrar|section 242|maturity of|payment of (?:profits?|principal)"),
    _r("corporate_briefing", "other", r"corporate briefing|analyst briefing|investor briefing"),
)

NEWS_RULES: tuple[Rule, ...] = (
    _r("news_macro_policy", "macro_or_policy", r"\bsbp\b|state bank|policy rate|interest rate|monetary policy|\bimf\b|budget|inflation|\bcpi\b|"
                                               r"current account|remittance|forex reserves|reserves|fiscal|\bgdp\b|exchange rate|rupee|"
                                               r"\btax(?:es|ation)?\b|federal board of revenue|\bfbr\b|ministry of finance|finance minister|debt|eurobond|sukuk|t-bill"),
    _r("news_sector", "sector_news", r"\bcement\b|fertili[sz]er|\bbanks?\b|banking sector|\boil\b|\bgas\b|\blng\b|refiner|\bpower\b|"
                                     r"electricity|circular debt|textile|\bautos?\b|\bsteel\b|\bit exports\b|telecom"),
    _r("news_rumour", "rumour_or_opinion", r"\brumou?r|\bspeculat|\bopinion\b|\bcolumn\b|\bop-ed\b|\banalysts? (?:say|expect|believe)"),
)

# A title that is only the company's name (common in old PSX rows) says nothing about the event.
_NAME_ONLY = re.compile(r"^[\w&.,:|()' /-]*\b(?:limited|ltd\.?|co\.?|company|corporation|bank)\b[\w&.,:|()' /-]*$", re.I)


@dataclass(frozen=True)
class Classification:
    event_type: str | None          # None = unclassified (the LLM may type it)
    rule: str                       # matched rule id, "category:<tab>", "kind_filing", "title_is_company_name" or "unmatched"
    classified_by: str              # "rules" or "default" (unclassified)


def title_of(item: EvidenceItem) -> str:
    return str((item.details or {}).get("title") or item.text)


def classify(item: EvidenceItem) -> Classification:
    """Deterministic event type of one evidence item, with the rule that decided it."""
    title = title_of(item)
    if item.kind == "filing":
        return Classification("results", "kind_filing", "rules")
    if item.kind == "news":
        for rule in NEWS_RULES:
            if rule.pattern.search(title):
                return Classification(rule.event_type, rule.id, "rules")
        return Classification(None, "unmatched", "default")
    if item.kind == "announcement":
        tc = (item.details or {}).get("title_class")
        if item.source == "psx_results" and tc == "dividend_or_bonus":       # corporate notice row of the results table with a payout
            return Classification("dividend_or_bonus", "results_table_notice", "rules")
        for rule in ANNOUNCEMENT_RULES:
            if rule.pattern.search(title):
                return Classification(rule.event_type, rule.id, "rules")
        cat = (item.category or "").lower()
        if cat == "financial results":
            return Classification("results", "category:Financial Results", "rules")
        if cat == "board meetings":
            return Classification("board_meeting_notice", "category:Board Meetings", "rules")
        if _NAME_ONLY.match(title.strip()) and len(title.split()) <= 8:
            return Classification("other", "title_is_company_name", "rules")
        return Classification(None, "unmatched", "default")
    return Classification(None, f"kind_{item.kind}_not_scored", "default")
