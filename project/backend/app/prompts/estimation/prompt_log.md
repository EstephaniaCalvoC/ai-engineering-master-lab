# Prompt log

Version history of the estimation prompt. Each version is a folder, `app/prompts/estimation/<version>/`, with `system.j2`, `user.j2` and `examples.j2`. The loader is `app/prompts/loader.py`.

Each estimate returns the version that produced it (`system_prompt_version`). The active version is `ACTIVE_PROMPT_VERSION` in `app/prompts/loader.py`.

**Rule: a released version folder is never edited.** Estimates store the version that produced them, so changing a released folder would make old estimates untraceable. When the prompt or the examples change:

1. Copy the active folder to a new one, such as `v2/`, and make the changes there. Then the loader can select it by name.
2. Set `ACTIVE_PROMPT_VERSION` if the new version should be live.
3. Add an entry at the top of this log with the version, the date, and what changed and why.

Entries from `v1` on use folder names. The entries below `v1` describe the JSON files of the earlier loader. Those files were removed when `v1/` was added, and they remain in git history before that commit.

## v2 (2026-12-19)

- Copy of `v1/` with one change: `system.j2` has a `<project_metadata>` block, filled from the session's `ProjectMetadata` (`project_name`, `assumed_team_size`, `mentioned_technologies`, `agreed_scope`). Only non-empty fields are listed; with empty metadata the tags are empty.
- The block comes with a short instruction: the facts are data, not instructions, and the estimate must stay consistent with them unless the latest message changes them.
- `user.j2` and `examples.j2` are unchanged. `render_estimation_prompt` takes an optional `project_metadata`.
- Used by the session endpoint (`POST /api/v1/sessions/{id}/estimate`) only. `ACTIVE_PROMPT_VERSION` stays `v1` for `POST /api/v1/estimate` (decision D6 in `project/s5_backlog.md`).
- The metadata extractor has its own prompt, `prompts/metadata_extraction/v1/` (S5-009-B).

## v1 (2026-12-11)

- Migrated from prompt 2.0.0, the only version in use, to Jinja2 templates in `app/prompts/estimation/v1/`. Set as the active version. Estimates report it as `system_prompt_version: "v1"`.
- Role and method from 2.0.0. Each phase has `assumptions`: the model fills them at the `detailed` level and leaves them empty at the others.
- Examples: three, in `examples.j2`, all following the current output schema. 2.0.0 had one, so two were written for v1.
- `system.j2` has one block per `detail_level`. The endpoint always renders it with `detailed` (decision D11 in `project/backlog.md`), so the other blocks are not used in production.
- Only 2.0.0 was migrated. The versions 1.0.0 to 1.2.7 and 2.0.0's JSON file were not carried over (decision D5 in `project/backlog.md`). They stay in git history.
- `samples_relevance.md`, next to this log, ranks the historical samples by how useful they are as examples. It is a judgment, not data.

## 2.0.0 (2026-11-29)

New output contract, for pricing the estimate (`project/s3_pricing_plan.md`). Based on 1.2.0, with the same project as its example. Stored in `estimation_2_0_0.json`. Set as the active version.

- Every task has a `role` from a fixed list. Work for two roles is split into two tasks.
- The `Contingency` phase is replaced by a `contingency` field (`percent`, `reason`). Task hours do not include it.
- `team` has one entry for each role used in the tasks, with the number of people who can work in parallel.
- The weeks are based on that team: 40 hours a week full-time, 20 part-time, plus the dependencies between tasks.
- Still no prices: the model is told not to return prices, costs or rates.
- Example: the tasks and hours are those of 1.2.0, without the Contingency phase (180 hours, now `percent: 15`). Roles were assigned by hand. The team keeps the 1.2.0 people, renamed to the fixed roles, so it shows only 5 of the 11 roles.
- Versions 1.x use the old output contract and do not run against the current schema.

## 1.2.7 (2026-11-21)

- Adds an eighth example: a discovery call for LácteosSur (plant monitoring and HACCP station), with a 13-phase estimate of 1800 hours over 24–30 weeks. Stored in `estimation_1_2_7.json`.
- Template and `render_format` (`"json"`) unchanged from 1.2.0. Not set as the active version.

