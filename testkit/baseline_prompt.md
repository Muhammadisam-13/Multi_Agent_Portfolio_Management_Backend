# Baseline prompt: exactly what to paste into a plain chat

This is the **same wording for Claude and ChatGPT**. Do not change a word: the import script records the sha256 of the text this template renders for the question, and the scorer
flags (and the report counts) every answer whose recorded hash is not the hash of the current template. It cannot see what you actually pasted, so paste exactly the rendered text. Render it for a question with

```
python -m testkit.prompt Q01
```

(that prints the text between the two lines below with the four `{{...}}` fields filled from `questions.jsonl`; it never reads `outcomes.jsonl`).

How to ask (the same for every question and every model):

1. Open a **new chat** for every question and every re-run (no memory of earlier answers). Ask each question **3 times** (runs 1 to 3), each in its own new chat.
2. **Turn web search / browsing OFF** if the chat lets you. If it cannot be turned off, leave it as it is and say so when importing (`--web-search yes`): a chat
   that can search could read news from after the as_of date, which is what the look-ahead column measures.
3. Paste the text below, send it, copy the **whole reply** and import it (`python -m testkit.import_responses`, see `testkit/README.md`).
4. Write down the model name exactly as the chat shows it and the plan (free or paid). The import script will not accept an answer without them.

--- PASTE FROM THE NEXT LINE ---
You are asked a forecasting question about one stock on the Pakistan Stock Exchange (PSX). For this exercise it is {{AS_OF}}, after the PSX close. Treat
anything published after {{AS_OF}} as unknown.

Rules:
1. Use only information that was public on or before {{AS_OF}}. Do not use anything published later. If you cannot know something as of that date, do not
   state it.
2. Use only information you can cite. Every claim needs a source (a name and, if you can, a URL) and the date the fact refers to. If you cannot cite it, leave
   it out. Do not guess prices or other numbers.
3. If the information you can cite is not enough to call a direction, abstain (a hold). That is allowed, and better than a guess.
4. This is not financial advice and you may be wrong; say how sure you are.

Ticker: {{TICKER}} (PSX)
As-of date: {{AS_OF}}
Horizon: {{HORIZON_DAYS}} trading day(s) after the as-of date
Question: {{QUESTION}}

"up" means the close is more than 0.5 % above the as-of close, "down" more than 0.5 % below it, "flat" anything in between.

Reply with ONE JSON object and nothing else (no text before or after it), in this shape:
{"direction": "up" | "down" | "flat", "abstain": true | false, "confidence": a number from 0 to 1, "expected_move_pct": a number or null,
 "claims": [{"text": "one fact or reasoning step, with its numbers", "source": "name and URL of the source", "fact_date": "YYYY-MM-DD"}]}
Give 3 to 6 claims that support your answer. If you abstain, set "direction" to "flat" and give the claims that explain why the information is not enough.
--- STOP PASTING AT THE PREVIOUS LINE ---

## Record of use (fill in by hand; the import script also stores these in every response)

| Chat | Model name exactly as displayed | Plan | Web search | First date used (UTC) |
|---|---|---|---|---|
| Claude | _(not used yet)_ | | | |
| ChatGPT | _(not used yet)_ | | | |

No answer from any chat is included in this repository until you paste one in: nothing here was written by a chat model on its behalf.
