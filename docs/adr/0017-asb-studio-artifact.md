# ADR 0017: ASB Studio — a conversation-first app as a Claude Artifact

- Status: Accepted
- Date: 2026-12-30

## Context

Notes are rarely made in one shot. The person usually talks with Claude about
scope, angle and illustration, and only then generates. The existing routes
(CLI, Telegram, `generate-note.yml`, Shortcuts) take a finished instruction, and
the notes are read elsewhere.

A github.io web app cannot do this without an extra API key: a static page has
no way to use the person's Claude subscription. A Claude Artifact can, but it
cannot run Python, hold the OpenAI key, or reach GitHub.

`generate-note.yml` also runs in this public repository, so its inputs
(concept, guidance) are readable in public Actions logs.

## Decision

- **UI**: a private Artifact (`studio/index.html`) for the conversation, an
  editable production memo, the notes, and maintenance actions. Claude (on the
  subscription) is used only to talk, write the memo, and propose links.
- **Engine**: unchanged. `asb-job` (`backend/studio/`) runs one validated JSON
  request with the same pipeline as the CLI. The memo is passed as `guidance`,
  so every note still goes Input → Knowledge Object → Outputs.
- **Where it runs**: GitHub Actions in the private vault repository
  (`infra/asb-studio.yml` is the reference copy), so requests stay private.
- **Carrying**: the page stores a job in its database and fires a scheduled task,
  which starts a Claude Code session. The session follows the
  `asb-studio` skill and only runs `scripts/studio_relay.py`; it never decides
  what a note says and never sees the OpenAI key.
- **Cost cap**: every request carries `max_images`. `BudgetedImageProvider`
  counts each billable illustration request and refuses more, and the SDK's
  hidden retries are off for capped runs.
- **Source of truth**: the vault. The Artifact holds a copy of note text and
  1536 px WebP illustrations, rebuilt from the vault at any time.

## Consequences

- One generation involves three hops (session, Actions, copy back), one or
  two minutes more than running the CLI, and some of the Claude plan's usage.
- It depends on Claude-specific features (Artifacts, scheduled tasks). If they
  change, the engine, `asb-job` and all other routes keep working.
- If the page is not allowed to fire the task, it shows a sentence to paste into
  Claude Code, which runs the same skill.
- Private notes are also stored in the Artifact; it must stay unshared.

## Alternatives

- **github.io app with a GitHub token**: no conversation on the subscription.
- **Talking in a Claude Code cloud session only**: works today, but has no memo
  to review, no fixed cost display, and no place to browse notes.
