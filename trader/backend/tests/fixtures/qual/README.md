# Qualitative test fixtures

Small files written by hand for the tests of `app/data/qual`. **None of it is PSX, Dawn or GDELT data**: every headline, number and
document id is invented; only the *shape* follows the real answer. Each file says in a comment which cases it exists for.

| File | Used by | Content |
|---|---|---|
| `announcements_OGDC.html` | `test_qual_psx.py` | a `POST /announcements` fragment: six OGDC rows (a repeated posting, a row with no document, one row before the window) |
| `announcements_HBL.html` | same | two HBL rows |
| `company_OGDC.html` | same | the announcements box of a company page: the three tabs Financial Results / Board Meetings / Others |
| `results_page.html` | same | the financial results table: UCS and CS rows, a repeated posting, an unlisted company, a loss, an EOGM notice, a bonus, an old row |
| `dawn_feed.xml` | `test_qual_news.py` | an RSS 2.0 feed of eight invented items (name match, near-duplicate, market-wide, "luck" in lower case, ticker in capitals, no date, future date, market wrap) |
| `gdelt_tone.json`, `gdelt_volume.json` | `test_qual_gdelt.py` | `timelinetone` and `timelinevolraw` answers with five UTC days (two on a weekend gap) |
