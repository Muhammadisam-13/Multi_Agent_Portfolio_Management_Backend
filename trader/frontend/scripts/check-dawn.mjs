// Reads the Dawn items as rendered on /evidence against the running app and prints what a person sees.
import { chromium } from "playwright-core";

const FRONTEND = process.env.FRONTEND_URL ?? "http://localhost:3000";
const browser = await chromium.launch({ channel: "msedge", headless: true });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
await ctx.addInitScript(() => window.localStorage.setItem("faithfultrader.aiWarningAccepted.v1", "yes"));
const page = await ctx.newPage();
await page.goto(`${FRONTEND}/evidence`);
await page.getByTestId("evidence-count").waitFor();
await page.waitForTimeout(500);
const items = await page.getByTestId("evidence-item").filter({ hasText: "Source: Dawn" }).all();
console.log(`Dawn items shown: ${items.length}`);
for (const it of items.slice(0, 4)) {
  const link = it.getByRole("link").first();
  const paras = await it.locator("p").allInnerTexts();
  const snippet = paras[0] ?? "";
  console.log(JSON.stringify({ headline: await link.innerText(), href: await link.getAttribute("href"), snippetLength: snippet.length, snippet, sourceLine: paras[1] }));
}
const bad = (await page.getByTestId("evidence-item").allInnerTexts()).filter((t) => /â€|Ã/.test(t)).length;
console.log(`items on the page with damaged characters left: ${bad}`);
await browser.close();
