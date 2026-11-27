#!/usr/bin/env node
// The picture shown when a link to the repository or the product site is shared: GovWren's
// mark and name, what it is, and the demo's approved uses of AI by risk tier, with how its
// recent decisions were made. 1280 by 640 pixels, as GitHub asks for a repository's social
// preview.
//
// It builds a demo organization, signs in as its governance lead, and takes the two from the
// dashboard as the app draws them. They are laid out beside the words on a page of their own
// that carries the app's stylesheets, so they keep the app's colors and stay sharp. (The app
// serves them for its own pages only, so they are read here and written into the page.)
//
//   node scripts/social-preview.mjs          writes .github/social-preview.png
//
// Upload the picture on GitHub under Settings, General, Social preview. The product site
// copies it and names it in each page's preview. Run it again when the dashboard or the brand
// changes.
//
// Development use only: the demo is built in a temporary directory and removed afterwards.

import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { openBrowser } from "./lib/browser.mjs";
import { signInAs, startDemo } from "./lib/demo-server.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const out = join(root, ".github", "social-preview.png");
const [WIDTH, HEIGHT] = [1280, 640];
const wordmark = readFileSync(join(root, "src/govwren/web/static/img/wren-wordmark.svg"), "utf8")
  .replace(/^<svg /, '<svg class="og-wordmark" aria-hidden="true" ');

const SHEETS = ["tokens", "palettes", "base", "components", "pages"];

const page = (styles, tiers, decisions) => `<!doctype html>
<html lang="en" data-palette="wren">
<head>
<meta charset="utf-8">
<style>${styles}</style>
<style>
  :root { color-scheme: light; }
  html, body { margin: 0; width: ${WIDTH}px; height: ${HEIGHT}px; overflow: hidden; }
  body { background: var(--bg); font-family: var(--font); color: var(--text); }
  .og { box-sizing: border-box; height: 100%; display: grid; grid-template-columns: 520px 1fr; gap: 40px;
        align-items: center; padding: 0 48px 0 64px; border-top: 10px solid var(--accent); }
  .og-words { display: flex; flex-direction: column; gap: 26px; }
  .og-wordmark { height: 76px; width: auto; display: block; align-self: flex-start; margin-left: -8px; }
  .og h1 { margin: 0; font-size: 48px; line-height: 1.1; font-weight: 680; letter-spacing: -0.02em; }
  .og p { margin: 0; font-size: 24px; line-height: 1.38; color: var(--text-muted); }
  .og-facts { display: flex; gap: 10px; margin: 4px 0 0; padding: 0; list-style: none; }
  .og-facts li { font-size: 17px; font-weight: 600; color: var(--accent); background: var(--accent-soft);
                 padding: 6px 14px; border-radius: 999px; white-space: nowrap; }
  .og-panel { margin: 0; background: var(--surface-1); border: 1px solid var(--border); border-radius: 22px;
              padding: 26px 30px 28px; box-shadow: 0 18px 50px oklch(0.25 0.02 260 / 0.14); }
  .og-panel figcaption { font-size: 15px; font-weight: 650; letter-spacing: 0.06em; text-transform: uppercase;
                         color: var(--text-muted); margin: 0 0 16px; }
  .og-panel hr { border: 0; border-top: 1px solid var(--border); margin: 26px 0 22px; }
  .og-panel a { color: inherit; text-decoration: none; }
  .og-zoom { zoom: 1.35; }
  .og-zoom .bars { gap: 12px; }
  .og-zoom .bars li { grid-template-columns: 9rem minmax(0, 1fr) 2.5rem; }
</style>
</head>
<body>
<main class="og">
  <section class="og-words">
    ${wordmark}
    <h1>Open-source AI governance</h1>
    <p>One front door for AI requests, review matched to the risk, and a record of every use of AI, built first for research and health.</p>
    <ul class="og-facts"><li>NIST AI RMF</li><li>ISO/IEC 42001</li><li>Self-hosted</li></ul>
  </section>
  <figure class="og-panel">
    <figcaption>Approved uses of AI, by risk tier</figcaption>
    <div class="og-zoom">${tiers}</div>
    <hr>
    <figcaption>Decisions in the last 90 days</figcaption>
    <div class="og-zoom">${decisions}</div>
  </figure>
</main>
</body>
</html>`;

const demo = await startDemo({ port: 8028 });
const browser = await openBrowser();
const scratch = mkdtempSync(join(tmpdir(), "govwren-preview-"));
try {
  await browser.size(WIDTH, HEIGHT, 1);
  await browser.scheme("light");
  await signInAs(browser, demo.base, "governance");
  await browser.goto(`${demo.base}/dashboard`);
  await browser.settled();
  await browser.waitFor(`document.querySelector("main .bars .bar-fill") && document.querySelector("main .figures")`,
    "the dashboard's tiers and decisions");
  // What the two cards draw, without their headings, links, or notes.
  const [tiers, decisions] = await browser.evaluate(`(() => {
    const body = (selector) => {
      const drawn = document.querySelector(selector).cloneNode(true);
      drawn.querySelectorAll("a").forEach((link) => link.removeAttribute("href"));
      return drawn.outerHTML;
    };
    return [body("main .bars"), body("main .figures")];
  })()`);
  const styles = (await Promise.all(SHEETS.map(async (name) => {
    const answer = await fetch(`${demo.base}/css/${name}.css`);
    if (!answer.ok) throw new Error(`The app's ${name}.css could not be read`);
    return answer.text();
  }))).join("\n");
  const file = join(scratch, "preview.html");
  writeFileSync(file, page(styles, tiers, decisions));
  await browser.goto(pathToFileURL(file).href);
  await browser.waitFor(`document.fonts.status === "loaded" && getComputedStyle(document.body).backgroundColor !== "rgba(0, 0, 0, 0)"`,
    "the app's stylesheets");
  await new Promise((done) => setTimeout(done, 300));
  await browser.screenshot(out);
  console.log(`Wrote ${out} (${WIDTH} by ${HEIGHT})`);
} finally {
  await browser.close();
  demo.stop();
  rmSync(scratch, { recursive: true, force: true });
}
