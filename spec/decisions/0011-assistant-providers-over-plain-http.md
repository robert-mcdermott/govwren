# ADR-0011: The assistant's providers, spoken over plain HTTP

- **Status:** Accepted
- **Date:** 2026-11-27

## Context

The optional assistant (wave 7) and Ask GovWren (wave 10) asked a model through one protocol: the chat completions interface, which OpenAI, most gateways, and local servers such as Ollama and vLLM speak. Organizations that would adopt GovWren often reach models another way: Anthropic's own API, or Amazon Bedrock, where a health organization's agreements with its cloud provider already cover the data. Each of those needed a translating gateway in front of GovWren.

Each vendor offers a software development kit, and Bedrock's usually brings the whole AWS one. GovWren keeps a small set of dependencies (ADR-0002), and the assistant is off in most installations.

## Decision

- **Three protocols, spoken directly over the standard library's HTTP client**, the way GovWren already reaches the model registry: the chat completions interface (`openai`), Anthropic's Messages API (`anthropic`), and Amazon Bedrock's Converse API (`bedrock`). `[assistant] provider` names the protocol, not the vendor, so any server that speaks one works. `openai` stays the default, so a configuration written before this keeps working unchanged.
- **One question, one whole answer.** Nothing is streamed and no tools are offered: Ask GovWren finds its own sources (wave 10), and the other uses are single requests. That keeps each protocol to a few dozen lines.
- **Bedrock without the AWS SDK.** A Bedrock API key is sent as a bearer token. Otherwise access keys from the environment, with a session token when there is one, sign the request with Signature Version 4, written with the standard library and checked against AWS's published test vectors. The region goes into the address, so it is checked against the shape of an AWS region.
- **No sampling temperature unless the configuration sets one.** Current models from more than one vendor refuse it.
- **Credentials only from the environment**, as before: the configuration names the variable. A key is sent only to the address the configuration names. Bedrock also reads the AWS variables its own tools use.
- **Redirects are refused and every call has a limit on its whole length**, as for every other server GovWren calls (second security review, B5 and B6).

## Consequences

- No new dependency. A provider that speaks one of the three protocols needs only configuration.
- GovWren owns a little protocol code and must follow changes to the three APIs. Tests against stand-in servers guard the requests it sends and the answers it reads.
- Bedrock credentials from a shared AWS profile or single sign-on are not read directly: `aws configure export-credentials --format env` puts them in the environment, or a Bedrock API key is used.
- Anthropic's Messages API is called with the long-standing `anthropic-version: 2023-06-01`.

## Alternatives

- **The vendors' SDKs:** each adds dependencies (the AWS one is large), and three would still need one shape in common.
- **A library that speaks to many providers:** a large, fast-moving dependency for a feature most installations leave off.
- **Chat completions only, with a gateway in front for the rest:** what GovWren did until now. It puts one more server between GovWren and the model, run by the adopter, for the two most common ways adopters reach models.
