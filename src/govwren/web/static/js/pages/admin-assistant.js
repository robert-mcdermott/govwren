// Admin → Assistant: the assistant as the configuration file sets it, and whether people may
// ask GovWren questions, and who.

import { get, put } from "../core/api.js";
import { button, h } from "../core/dom.js";
import { askName, setAsk } from "../components/assistant.js";
import { banner, checkbox, submit } from "../components/form.js";
import { toast } from "../components/toast.js";
import { alert, card, pageHeader, pill } from "../components/ui.js";
import { show } from "./page.js";

const facts = (rows) => h("dl", { class: "facts" }, rows.map(([term, value]) => [h("dt", {}, term), h("dd", {}, value)]));

export function adminAssistant(main) {
  return show(main, {
    title: "Assistant",
    load: async () => (await get("/api/v1/admin/assistant", null, { fresh: true })).data,
    view: (data, reload) => {
      const configured = card({ title: "The assistant", actions: data.configured ? pill("Configured", "ok") : pill("Not set up") },
        data.configured
          ? h("div", { class: "stack" },
            facts([
              ["Speaks", data.provider],
              ...(data.region ? [["Region", data.region]] : []),
              ["Server", data.server],
              ["Model", data.model],
              ["Key", data.key_set ? `Set, in ${data.key_env}` : `None, as ${data.key_env} is empty. A server on your own machines may need none.`],
              ["Most sensitive data it may be shown", data.max_data_class_label],
            ]),
            h("p", { class: "subtle" }, "These are set under ", h("code", {}, "[assistant]"), ` in the configuration file. It suggests answers on the request form, summarizes reviews, and answers questions in ${askName()} when that is on. Everything asked of it is kept under Governance → Assistant.`))
          : h("p", {}, "No assistant is configured. Name a server and a model under ", h("code", {}, "[assistant]"), " in the configuration file, then restart GovWren."));

      const enabled = checkbox(`Let people use ${askName()}`, { checked: data.ask.enabled,
        hint: `People ask in their own words and get a short answer with its sources. ${askName()} looks only at what the person asking may see, and never shows the assistant a record above ${data.max_data_class_label}. Each question is kept, and a person may ask ${data.per_hour} an hour.` });
      const who = h("fieldset", { class: "stack-sm" }, h("legend", {}, "Who may ask"),
        data.audiences.map((choice) => h("label", { class: "choice" },
          h("input", { type: "radio", name: "audience", value: choice.key, checked: choice.key === data.ask.audience }),
          h("span", {}, choice.label))));
      const sync = () => {
        for (const radio of who.querySelectorAll("input")) radio.disabled = !enabled.input.checked;
      };
      enabled.input.addEventListener("change", sync);
      sync();
      const problem = banner();
      const save = button("Save", { kind: "btn-primary" });
      save.addEventListener("click", async () => {
        const audience = who.querySelector("input:checked")?.value ?? "everyone";
        const saved = await submit({ button: save, banner: problem,
          run: () => put("/api/v1/admin/assistant", { enabled: enabled.input.checked, audience }) });
        if (!saved) return;
        const now = saved.data.ask;
        setAsk(now.enabled && saved.data.configured ? now.audience : null);
        toast(now.enabled ? `${askName()} is on.` : `${askName()} is off.`);
        reload();
      });
      const ask = card({ title: askName(), actions: data.ask.enabled && data.configured ? pill("On", "ok") : pill("Off") },
        h("div", { class: "stack" },
          problem,
          data.configured ? null : alert("info", h("div", {}, "It stays off until an assistant is configured.")),
          enabled.node, who, h("div", {}, save)));
      return h("div", { class: "stack-lg" },
        pageHeader({ title: "Assistant", lede: `The assistant the configuration file names, and whether people may use ${askName()}.` }),
        configured, ask);
    },
  });
}