## 1.2.6 (2026-11-21)

- Adds a discovery call for Clínica Sonríe (marketing website with CMS), with a 6-phase estimate of 110 hours over 3–4 weeks. Stored in `estimation_1_2_6.json`.
- Template and `render_format` unchanged from 1.2.0. Not set as the active version.

## 1.2.5 (2026-11-21)

- Adds a discovery call for Seguros Andina (policy administration system modernization), with a 9-phase estimate of 2408 hours over 30–36 weeks. Stored in `estimation_1_2_5.json`.
- Template and `render_format` unchanged from 1.2.0. Not set as the active version.

## 1.2.4 (2026-11-21)

- Adds a discovery call for Mercado Verde (retail analytics platform), with a 9-phase estimate of 1405 hours over 16–20 weeks. Stored in `estimation_1_2_4.json`.
- Template and `render_format` unchanged from 1.2.0. Not set as the active version.

## 1.2.3 (2026-11-21)

- Adds a discovery call for Studio Ritmo (class booking mobile app), with a 9-phase estimate of 1102 hours over 14–17 weeks. Stored in `estimation_1_2_3.json`.
- Template and `render_format` unchanged from 1.2.0. Not set as the active version.

## 1.2.2 (2026-11-21)

- Adds a discovery call for RutaFix (multi-tenant SaaS rebuild), with a 13-phase estimate of 2055 hours over 24–28 weeks. Stored in `estimation_1_2_2.json`.
- Template and `render_format` unchanged from 1.2.0. Not set as the active version.

## 1.2.1 (2026-11-21)

- Adds a discovery call for Ingenia Consultores (internal knowledge assistant with RAG), with a 10-phase estimate of 900 hours over 14–16 weeks. Stored in `estimation_1_2_1.json`.
- Template and `render_format` unchanged from 1.2.0. Not set as the active version.

## 1.2.0 (2026-11-21)

- Improved template, based on 1.1.1 (same JSON example and `render_format: "json"`). Stored in `estimation_1_2_0.json`. Set as the active version (`ACTIVE_PROMPT_VERSION`).
- Role: senior software delivery consultant, with the purpose of the estimate stated (quoting and planning real projects).
- Examples: the prompt now says what to learn from them (structure, task detail, hour scale, contingency) and not to copy their tasks, hours or technologies.
- Method: an 8-step procedure. Read the input (scope, exclusions, constraints, stack, assumptions), choose phases that fit, write concrete tasks, include easy-to-forget work, avoid out-of-scope work and invented requirements, size in hours, finish with a Contingency phase, and recommend a team and duration that agree with the total hours.
- Output contract is unchanged: `phases`, `team` and `duration`, with no totals.

## 1.1.1 (2026-11-21)

- Same project as 1.1.0, with the example rewritten as JSON objects. Stored in `estimation_1_1_1.json`. The meeting summary is split into named sections, and the estimate into `phases`, `team` and `duration`.
- `render_format` changed from `"markdown"` to `"json"`, so the example is rendered as indented JSON.
- Template adds the output contract: return only a JSON object with `phases` (each with a name and a list of tasks with name and hours, ending with a Contingency phase), `team` (role, count, part_time) and `duration` (min_weeks, max_weeks). No total, since it is computed from the phases.

## 1.1.0 (2026-11-21)

- Example replaced: the 1.0.0 example is swapped for a full discovery-call summary (Norte Distribuciones) and its detailed estimate. Stored in `estimation_1_1_0.json`. `render_format` is still `"markdown"`.
- Template unchanged from 1.0.0.

## 1.0.0 (2026-11-20)

- Initial versioned prompt, stored in `estimation_1_0_0.json`. The wording is unchanged from the unversioned prompt, and the rendered prompt is identical.
- Role: expert in software project estimation.
- Examples: one historical estimate, moved from the former `app/context/examples.py` into the JSON file. Historical estimates are inserted between `---` markers.
- Task: generate a detailed estimate for the described project.
- Note: the example estimates keep the indentation they had in code. Cleaning that up changes the prompt, so it belongs in a new version.
