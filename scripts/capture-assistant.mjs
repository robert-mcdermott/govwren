#!/usr/bin/env node
// Screenshots of the optional assistant, which the ordinary demo does not have switched on.
// Starts a stand-in model server that gives fixed answers, starts a demo configured to use
// it, and walks the places the assistant appears: the request form, a review, Ask GovWren,
// the administrator's page, and the log. This also proves the whole path: the page, GovWren's
// API, and a real request to a model server. An answered question, which the accessibility
// audit cannot reach, is audited here in every palette and mode.
//
//   node scripts/capture-assistant.mjs

import { createServer } from "node:http";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { AUDIT } from "./lib/audit.mjs";
import { openBrowser } from "./lib/browser.mjs";
import { signInAs, startDemo } from "./lib/demo-server.mjs";

const OUT = process.env.OUT ?? join(resolve(dirname(fileURLToPath(import.meta.url)), ".."), "docs", "images");
const ANSWERS = { name: "Summarizing recorded seminars", purpose: "Turn our recorded weekly seminars into short written summaries that the lab can search.",
  domain: "research", stage: "proposed", data_class: "internal", impact: "none" };
// The stand-in "summarizes" by restating what it was sent, so that the picture is true to the packet.
function summarize(packet) {
  const said = (question) => packet.answers.find((item) => item.question.startsWith(question))?.answer;
  const reviews = packet.reviews.map((review) => `${review.function}: ${review.finding ? String(review.finding).replace(/_/g, " ") : "not yet reviewed"}`);
  return [`- The request is "${packet.request}", at tier ${packet.tier}.`,
    `- It involves ${said("What is the most sensitive class") ?? "unstated"} data: ${[said("Does it involve any of these kinds")].flat().filter(Boolean).join(", ") || "no special kinds"}.`,
    `- People affected: ${[said("Who could be affected")].flat().filter(Boolean).join(", ") || "not stated"}.`,
    `- Reviews so far: ${reviews.join("; ") || "none required"}.`].join("\n");
}

// The stand-in answers a question from the sources it was sent, citing them, so that the
// picture is true to what GovWren found.
function answer(payload) {
  const tool = payload.sources.find((source) => source.kind === "AI system");
  const policy = payload.sources.find((source) => source.kind === "Policy");
  const lines = [];
  if (tool) {
    const standing = String(tool.content.catalog_status ?? "not in the catalog").split(":")[0].toLowerCase();
    lines.push(`${tool.title} is ${standing} in the catalog, for data up to ${tool.content.permitted_data_class ?? "the class its terms allow"} [${tool.n}].`);
    if (tool.content.terms) lines.push(`- Its terms: ${tool.content.terms} [${tool.n}]`);
  }
  if (policy) lines.push(`- ${policy.content.text.split(/(?<=\.)\s/)[0]} [${policy.n}]`);
  return lines.join("\n") || "The sources do not say. Look the tool up in the catalog, or ask the AI governance team.";
}

const seen = [];
const model = createServer((request, response) => {
  let body = "";
  request.on("data", (chunk) => { body += chunk; });
  request.on("end", () => {
    const asked = JSON.parse(body);
    seen.push(asked);
    const drafting = asked.messages[0].content.includes("fill in a form");
    const asking = asked.messages[0].content.startsWith("You answer questions");
    const payload = JSON.parse(asked.messages[1].content.startsWith("{") ? asked.messages[1].content : "{}");
    const content = drafting ? JSON.stringify(ANSWERS) : asking ? answer(payload) : summarize(payload);
    response.writeHead(200, { "Content-Type": "application/json" });
    response.end(JSON.stringify({ choices: [{ message: { role: "assistant", content } }] }));
  });
});
await new Promise((ready) => model.listen(8038, "127.0.0.1", ready));

const demo = await startDemo({ port: 8037, env: {
  GOVWREN_ASSISTANT_URL: "http://127.0.0.1:8038/v1", GOVWREN_ASSISTANT_MODEL: "local-model", GOVWREN_ASSISTANT_MAX_DATA_CLASS: "restricted" } });
