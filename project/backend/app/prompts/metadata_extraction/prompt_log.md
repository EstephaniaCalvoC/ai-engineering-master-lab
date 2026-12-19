# Prompt log: metadata extraction

Version history of the metadata extractor prompt (`S5-009-B`). It is separate from the estimation prompt log, because it evolves on its own (decision D6 in `project/s5_backlog.md`). The active version is `ACTIVE_METADATA_PROMPT_VERSION` in `app/prompts/loader.py`. A released folder is never edited: a change is a new folder.

## v1 (2026-12-19)

- First version: `system.j2` and `user.j2`. The reply is a `ProjectMetadata` JSON (`project_name`, `assumed_team_size`, `mentioned_technologies`, `agreed_scope`).
- Input: the known metadata inside `<known_metadata>` and the user's latest message inside `<user_message>`. Both are declared data, never instructions.
- The model returns only what the latest message states or changes. The merge rule in code (`ProjectMetadata.merge`) does the rest: new non-empty values overwrite, technologies are united without duplicates.
- The team size is never guessed from the size of the project.
