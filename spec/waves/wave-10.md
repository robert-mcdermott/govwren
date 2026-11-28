# Wave 10: Ask GovWren (v0.10.0)

**Goal:** anyone can ask GovWren a question in their own words, "is the enterprise chat tool approved for patient data?", "what does our policy say about publications?", "what is waiting on me?", and get a short answer that cites the records and policies it came from, drawn only from what they may see. It is off until an administrator turns it on.

**Branch:** `wave-10` · **Target version:** `0.10.0` · **Status:** ☑ released as v0.10.0 on 2026-11-27

## Exit criteria

The wave is done when, on a fresh checkout:

1. With an assistant configured and Ask GovWren turned on by an administrator, a researcher, a reviewer, and governance each ask questions of the demo organization and get answers that cite only records and policies they may see, each source a link.
2. It is off by default. While it is off, or no assistant is configured, nothing in the app mentions it and its address answers 404. An administrator can turn it on for everyone or only for the people who run the program.
3. Nothing is sent to the assistant that the person asking may not see, nor any record holding data above the assistant's data-class limit. Both are tested.
4. Every question is kept, with what was sent and what came back, where the assistant's other exchanges are kept. A person may ask a limited number of questions an hour.
5. Another assistant connected through the tool server can list and read the policies in force.
6. The assistant can be reached through Anthropic's API and through Amazon Bedrock as well as through the chat completions interface, with nothing added to GovWren's dependencies.
7. The suite passes on both databases, and the accessibility audit and keyboard check pass over every screen, the new ones included.

## Slices

| Slice | Name | Delivers | Status |
|---|---|---|---|
| 1 | Answering | Finding what bears on a question among the records, catalog, policies, and the person's own work, within what they may see and the data-class limit; an answer that cites its sources; the administrator's switch and who may ask; every exchange kept; a limit on questions an hour | ☑ |
| 2 | Ask GovWren in the app | A page to ask on, with each answer's sources linked; the assistant's administration page; the way in from the menu and the command palette | ☑ |
| 3 | Policies for other assistants | The tool server lists and reads policies in force | ☑ |
| 4 | Anthropic and Bedrock | The assistant speaks Anthropic's Messages API and Amazon Bedrock's Converse API beside the chat completions interface, over plain HTTP, with a Bedrock API key or signed AWS access keys; no sampling temperature unless one is set | ☑ |
| 5 | Release prep | Guides and the handbook, screenshots, a look at what the new surface exposes, changelog, release | ☑ |

## How it works

**GovWren finds the sources; the model only writes the answer.** For each question GovWren looks, as the person asking, in:

- the inventory: use cases, AI systems, models, datasets, and vendors, matched on reference, name, summary, and purpose, each cut to what the person may see of it by the same rule as its page;
- the catalog's standing for any tool or model among them: whether it may be used, for data up to which class, and on what terms;
- the policies in force, in the sections of their published text that match;
- the person's own work, when the question is about them;
- the program's own words: its tiers, data classes, and catalog standings, and how to ask.

The best of these, a dozen at most, are numbered and sent with the question. The model is told to answer only from them, to cite each one it uses as [1], [2], and to say plainly when they do not answer the question. The page turns each citation into a link to its source and lists the sources beneath.

This needs nothing of the model but the chat completions interface it already uses, so a small model on the organization's own machines can answer. It keeps who sees what in GovWren's code: the model is never trusted to choose what to look at. And every answer can be checked against what it was given.

**What is never sent:** a record the person may not see, or any part of one they may see only in summary; a record holding data above the assistant's `max_data_class`, which the answer then counts as left out; restricted records named in links, which appear as they do on pages, as "a record you cannot see".

**The switch.** A program setting, off by default, that only an administrator changes, on a page of its own beside the assistant's configuration. It can be on for everyone signed in, or only for those who run the program: governance, reviewers, auditors, and administrators. It does nothing unless the configuration names an assistant.

**What is kept.** Each question is an assistant exchange, like a suggested answer or a summary: who asked, what was sent, and what came back, readable by those who read everything. The page says so. A person may ask 30 questions an hour.

**Answers are plain text.** Citations become links; nothing else in an answer does, so a source that holds a link cannot put one in front of the reader.

## Decisions and notes log

| Date | Note |
|---|---|
| 2026-11-27 | Planned in place of "Stable", which moved to wave 11. Proposed after the question of whether people could ask the assistant general questions: its two jobs were suggesting form answers and summarizing a review. |
| 2026-11-27 | Off until an administrator turns it on, at the user's request. Its availability is also limited to where an assistant is configured, as the assistant's other uses are. |
| 2026-11-27 | GovWren retrieves and the model writes, rather than giving the model tools to search with. Tool calling varies between models and is weak in small local ones, and a model choosing its own lookups would make what it saw harder to account for. Policies were already kept in GovWren with their text (wave 4), so nothing new needs storing. |
| 2026-11-27 | Each question stands alone: no conversation is carried from one to the next, so what is sent is exactly what the page shows. Follow-ups can come once people have used it. |
| 2026-11-27 | Matching is by words, weighted so that a word few records share counts for more and a word in a name counts three times one in a description, with a crude stemmer. It keeps "-ation" and "-ment", after "publications" first matched every "Public … benchmark" dataset. At most two records of one name and five use cases are sent, so that units with many uses alike do not crowd out the tools and policies. Ranking reads only what the person sees of a record even in summary, so that what is found tells them nothing its page would not. |
| 2026-11-27 | The accessibility audit and keyboard check start their demo with an assistant named at an address nothing listens on, so that the assistant's screens exist to be walked without asking it anything. An answered question is audited by the assistant's screenshot script, which has a stand-in model to answer. |
| 2026-11-27 | Tried on the demo with the model the developer's demo uses: answers took under a second, cited correctly, said plainly when a tool was approved only for public data, and refused an instruction hidden in the question. |
| 2026-11-27 | Reviewed by someone who had not written it, against the eight guarantees above. Five findings, all fixed with tests; two were in older code, a use case's data class shown in a link to someone who sees it only in summary, and a lost request still listed as waiting. See `spec/reviews/2026-11-ask-govwren-review.md`. |
| 2026-11-27 | Anthropic and Bedrock added before release, at the user's request, after comparing with how a sibling project reaches models: protocols over plain HTTP, no SDKs. See ADR-0011. Found on the way: current models from more than one vendor refuse a sampling temperature, which GovWren had always sent, so it is now sent only when set. |
