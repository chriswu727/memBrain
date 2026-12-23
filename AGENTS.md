# Repository conventions

## Language

This project primarily serves English-speaking developers. Use English for repository-facing documentation, architecture specifications, API descriptions, developer-facing UI text, diagnostics, code comments, commit messages, pull requests, issues authored for the project, and release notes.

`README.md` is the default English entry point. Maintain `README.zh-CN.md` as its Chinese counterpart, with language links in both files. Keep setup instructions, implementation status, limitations, and verification claims aligned between them when making changes.

Preserve non-English text when it is intentional multilingual input, a language-recognition rule, a test fixture, or original evaluation evidence. Do not translate historical model inputs or outputs in place, or change test semantics merely to remove non-English characters. Explain quoted evidence in English and label translations separately from the original. Documentation language does not restrict the languages the memory runtime supports.

## Product boundary

memBrain is an agent plugin. The current host (for example, Codex or Claude Code) supplies semantic judgments during normal use. The plugin stores authorized observations, checks evidence and permissions, reconstructs changes and returns cited context. The one exception to the next rule is the local embedding model (multilingual-e5-small, about 135 MB), which the plugin downloads once and uses only to find messages by meaning; it generates nothing and makes no judgment. Otherwise do not bundle weights, download or load a model in a plugin, require a model key, or start another inference session. Never add a local language model. Keep operator-configured standalone integrations out of the plugin path. Distinguish tests with scripted host judgments from evidence of real host behavior.

The memory runtime is independent of third-party chat frameworks. Optional host adapters call the public API or SDK; the core must not import a chat framework or require one to run. Memory state and algorithms belong to the core. See `architecture/autonomous-runtime.contract.json` for lifecycle responsibilities and integration requirements.

## Verification and publication

Keep planned capabilities separate from implemented and verified behavior. Preserve failed results and limitations when editing documentation or translating reports.

Run local checks appropriate to the change. Do not add or trigger routine CI workflows for documentation updates. Paid model evaluations and subscription-backed tests must follow the user's authorization; documentation edits do not require them.

Use task-owned temporary roots for local verification. Where fixture teardown permits, use `tmp_path_retention_policy=failed` so successful tests do not accumulate database copies. Keep at least 2 GiB free before a large local batch. Preserve failure logs, qualification results and package identities, then remove stopped synthetic databases and rebuildable test installations/caches after use. Verify process ownership before cleanup; never remove real profiles, models, backups or source worktrees as test debris. Freeze runtime files while service or installed-package tests run so source changes cannot invalidate the running build.
