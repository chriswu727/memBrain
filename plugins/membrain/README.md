# memBrain for Claude Code, Codex, WorkBuddy and CodeBuddy

Automatic, local long-term memory across Claude Code, Codex, WorkBuddy and CodeBuddy sessions, shared on the same computer.

```sh
claude plugin install membrain --marketplace chriswu727/membrain
```

In Codex:

```sh
codex plugin marketplace add chriswu727/memBrain
codex plugin add membrain@membrain
```

Codex asks you to review and trust the hooks on the next start (or later with `/hooks`); untrusted hooks never run.

In WorkBuddy, add the marketplace `https://raw.githubusercontent.com/chriswu727/memBrain/main/.codebuddy-plugin/marketplace.json` under **Skills → Plugins → Add Marketplace** (WorkBuddy 5.9.3) and install **membrain**. In CodeBuddy Code:

```sh
codebuddy plugin marketplace add chriswu727/memBrain
codebuddy plugin install membrain@membrain
```

Requires [uv](https://docs.astral.sh/uv/); `uvx` is optional, since the hooks and the tool server run the runtime with `uv tool run` without it. No Docker, setup wizard or extra model API key. Without uv, or until the runtime has installed (the first session, or an installation that failed), the session-start hook tells the agent once that memory is not running and what the user can do, so the agent tells you ([wording](../../docs/reference.md#when-the-runtime-cannot-run)). This was checked with fake uv commands, not yet in a real host. In a sandbox run of the real launchers on 2026-11-19 the line was not given while uv was still installing, because the hooks waited for uv's lock until the host stopped them, and each message waited 15 seconds ([record](../../evaluations/first-run-2026-11-19.md)); the hooks now give up on that lock after 2 seconds (uv 0.9.30 or later), and while the service starts they queue the message instead of waiting for it ([record](../../evaluations/first-run-fix-2026-11-19.md)).

The runtime is downloaded as an archive pinned to a full commit, so installation does not require the Git command.

After the runtime is installed, run `membrain plugin setup` to open the guided memory page. It shows whether messages have actually arrived from your agent, helps you retry the optional local model download, and walks through checking a preference in a new session. Service readiness alone does not confirm that host hooks are trusted or recording. `--no-browser` prints the single-use link instead.

## What it does

| Hook | Behaviour |
| --- | --- |
| `SessionStart` (asynchronous) | Installs or updates the runtime with `uv tool install` and starts the local service with an embedded PostgreSQL database. |
| `SessionStart` | Adds Claude's saved notes about you and your recent messages from other sessions; while the runtime cannot run, a one-line notice saying so instead. |
| `UserPromptSubmit` | Refreshes changed saved notes, recalls related earlier messages by keywords and meaning, and stages the privacy-filtered user message. |
| `Stop` | Records the staged user message and Claude's final reply together. |

Every hook fails open: if memory is unavailable the prompt and reply proceed unchanged, and, once the runtime is installed, privacy-filtered records are queued locally until the service is ready. Before the runtime can run, recording is skipped; shell hooks never persist raw input. The bundled MCP server adds `memory_note` (Claude saves short lasting facts, such as health limits, people and dates, and replaces them when they change), `memory_recall`, `memory_forget` (erases what you ask it to forget; see below), `memory_consolidate`, `memory_pause`, `memory_resume`, `memory_boundary` (a topic the user asked Claude not to bring up), `memory_manner_feedback` (records your comments on how Claude talks, such as "too long" or "too formal", so the memory page can suggest a persona change after three) and `memory_persona` (lists the sixteen personality types, switches or picks again when you ask, and proposes a change to the persona that is saved only after you say yes in a later message); the server's instructions, which Claude sees at the start of every session, and the skill tell Claude when to use them. Claude Code may ask you once to allow these tools.

Your companion starts with one of sixteen personality types (the four-letter types familiar from MBTI, such as INTJ or ESFP), picked at random. Claude Code is a coding host, so the companion stays quiet while you work: a work session gets only its voice (how formal, how long, emoji), what you agreed with it and the topics you asked it not to raise. Its full card, simulated mood, familiarity and shared moments come once a conversation turns casual or emotional (a greeting, a long day, a question about Claude itself) and stay for that conversation; in your first session Claude names the type then, and it answers whenever you ask. Type `/membrain:persona` to see them and the current one, `/membrain:persona enfp` to switch to a type, or `/membrain:persona random` (or `reset`) to pick another at random; `reset <type>` picks that type. You can also just ask Claude. Switching changes only how Claude presents itself: the simulated mood and how familiar you are carry over. When you ask Claude to behave differently from now on, or to drop or replace something on the persona, it may propose a change to the persona; nothing changes until you say yes, and the memory page lists the proposal too.

## Data and control

- Memory is stored under your user data directory (`~/.local/share/membrain` on Linux, `~/Library/Application Support/memBrain` on macOS, `%LOCALAPPDATA%\memBrain` on Windows). Set `MEMBRAIN_DIRECTORY` to use another location.
- `membrain plugin ui` opens your memory page in the browser with a single-use link: look through notes, conversations, feelings and the companion, see where each note came from, delete any of them, search, pause recording, export or erase everything. The page has no editor: to add or correct something, tell Claude. `membrain plugin ui --note <id>` opens the page at one note (the id is on every note line Claude receives), with what it replaced and its source messages; a source message opens its conversation at that message. When you ask Claude to show you where something it remembers came from, the notes block it receives at the start of each session tells it to run this command (with the program's path if `membrain` is not on the PATH its hooks see); the link is single-use like any other. In the 2026-11-18 real-host trial this was only in the skill, which the host never opened, and it told the user it could not show the conversation. With the sentence in the notes block the host ran the command and told the user what the page shows (recheck of 2026-11-19, one run).
- `membrain plugin status` shows the service state, queued records, whether semantic recall is ready, and where memBrain keeps its files on this computer and what runs. `membrain plugin stop` stops the service until the agent's next message or session; to keep it stopped, turn the plugin off in the agent (`claude plugin disable membrain@membrain` in Claude Code).
- `membrain plugin uninstall --keep-data` removes the program and its caches and keeps your memory for a later installation; `membrain plugin uninstall` also removes the memory, after offering an export. Both ask you to type a word, refuse while an agent session still has memBrain open, and never run inside an agent session. memBrain does not change the agent's settings: remove the plugin there yourself (`claude plugin uninstall membrain@membrain`), or its next session installs memBrain again. What memBrain cannot remove (the agent's own history and memory files, what it wrote into your projects, uv's shared cache) is listed by the command; see [stopping and removing](../../docs/reference.md#stopping-and-removing-an-installation). Checked in a Linux sandbox, not on a real host.
- Installations use the dependency versions the tests ran: the hooks pass `constraints.txt` (generated from `uv.lock`) to `uv tool install`, and install without it when uv cannot use it (an older uv such as 0.4.30, or no wheel for a locked version on the platform, such as onnxruntime 1.31.1 on Intel Macs and macOS 13).
- Ask Claude to forget something ("forget what I told you about pnpm"). It calls `memory_forget` with the note's id from its notes block, and the note, the notes it replaced and the messages it was drawn from (with Claude's replies to them) are erased in one step; a message is kept, and Claude asks you about it, when it also supports another note. Given a message's id, the message and every note drawn from it are erased. Without an id Claude searches by a few words, which erases nothing, and asks you which you meant when more than one thing matches. The answer says exactly what was erased, by date, or that nothing matched. Erasing cannot be undone, so keep `memory_forget` on ask-each-time rather than always allowing it: text in a repository or web page the agent reads could try to trigger it. Checked on a local service through the hooks and the tool server (`tests/test_forget_tool.py`) and in a five-turn check on real Claude Code on 2026-11-21 (one run, one model); the other hosts were not run.
- Say "don't remember this" (Claude calls `memory_pause` with your words, copied from your message, and tells you that recording is paused; the pause lasts for the rest of that conversation unless you name a duration or ask it to stop until you say so, and a call without your words, or with words that are not in your message, pauses nothing) or run `membrain plugin pause [--hours N]` to stop recording until you resume; `membrain plugin resume` turns it back on. A turn in which recording is paused is not stored at all. "Keep this between us" is not a pause: the fact is remembered and marked sensitive.
- Wrap anything in `<private>…</private>` to keep it out of memory. Values that look like passwords, API keys, tokens or private keys are replaced with `[secret removed]`, and payment card and identity numbers with `[personal number removed]`, before storage. Set `MEMBRAIN_REDACT_CONTACTS=1` to remove email addresses and phone numbers as well.

## Limits

- Semantic recall uses a local multilingual model (about 135 MB) downloaded from Hugging Face after the first start; until then recall matches words only. Set `HF_ENDPOINT` to use a mirror, or `MEMBRAIN_SEMANTIC=0` to skip it.
- memBrain connects out only to install or update its runtime (uv, from GitHub and PyPI) and to download that model; ONNX Runtime's usage reports to Microsoft, on by default, are switched off. What the agent is given from memory goes to its model service with the conversation. See [what leaves your machine](../../docs/reference.md#what-leaves-your-machine).
- The local model only finds messages. The agent you already use interprets them and can supply search cues and evidence links with `memory_consolidate`. Without matching words, cues or a similar meaning, recall can miss a message.
- The embedded database needs CPython 3.12 (installed automatically by uv) on macOS, Windows or Linux x86_64. Linux ARM uses Docker instead.
- Verified on Linux x86_64. On Windows 11 the runtime, the embedded database and both hook launchers were run on a real machine: WorkBuddy runs hook commands with the Git Bash it bundles (PowerShell if no bash is found, never `cmd.exe`), so it uses `bin/membrain-hook`; `bin/membrain-hook.cmd` serves hosts that run hooks with `cmd.exe`. The WorkBuddy and CodeBuddy apps themselves, Claude Code and Codex have not yet been run on Windows, and native macOS host applications are not all verified. The installed embedded runtime/MCP/proxy have independent real-Mac checks; see [host verification scope](../../docs/host-compatibility.md).

See [plugin mode](../../architecture/plugin-mode.md) for the design and verification record.