const page = await openBrowser();
const failures = [];
const expect = (ok, what) => { if (!ok) failures.push(what); };
try {
  await page.size(1280, 800);
  await page.scheme("light");
  await signInAs(page, demo.base, "member");
  await page.goto(`${demo.base}/requests/new`);
  await page.settled();
  await page.evaluate(`(() => { const box = document.querySelector("textarea"); box.value = "We record our weekly seminars and would like short written summaries of each one."; return true; })()`);
  await page.evaluate(`[...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "Suggest answers").click()`);
  await page.waitFor(`document.body.innerText.includes("answers were suggested")`, "the suggested answers");
  expect(await page.evaluate(`[...document.querySelectorAll("input")].some((i) => i.value === "Summarizing recorded seminars")`), "the form was not filled in");
  await page.screenshot(join(OUT, "assistant-draft-light.webp"));

  await signInAs(page, demo.base, "governance");
  await page.goto(`${demo.base}/reviews`);
  await page.settled();
  const ref = await page.evaluate(`fetch("/api/v1/reviews").then((r) => r.json()).then((j) => j.data[0].ref)`);
  await page.goto(`${demo.base}/reviews?open=${ref}`);
  await page.settled();
  await page.evaluate(`[...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "Summarize with the assistant").click()`);
  await page.waitFor(`document.body.innerText.includes("Written by an AI assistant")`, "the summary");
  await page.evaluate(`[...document.querySelectorAll("h2")].find((h) => h.textContent.trim() === "Summary").scrollIntoView({ block: "start" }); window.scrollBy(0, -90)`);
  await page.screenshot(join(OUT, "assistant-summary-light.webp"));

  await signInAs(page, demo.base, "member");
  await page.goto(`${demo.base}/ask`);
  await page.settled();
  await page.evaluate(`[...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "Is the enterprise chat assistant approved for patient data?").click()`);
  await page.waitFor(`document.querySelector(".cite")`, "an answer with its sources");
  expect(await page.evaluate(`document.querySelector(".cite")?.getAttribute("href")?.startsWith("/systems/")`), "the citation does not link to the tool");
  await page.size(1280, 1180);
  await page.evaluate(`document.activeElement.blur(); window.scrollTo(0, 0)`);
  await page.screenshot(join(OUT, "ask-light.webp"));
  await page.size(1280, 800);
  for (const palette of ["wren", "slate", "garnet"]) {
    for (const mode of ["light", "dark"]) {
      await page.scheme(mode);
      await page.evaluate(`document.documentElement.dataset.palette = ${JSON.stringify(palette)}`);
      for (const finding of await page.evaluate(AUDIT)) failures.push(`Ask GovWren, answered [${palette} ${mode}]: ${finding.rule}: ${finding.detail}`);
    }
  }
  await page.scheme("light");

  await signInAs(page, demo.base, "admin");
  await page.goto(`${demo.base}/admin/assistant`);
  await page.settled();
  expect(await page.evaluate(`document.querySelector("input[type=checkbox]").checked`), "Ask GovWren is not shown as on");
  await page.screenshot(join(OUT, "admin-assistant-light.webp"));

  await signInAs(page, demo.base, "auditor");
  await page.goto(`${demo.base}/assistant`);
  await page.settled();
  expect(await page.evaluate(`document.body.innerText.includes("Summary of ${ref}")`), "the exchange is not in the log");
  expect(await page.evaluate(`document.body.innerText.includes("Ask GovWren: Is the enterprise chat assistant approved")`), "the question is not in the log");
  await page.evaluate(`document.querySelector("details").open = true`);
  await page.screenshot(join(OUT, "assistant-log-light.webp"));
  expect(seen.length === 3 && seen[0].model === "local-model", `the model server was asked ${seen.length} times`);
} catch (error) {
  const where = await page.evaluate(`location.pathname + " :: " + (document.querySelector("main")?.innerText ?? "").slice(0, 200)`).catch(() => "?");
  failures.push(`${error.message} (${where})`);
} finally {
  await page.close();
  demo.stop();
  model.close();
}
for (const failure of failures) console.log(`✗ ${failure}`);
console.log(failures.length ? `\n${failures.length} problems.` : "\n5 screenshots, the assistant answered through the whole path, and the answered question passed the audit.");
process.exit(failures.length ? 1 : 0);
