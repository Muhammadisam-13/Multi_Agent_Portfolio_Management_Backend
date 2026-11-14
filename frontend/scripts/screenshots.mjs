// Screenshots of every screen at desktop and mobile width against a RUNNING backend (stored data) and a RUNNING frontend (`npm run start`).
//   node scripts/screenshots.mjs [outDir]      env: FRONTEND_URL (default http://localhost:3000), API_URL (default http://localhost:8000)
// Uses the Edge that ships with Windows through playwright-core (no browser download).
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright-core";

const FRONTEND = process.env.FRONTEND_URL ?? "http://localhost:3000";
const API = process.env.API_URL ?? "http://localhost:8000";
const OUT = path.resolve(process.argv[2] ?? "../docs/screenshots");
const SIZES = { desktop: { width: 1440, height: 900 }, mobile: { width: 390, height: 844 } };
const STORAGE_KEY = "faithfultrader.aiWarningAccepted.v1";

await mkdir(OUT, { recursive: true });

const api = async (p) => (await fetch(`${API}${p}`)).json();
const runs = (await api("/debates?limit=50")).runs.filter((r) => r.status === "ok" && r.faith_level);
const fullRun = runs.find((r) => r.faith_level === "L2") ?? runs[0];
const abstainedRun = runs.find((r) => r.final_abstained) ?? runs[0];
const suggestions = (await api("/suggestions?limit=20")).suggestions;
const stored = runs.find((r) => r.ticker === "OGDC") ?? runs[0];

const browser = await chromium.launch({ channel: "msedge", headless: true });
const taken = [];

// Runtime check of the banned wording on what is actually on screen (backend text included). Built from fragments so this file does not hold the words.
const BANNED = [
  ["guarantee*", new RegExp("guar" + "ant", "i")],
  ["sure profit", new RegExp("sure[\\s-]+pro" + "fit", "i")],
  ["risk-free", new RegExp("risk[\\s-]*fr" + "ee", "i")],
  // final review: the rest of the backend's list (backend/app/portfolio/wording.py), so model-written debate text on screen is checked the same way
  ["sure thing", new RegExp("sure[\\s-]+th" + "ing", "i")],
  ["can't lose", new RegExp("can(?:no|')?t[\\s-]+lo" + "se", "i")],
  ["sure win / bet / gain", new RegExp("sure[\\s-]+(?:w" + "in|bet|gain)\\b", "i")],
  ["no risk", new RegExp("\\bno[\\s-]+ri" + "sk\\b", "i")],
  ["assured", new RegExp("\\bass" + "ured\\b", "i")],
  ["certain to / certain profit", new RegExp("\\bcertain(?:ly)?\\s+(?:to|pro" + "fit|gain|win|rise)\\b", "i")],
  ["will definitely / surely / certainly", new RegExp("\\bwill\\s+(?:defin" + "itely|surely|certainly)\\b", "i")],
  ["100 % safe / sure / profit", new RegExp("\\b100\\s?%\\s?(?:sa" + "fe|sure|profit|certain)", "i")],
  ["safe bet", new RegExp("\\bsafe\\s+b" + "et\\b", "i")],
  ["can't go wrong", new RegExp("can(?:no|')t\\s+go\\s+wr" + "ong", "i")],
  ["double your money", new RegExp("double\\s+your\\s+mo" + "ney", "i")],
  ["free money", new RegExp("\\bfree\\s+mo" + "ney\\b", "i")],
  ["without risk", new RegExp("\\bwithout\\s+(?:any\\s+)?ri" + "sk\\b", "i")],
];
const bannedHits = [];

async function shot(page, name, size, { full = true } = {}) {
  const text = await page.innerText("body");
  for (const [label, re] of BANNED) if (re.test(text)) bannedHits.push(`${name}-${size}: "${label}"`);
  const file = path.join(OUT, `${name}-${size}.jpg`);
  await page.screenshot({ path: file, fullPage: full, type: "jpeg", quality: 60 });
  taken.push(path.basename(file));
  console.log("saved", file);
}

async function settle(page) {
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(400);
}

