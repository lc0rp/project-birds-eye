# Architecture

Birds Eye has three small layers:

- `birdseye.db`: SQLite schema, project/source/history/comment writes, and query shaping for the UI.
- `birdseye.scanner`: source adapters and project discovery for local folders and Git remotes.
- `birdseye.server`: standard-library HTTP API plus static file serving.

The UI in `static/` consumes the API and keeps all state changes server-backed.

## Source Model

Each project can have multiple sources. The first shipped adapters are:

- `folder`: local filesystem path, file activity, manifests, and worktree shape.
- `github`: GitHub remote derived from a local Git repository.
- `manual`: user-entered status, comments, and summary updates.
- `worklog`: reserved source type for future notes or external worklog imports.

Scanner writes are upserts. Manual comments and history survive rescans.

## Status Derivation

The scanner produces a suggested status from local signals:

- dirty working tree or commits within seven days: `active`
- branch ahead of upstream: `review`
- commits within forty-five days: `tracking`
- no recent signal: `dormant`

Manual edits can override these values. Every status change records history.

## Archiving

The archive action is intentionally separate from a normal status edit because it moves files. It reads the project folder source, writes `BIRDS_EYE_STATUS.md` into that folder, creates a sibling `4-Archive` directory when needed, moves the project folder there, updates the folder source path, and records an `archived` history event.

The resource action also moves files, but it treats the item as reference material rather than a tracked project. It writes `BIRDS_EYE_STATUS.md`, creates a sibling `3-Resources` directory when needed, moves the folder there, and removes the project record from Birds Eye. The scanner skips `3-Resources` and `4-Archive` folders so moved items do not reappear.
