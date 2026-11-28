// Ask GovWren: a question in your own words, answered from what you can see, with the
// records and policies each part of the answer came from.

import { post } from "../core/api.js";
import { button, h, icon } from "../core/dom.js";
import { askName, askOn } from "../components/assistant.js";
import { banner, field, submit } from "../components/form.js";
import { alert, card, emptyState, pageHeader, pill } from "../components/ui.js";
import { show } from "./page.js";

const EXAMPLES = [
  "Is the enterprise chat assistant approved for patient data?",
  "What does our policy say about using AI in publications?",
  "What is waiting on me?",
  "Is there an approved tool for transcribing interviews?",
];

/** One line of an answer, each [n] in it a link to its source. Nothing else in it is linked. */
function cited(line, sources) {
  return line.split(/(\[\d{1,2}\])/).filter(Boolean).map((part) => {
    const number = /^\[(\d{1,2})\]$/.exec(part);
    const source = number ? sources.find((item) => item.n === Number(number[1])) : null;
    if (!source) return part;
    const label = `Source ${source.n}: ${source.title}`;
    return source.href
      ? h("a", { class: "cite", href: source.href, title: label, "aria-label": label }, String(source.n))
      : h("span", { class: "cite", title: label, "aria-label": label }, String(source.n));
  });
}

/** The answer as paragraphs and lists. Text only: nothing in it is run. */
function answerText(text, sources) {
  const out = [];
  let list = null;
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line) {
      list = null;
      continue;
    }
    const point = /^[-*•]\s+(.*)$/.exec(line);
    if (point) {
      if (!list) out.push(list = h("ul", { class: "bullets" }));
      list.append(h("li", {}, cited(point[1], sources)));
    } else {
      list = null;
      out.push(h("p", {}, cited(line, sources)));
    }
  }
  return h("div", { class: "stack-sm answer-text" }, out);
}

function sourceItem(source) {
  const title = source.href ? h("a", { href: source.href }, source.title) : h("span", {}, source.title);
  return h("li", { value: String(source.n) }, title,
    h("span", { class: "subtle" }, ` · ${[source.kind, source.ref].filter(Boolean).join(" ")}`));
}

function sourceList(found) {
  const used = found.sources.filter((source) => source.cited);
  const rest = found.sources.filter((source) => !source.cited);
  return h("div", { class: "stack-sm" },
    used.length ? h("div", { class: "stack-sm" }, h("h3", { class: "label" }, "Sources"),
      h("ol", { class: "sources" }, used.map(sourceItem))) : null,
    rest.length ? h("details", {}, h("summary", {}, `Also looked at (${rest.length})`),
      h("ol", { class: "sources" }, rest.map(sourceItem))) : null);
}

function leftOut(count) {
  if (!count) return null;
  const one = count === 1;
  return alert("info", icon("info"), h("div", {},
    `${count} ${one ? "record" : "records"} that may bear on this ${one ? "holds" : "hold"} data more sensitive than the assistant may be shown, so ${one ? "it was" : "they were"} left out. Look in the inventory for ${one ? "it" : "them"}.`));
}

function answerCard(found) {
  return card({ title: found.question }, h("div", { class: "stack" },
    h("div", { class: "row-sm wrap" }, pill("Written by an AI assistant", "warn"), h("span", { class: "subtle" }, found.model)),
    answerText(found.answer, found.sources),
    leftOut(found.left_out),
    sourceList(found),
    h("p", { class: "subtle" }, found.note)));
}

export function askPage(main) {
  return show(main, {
    title: askName(),
    view: () => {
      if (!askOn()) {
        return h("div", { class: "stack-lg" }, pageHeader({ title: askName() }),
          emptyState({ iconName: "ask", title: `${askName()} is not turned on for you`,
            text: "An administrator decides whether people can ask questions here, and who. Until then, look a tool up in the catalog." }));
      }
      const question = field("Your question", { type: "textarea", rows: 2, maxlength: 500,
        placeholder: "Such as: Is the enterprise chat assistant approved for patient data?",
        hint: "Ask about AI tools, uses, vendors, data, and policies here. Press Enter to ask." });
      const problem = banner();
      const answers = h("div", { class: "stack" });
      const go = button("Ask", { kind: "btn-primary", type: "submit" });
      const ask = async () => {
        const text = question.input.value.trim();
        question.setError(null);
        if (!text) {
          question.setError("Write your question in a few words.");
          question.input.focus();
          return;
        }
        const waiting = card({ title: text }, h("p", { class: "muted", role: "status" }, "Looking through what you can see…"));
        waiting.setAttribute("aria-busy", "true");
        answers.prepend(waiting);
        const found = await submit({ button: go, banner: problem, fields: { question },
          run: () => post("/api/v1/ask", { question: text }) });
        if (!found) {
          waiting.remove();
          return;
        }
        const done = answerCard(found.data);
        waiting.replaceWith(done);
        question.input.value = "";
        done.querySelector("h2")?.setAttribute("tabindex", "-1");
        done.querySelector("h2")?.focus();
      };
      const form = h("form", { class: "stack", onsubmit: (event) => {
        event.preventDefault();
        ask();
      } }, problem, question.node, h("div", {}, go));
      question.input.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
          event.preventDefault();
          form.requestSubmit();
        }
      });
      const examples = h("div", { class: "ask-examples" }, h("span", { class: "subtle" }, "Try:"),
        EXAMPLES.map((text) => h("button", { type: "button", class: "btn btn-sm", onclick: () => {
          question.input.value = text;
          form.requestSubmit();
        } }, text)));
      return h("div", { class: "stack-lg" },
        pageHeader({ title: askName(), lede: "Ask about the AI tools, uses, vendors, and policies here, in your own words. The answer comes only from what you can see, and says where each part of it came from." }),
        card({}, h("div", { class: "stack" }, form, examples,
          h("p", { class: "subtle" }, "Your questions and their answers are kept, and governance, auditors, and administrators can read them. Leave out personal and confidential details."))),
        h("section", { class: "stack", "aria-label": "Answers", "aria-live": "polite" }, answers));
    },
  });
}
