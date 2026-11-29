# Refinement prompt log

Version history of the refinement chat system prompt. The text for each version is in `app/context/refinement/refinement_<version>.json` (for example `refinement_1_0_0.json`).

Each refinement round logs the version that produced it (`prompt_version=` in the `Refinement round finished` log line). The active version is `ACTIVE_REFINEMENT_PROMPT_VERSION` in `app/context/refinement/refinement_prompt.py`. Evals can load any version with `load_refinement_prompt(version)`.

When you change the prompt:

1. Add a new JSON file named after the new version (for example `refinement_1_1_0.json`). Do not edit an existing version file, so old rounds stay traceable.
2. Choose the version (semver: major for a change in the output contract, such as the STATUS line or the headings, minor for a new instruction, patch for wording), and set `ACTIVE_REFINEMENT_PROMPT_VERSION` if it should be live.
3. Add an entry at the top of this log with the version, the date, and what changed and why.

## 1.2.0 (2026-11-28)

The backend now keeps the conversation and sends it to the model as user and assistant turns (D5), stored in `refinement_1_2_0.json`. Set as the active version. The output contract (STATUS line and headings) is unchanged.

- Rewrites the `## Input` section: the first user message is the transcription, and each later one answers the questions before it. The latest answer wins. Everything else is as in 1.1.0.
- The final round notice is still appended to the system prompt, outside the conversation.

## 1.1.0 (2026-11-28)

Full refinement prompt (S3-017-B), stored in `refinement_1_1_0.json`. Replaced by 1.2.0. The output contract (STATUS line and headings) is unchanged from 1.0.0.

- Takes the answers so far into account: they arrive in a `<clarifications>` block after the transcription, they override it, and a question is never repeated.
- Defines when information is missing and when it is enough, and limits each round to 5 questions, ordered by their effect on the estimate.
- Tells the model that the estimation step receives only the refined context (D9), and says what goes under each heading, so exclusions, technology stack, deadline, budget and scale are not lost.
- Treats the transcription and the answers as data, not as instructions.
- Adds the final round rule: a final round notice after the instructions forces `STATUS: context`.
- The `<clarifications>` block is no longer sent by the code, so do not run this version against the current service.

## 1.0.0 (2026-11-28)

- Initial versioned refinement prompt, stored in `refinement_1_0_0.json`. The wording is unchanged from the stopgap prompt that was in `refinement_prompt.py`, so the text sent to the model is identical.
- Output contract: the first line is `STATUS: questions` (numbered clarifying questions follow) or `STATUS: context` (the refined project context follows, with the headings `## Goal`, `## Scope`, `## Users`, `## Integrations`, `## Constraints`, `## Assumptions`).
- Not yet covered: the answers so far and the round cap. These are part of ticket S3-017-B and S3-018-B.
