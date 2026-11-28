# Review of Ask GovWren, November 2026

Done in wave 10, before version 0.10.0, against the code on the `wave-10` branch. It covers what Ask GovWren added: finding the sources for a question, what is sent to the assistant, the administrator's switch, the limit on questions, the page that shows an answer, and the tool server's two new tools. The second security review, of everything up to 0.9.0, is in [2026-11-second-security-review.md](2026-11-second-security-review.md).

## How it was done

One reviewer who had taken no part in writing the feature read it against eight stated guarantees: nothing sent that the person may not see; nothing above the data-class limit; only policies in force; off unless configured and turned on by an administrator; every question kept and limited; the answer plain text with only its citations as links; no database session held while the model is asked; and the tool server never reading out a draft. Each finding was reproduced in a test before it was reported. Every fix has a test that fails without it, in `tests/test_ask.py`.

## What was found, and what was done

| # | Finding | Severity | Since | Fix |
|---|---|---|---|---|
| 1 | The count of records left out told a person the data class of a use case they see only in summary: a use above the limit was counted, one within it was sent | Low to medium | this wave | A record above the limit is counted only if the person sees it in full; one seen in summary is left out without a word |
| 2 | A link to a use case showed its data class to someone who sees that use only in summary, in Ask GovWren's sources and in the record API | Medium | 0.2.0 | A linked use case seen only in summary is shown without its data class, in the API and so in what Ask GovWren sends |
| 3 | "What is waiting on you" named use cases above the data-class limit when sent to the assistant | Low to medium | this wave | Each item says which use case it concerns, and one above the limit is left out and counted |
| 4 | "What is waiting on you" listed a request the person began but can no longer see, once made restricted with them no longer named on it | Low | 0.1.0 | Such a request is not listed, on the home page or to the assistant |
| 5 | Questions sent at the same moment all passed the hourly limit, which counted only questions already answered | Low | this wave | A person may have two questions waiting at once, and those waiting count against the limit. Each server process counts its own |

The reviewer also noted that a model or dataset above the limit could be named in another record's lists. These are now filtered as use cases are.

## Looked at and found sound

Which records are found, and how much of each is sent, follow the same rules as the record's own page. Ranking reads only what a summary shows. Restricted records and other people's drafts are not found, even when asked for by reference. Contact details and email addresses are dropped. Only the version of a policy in force is read, so a draft never displaces it, here or in the tool server. The switch needs both an assistant in the configuration and an administrator's choice, and only an administrator can change it. "Only those who run the program" means governance, reviewers, auditors, and administrators, on the server and on the page alike. A read-only token cannot ask. A question that fails is kept before the failure is reported. The page builds the answer from text alone; only a citation GovWren recognizes becomes a link, and only to a source address GovWren made. No database session is open while the model is asked.

## Left as it is, on purpose

- **Whether Ask GovWren is on is public**, in `/api/v1/meta`, as whether an assistant is configured already was. The sign-in page needs no more than that, and it tells no one anything about the organization's records.
- **The limit is counted in each server process.** With several, a person could have two questions waiting in each. They still count against the hourly limit once kept.

## What this was not

A review of the code by one reviewer, reading and running it on one machine, on SQLite, with a stand-in for the model. The answers of real models to hostile questions were tried only by hand. An organization should read what its own model answers, in the assistant's log, before opening Ask GovWren to everyone.