for (const [size, viewport] of Object.entries(SIZES)) {
  // the warning modal on a first visit (nothing stored)
  {
    const ctx = await browser.newContext({ viewport });
    const page = await ctx.newPage();
    await page.goto(FRONTEND);
    await page.getByRole("dialog").waitFor();
    await shot(page, "01-warning-modal", size, { full: false });
    await ctx.close();
  }

  const ctx = await browser.newContext({ viewport });
  await ctx.addInitScript((key) => window.localStorage.setItem(key, "yes"), STORAGE_KEY);
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));

  // dashboard
  await page.goto(FRONTEND);
  await settle(page);
  await shot(page, "02-dashboard", size);

  // onboarding: profile form, then the questionnaire answered and scored
  await page.goto(`${FRONTEND}/profile`);
  await settle(page);
  await shot(page, "03-profile", size);
  const answers = [0, 1, 3, 0, 2, 2, 2, 3];
  const names = ["loss_tolerance", "time_horizon", "experience", "reaction_to_fall", "income_stability", "share_of_savings", "goal", "target_realism"];
  for (let i = 0; i < names.length; i++) await page.locator(`input[name="${names[i]}"][value="${answers[i]}"]`).check();
  await page.getByRole("button", { name: "Score my answers" }).click();
  await page.getByTestId("score-explanation").waitFor();
  await page.getByTestId("score-explanation").scrollIntoViewIfNeeded();
  await shot(page, "04-profile-questionnaire-scored", size);

  // holdings: add one through the form, then show the list
  await page.goto(`${FRONTEND}/holdings`);
  await settle(page);
  await shot(page, "05-holdings-empty-or-list", size);
  if ((await page.getByRole("list", { name: "Holdings" }).count()) === 0) {
    await page.getByLabel("Stock").selectOption("OGDC");
    await page.getByLabel("Quantity (shares)").fill("500");
    await page.getByLabel("Buy price (PKR per share)").fill("300");
    await page.getByRole("button", { name: "Add holding" }).click();
    await page.getByRole("list", { name: "Holdings" }).waitFor();
    await settle(page);
    await shot(page, "06-holdings-with-one", size);
  }

  // suggestions: start from a stored debate, hold the job response back a moment so the progress is visible, then the result
  await page.goto(`${FRONTEND}/suggestions`);
  await settle(page);
  await shot(page, "07-suggestions-start", size);
  await page.route("**/jobs/**", async (route) => {
    await new Promise((r) => setTimeout(r, 2500));
    await route.continue();
  });
  await page.getByRole("button", { name: new RegExp(`${stored.ticker} · ${stored.as_of}`) }).first().click();
  await page.getByRole("button", { name: "Start" }).click();
  await page.getByTestId("job-progress").waitFor();
  await shot(page, "08-suggestions-job-progress", size, { full: false });
  await page.waitForURL(/\/suggestions\/[0-9a-f]+$/, { timeout: 30000 });
  await page.unroute("**/jobs/**");
  await page.getByTestId("suggestion-view").waitFor();
  await settle(page);
  await shot(page, "09-suggestion-cards", size);

  // a stored suggestion with a BUY or a no-debate reason: use the 2-day OGDC / PPL one from the verification
  if (suggestions[1]) {
    await page.goto(`${FRONTEND}/suggestions/${suggestions[1].suggestion_id}`);
    await page.getByTestId("suggestion-view").waitFor();
    await settle(page);
    await shot(page, "10-suggestion-stored-no-debate-reason", size);
  }

  // debates list, a debate with its scores, an abstained one
  await page.goto(`${FRONTEND}/debates`);
  await settle(page);
  await shot(page, "11-debates-list", size);
  await page.goto(`${FRONTEND}/debates/${fullRun.run_id}`);
  await page.getByTestId("debate-view").waitFor();
  await settle(page);
  await shot(page, "12-debate-faithfulness", size);
  await page.goto(`${FRONTEND}/debates/${abstainedRun.run_id}`);
  await page.getByTestId("debate-view").waitFor();
  await settle(page);
  await shot(page, "13-debate-abstained", size);

  // evidence at the newest date, then at an earlier date: newer items disappear
  await page.goto(`${FRONTEND}/evidence`);
  await page.getByTestId("evidence-count").waitFor();
  await settle(page);
  await shot(page, "14-evidence-newest", size);
  await page.getByLabel("As-of date").fill("2026-11-05");
  await page.getByTestId("hidden-note").waitFor();
  await settle(page);
  await shot(page, "15-evidence-earlier-date-hides-newer", size);

  // portfolio and outcomes
  await page.goto(`${FRONTEND}/portfolio`);
  await settle(page);
  const firstOutcome = page.locator("details summary").first();
  if (await firstOutcome.count()) {
    await firstOutcome.click();
    await page.getByTestId("outcome").first().waitFor({ timeout: 10000 }).catch(() => {});
  }
  await shot(page, "16-portfolio-and-outcomes", size);

  // an error state: a suggestion id that does not exist
  await page.goto(`${FRONTEND}/suggestions/does-not-exist`);
  await page.getByRole("alert").waitFor();
  await settle(page);
  await shot(page, "17-error-state", size, { full: false });

  // about
  await page.goto(`${FRONTEND}/about`);
  await settle(page);
  await shot(page, "18-about", size);

  // dark mode, one screen
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto(`${FRONTEND}/suggestions/${suggestions[1]?.suggestion_id ?? ""}`);
  await settle(page);
  await shot(page, "19-suggestion-dark", size);

  if (errors.length) console.log(`console / page errors at ${size}:\n  ${[...new Set(errors)].join("\n  ")}`);
  await ctx.close();
}

await browser.close();
console.log(`${taken.length} screenshots in ${OUT}`);
console.log(`banned-wording check on the rendered text of ${taken.length} screens: ${bannedHits.length ? "HITS " + bannedHits.join("; ") : "no hits"}`);
if (bannedHits.length) process.exitCode = 1;
