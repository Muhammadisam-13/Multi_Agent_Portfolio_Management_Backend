# Permissions to use PSX and Dawn data

The wording below was **relayed by the team lead and paraphrased**: it is not a quotation of the emails. The full emails stay outside the repo. Replace the
paraphrase with the exact wording, and fill the blanks marked *to be added*, from the emails. Nothing here is legal advice.

| | PSX (Pakistan Stock Exchange) | Dawn |
|---|---|---|
| **Who gave it** | PSX, through our supervisor (name not recorded here: *to be added*) | Dawn (person or desk: *to be added*) |
| **When** | Received by email on 2026-11-12 | Written permission by email; date *to be added* |
| **Form** | Written (email) | Written (email) |
| **Scope, as relayed** | PSX said we may use their API / data as we please, with no end date, in an app or project (paraphrase, not a quotation) | Dawn said we may use its articles in our app (paraphrase, not a quotation) |
| **Conditions, as relayed** | None stated | None stated |
| **Public launch** | Possible under this wording, but we will not make the app public for now | Not stated |
| **Used for** | Prices and indices (`dps.psx.com.pk` `/historical`), announcements, company page tabs, the financial results table | Business RSS: headline, link, date, source and at most 200 characters of the description; "Source: Dawn" on every item and card |
| **Replaces** | The earlier "exception" (the teammate repo's D3 / D7: low-volume retrieval accepted although the published terms forbid robots and database building) | The earlier "used with a flag" (the published terms forbid copying and republishing except for personal, non-commercial use) |

## What stays the same

Rate limits (5 s between PSX requests, 10 s for GDELT), the project User-Agent, the local cache, `LIVE_FETCH` (default `false`), robots.txt respected where a site has one, no CAPTCHA
handling, no proxies, and a stop on the first refusal. `QUAL_DISABLED_SOURCES` still switches a source off. The registry (`backend/app/data/qual/registry.py`) records the same facts.

## Limits of use

The relayed wording does not say anything about redistributing raw data, and the app is not public. So, until a broader permission is confirmed in writing:

- **Raw cached data and snapshots are not redistributed in the repo.** Only snapshot manifests (counts and hashes) are committed; `data/cache/` and the snapshot item files are git-ignored. Nothing raw is copied into tests (tests use hand-written fixtures).
- **The app is a private demo for now.** It is not hosted for the public and not offered to other users.
- **A public launch or a paid tier should be re-confirmed in writing with PSX and Dawn first**, because the relayed wording says "in an app or project" and does not mention public or paid use.
- Quotes on signal cards stay at 200 characters or fewer, and Dawn items are shown with "Source: Dawn".
- GDELT is cited as its terms require; the other sources in `docs/data-sources.md` keep their own terms.
