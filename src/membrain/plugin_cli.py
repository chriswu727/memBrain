from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HOOK_EVENTS = ("session-start", "user-prompt", "stop")
HOOK_HOSTS = ("claude-code", "codex", "openclaw", "workbuddy")
# The producer each host records under: an exchange is identified by its owner, producer and turn.
OUTCOME_HOSTS = {"claude-code": "membrain-plugin", "codex": "membrain-codex", "openclaw": "membrain-openclaw",
                 "workbuddy": "membrain-workbuddy", "hermes": "membrain-hermes", "proxy": "membrain-proxy",
                 "astrbot": "membrain-astrbot", "chatbot": "membrain-chatbot"}


def add_commands(commands):
    plugin = commands.add_parser("plugin", help="Zero-configuration entry points for agent host plugins")
    actions = plugin.add_subparsers(dest="plugin_command", required=True)
    hook = actions.add_parser("hook", help="Handle one host lifecycle hook from JSON on stdin; never fails")
    hook.add_argument("event", choices=HOOK_EVENTS)
    hook.add_argument("--host", choices=HOOK_HOSTS, default="claude-code", help="Host whose hook format is read")
    tool = actions.add_parser("tool", help="Run one memory tool with JSON arguments on stdin (for hosts without MCP)")
    tool.add_argument("name", choices=("note", "search", "pause", "resume", "boundary", "consolidate",
                                       "manner_feedback", "persona"))  # plugin.TOOLS
    imports = actions.add_parser("import", help="Import the memory files hosts keep (Claude Code, Hermes, OpenClaw, "
                                                "Codex) as notes; safe to repeat")
    imports.add_argument("--from", dest="hosts", action="append", choices=("claude-code", "hermes", "openclaw", "codex"),
                         help="Only this host (repeatable); default all")
    imports.add_argument("--all", action="store_true",
                         help="Also import project and environment memory, not only memory about the person")
    imports.add_argument("--dry-run", action="store_true", help="Report what would be imported without saving")
    actions.add_parser("start", help="Create the local installation if needed and start the service")
    setup = actions.add_parser("setup", help="Start memory and open a guided connection check; no model API key needed")
    setup.add_argument("--no-browser", action="store_true", help="Print the guided memory page link without opening it")
    actions.add_parser("mcp", help="Run the MCP stdio bridge, creating and starting the installation if needed")
    actions.add_parser("status", help="Show installation, service and pending-record state, and where memBrain "
                                      "keeps its files on this computer")
    actions.add_parser("stop", help="Stop the local service for now; your agent's next message or session starts it "
                                    "again")
    uninstall = actions.add_parser("uninstall", help="Stop memBrain and remove it, with your memory unless "
                                                     "--keep-data; asks first. Not from an agent session")
    uninstall.add_argument("--keep-data", action="store_true",
                           help="Remove the program and caches, keep your memory for a later installation")
    uninstall.add_argument("--export", type=Path, metavar="FILE", help="Save an export of your memory here first")
    uninstall.add_argument("--yes", action="store_true", help="Do not ask for confirmation")
    fetch = actions.add_parser("fetch-model", help="Download a local model (multilingual semantic recall by default)")
    model = fetch.add_mutually_exclusive_group()
    model.add_argument("--purpose", action="store_true",
                       help="Install the optional activity classifier (4 GB download, several GB of RAM on first use)")
    model.add_argument("--disable-purpose", action="store_true",
                       help="Return to ordinary E5 comparisons on restart, keeping the optional model files")
    pause = actions.add_parser("pause", help="Stop recording messages (recall keeps working) until resumed")
    pause.add_argument("--hours", type=float, default=None, help="Resume automatically after this many hours")
    actions.add_parser("resume", help="Resume recording messages")
    for name, text in (("forget-user", "Erase everything one person's memory holds (for bot operators); cannot be undone"),
                       ("export-user", "Export one person's memory as an archive document (for bot operators)")):
        person = actions.add_parser(name, help=text)
        person.add_argument("--platform", help="Platform as the bot reports it (for example aiocqhttp, telegram, or a "
                                               "proxy namespace/platform such as qq/api)")
        person.add_argument("--user", help="The person's id on that platform")
        person.add_argument("--group", help="The group, for memory kept from a group chat")
        person.add_argument("--user-id", help="A memBrain user id exactly as stored, instead of the three above")
        person.add_argument("--yes", action="store_true", help="Do not ask for confirmation (forget-user)")
        person.add_argument("--out", type=Path, help="Write the export here instead of standard output (export-user)")
    outcome = actions.add_parser("outcome", help="Show whether host exchanges reached memory: the retained recording "
                                                 "outcome of one exchange, or the most recent ones. Reads local "
                                                 "receipts only; nothing is stored, replayed or sent")
    outcome.add_argument("--exchange", help="An exchange handle (from a listing or the proxy's X-Membrain-Exchange)")
    outcome.add_argument("--session", help="The host's session or conversation id; alone, lists that session")
    outcome.add_argument("--turn", help="The host's turn id (Claude Code prompt_id, Codex turn_id), with --session")
    outcome.add_argument("--host", choices=tuple(OUTCOME_HOSTS), help="Host that reported the exchange (default "
                                                                      "claude-code for --turn; any host in a listing)")
    outcome.add_argument("--producer", help="A producer name exactly as stored, instead of --host")
    outcome.add_argument("--platform", help="A bot user's platform, with --user (and --group)")
    outcome.add_argument("--user", help="The person's id on that platform")
    outcome.add_argument("--group", help="The group, for exchanges kept from a group chat")
    outcome.add_argument("--user-id", help="A memBrain user id exactly as stored, instead of the three above")
    outcome.add_argument("--roleplay", help="The role-play character whose separate memory the exchange used")
    outcome.add_argument("--limit", type=int, default=10, help="Exchanges in a listing (1 to 50)")
    ui = actions.add_parser("ui", help="Open the memory page in a browser (starts the service if needed)")
    ui.add_argument("--no-browser", action="store_true", help="Only print the single-use link")
    ui.add_argument("--note", metavar="ID", help="Open the page at this note (the id on a note line), with its "
                                                 "sources and what it replaced")
    for parser in actions.choices.values():
        parser.add_argument("--directory", type=Path, default=None)


def _person(args, directory: Path) -> int:
    """Erase or export one bot user's memory; returns the exit status."""
    from . import host
    from .adapters.chatbot import ChatMemory, Speaker

    if args.user_id:
        user = args.user_id
    elif args.platform and args.user:
        user = ChatMemory(directory, group_memory="separate").user_id(Speaker(args.platform, args.user, args.group))
    else:
        print("Give --platform and --user (and --group for a group chat), or --user-id.", file=sys.stderr)
        return 2
    try:
        if args.plugin_command == "export-user":
            document = json.dumps(host.export_user(directory, user), ensure_ascii=False, indent=2)
            if args.out:
                write_private(args.out, document)
                print(f"Exported {user} to {args.out}. The file holds their original messages; store it securely.",
                      file=sys.stderr)
            else:
                print(document)
            return 0
        if not args.yes:
            answer = input(f"Erase everything memBrain holds for {user}? This cannot be undone. Type ERASE: ")
            if answer.strip() != "ERASE":
                print("Nothing was erased.", file=sys.stderr)
                return 1
        print(json.dumps({"user_id": user, **host.erase_user(directory, user)}, indent=2))
        return 0
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1


def write_private(path: Path, text: str) -> None:
    """Write ``text`` as a new owner-only file that replaces ``path``, so an existing readable file never gets it."""
    from .local_profile import _open_private

    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = _open_private(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(text)
    os.replace(temporary, path)


def _outcome(args, directory: Path) -> int:
    """Print one exchange's retained recording outcome, or a listing; returns the exit status."""
    from . import host_outcomes

    user = args.user_id
    if user is None and (args.platform or args.user or args.group):
        if not (args.platform and args.user):
            print("Give --platform and --user (and --group for a group chat), or --user-id.", file=sys.stderr)
            return 2
        from .adapters.chatbot import Speaker, speaker_user_id

        user = speaker_user_id(Speaker(args.platform, args.user, args.group))  # A lookup creates nothing.
    producer = args.producer or OUTCOME_HOSTS.get(args.host)
    try:
        if args.exchange or args.turn:
            result = host_outcomes.lookup(directory, exchange=args.exchange, session=args.session, turn_id=args.turn,
                                          producer=producer, user_id=user, roleplay=args.roleplay)
        else:
            result = host_outcomes.recent(directory, session=args.session, producer=producer, user_id=user,
                                          roleplay=args.roleplay, limit=args.limit)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    # A listing succeeds even when empty; a single lookup that found nothing readable exits 1 for scripts.
    return 1 if result.get("status") in ("not_found", "unavailable") else 0


def _start_for_tools(directory: Path) -> None:
    """How a tool server starts the service, in its background thread (``desktop_connection.PendingService``).

    A tool server running from uv's cache starts it through the installed tool, so the service outlives cache
    cleanups, and only once the installed tool is its own: while an update is still being installed it waits
    (``Updating``). With no installed tool at all, or as the installed tool, it starts the service itself.
    """
    from . import plugin
    from .desktop_connection import Updating
    from .host import installed_tool_matches, installed_tool_python, running_from_uv_cache

    durable = installed_tool_python() if running_from_uv_cache() else None
    if durable is None:
        plugin.start(directory)
        return
    if not installed_tool_matches(durable):
        raise Updating()
    import subprocess

    subprocess.run([str(durable), "-m", "membrain.cli", "plugin", "start", "--directory", str(directory)],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=900,
                   check=False)


def dispatch(args) -> None:
    from . import plugin

    directory = plugin.profile_directory(args.directory)
    if args.plugin_command == "hook":
        raise SystemExit(plugin.run_hook(args.event, directory, host_name=args.host))
    if args.plugin_command == "outcome":
        raise SystemExit(_outcome(args, directory))
    if args.plugin_command in ("forget-user", "export-user"):
        raise SystemExit(_person(args, directory))
    if args.plugin_command in ("stop", "uninstall"):
        from . import lifecycle

        if args.plugin_command == "stop":
            status, lines = lifecycle.stop_lines(directory)
            print("\n".join(lines), file=sys.stdout if status == 0 else sys.stderr)
            raise SystemExit(status)
        raise SystemExit(lifecycle.uninstall(directory, keep_data=args.keep_data, export=args.export,
                                             yes=args.yes))
    if args.plugin_command == "import":
        from . import host, imports

        sources = imports.discover(tuple(args.hosts or imports.HOSTS), include_general=args.all)
        plugin.start(directory)
        with host.ready_client(directory) as client:
            result = imports.import_notes(client, sources, dry_run=args.dry_run)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if args.plugin_command == "tool":
        raise SystemExit(plugin.run_tool(args.name, directory))
    if args.plugin_command == "mcp":
        from .desktop_connection import serve_pending
        from .host import installed_tool_matches, installed_tool_python, running_from_uv_cache

        durable = installed_tool_python() if running_from_uv_cache() else None
        if durable is not None and installed_tool_matches(durable):
            # Serve MCP from the installed tool so the service it starts outlives uv cache cleanups.
            import subprocess

            raise SystemExit(subprocess.call([str(durable), "-m", "membrain.cli", "plugin", "mcp",
                                              "--directory", str(directory)]))
        # Otherwise serve from here at once: the installed tool is missing or being updated, or this is it.
        serve_pending(directory, _start_for_tools)
        return
    from .desktop import DesktopError

    try:
        if args.plugin_command == "start":
            result = plugin.start(directory)
        elif args.plugin_command == "fetch-model":
            if args.purpose or args.disable_purpose:
                from . import purpose_assets

                try:
                    if args.disable_purpose:
                        purpose_assets.disable(directory)
                    else:
                        purpose_assets.download(directory)
                except purpose_assets.PurposeAssetError as error:
                    print(str(error), file=sys.stderr)
                    raise SystemExit(1) from None
                result = {"purpose_model": "disabled" if args.disable_purpose else "verified", "service_restarted": False,
                          "activation": "Requires the local recall model and a service restart."}
            else:
                result = plugin.fetch_model(directory)
        elif args.plugin_command in ("setup", "ui"):
            from . import host
            from .local_profile import load_profile

            note = getattr(args, "note", None)
            if note is not None and not 1 <= len(note) <= 256:
                print("--note takes a note id, as shown on a note line.", file=sys.stderr)
                raise SystemExit(2)
            result = plugin.start(directory)
            url = f"{load_profile(directory).base_url}/memory?code={host.issue_ui_code(directory)}"
            if note is not None:
                from urllib.parse import quote

                # The fragment names the item and never reaches the server; the code stays the only credential.
                url += f"#note={quote(note, safe='')}"
            if args.plugin_command == "setup":
                print("Local memory is running. No extra model API key is needed.")
                print(f"Recall: {result['semantic_recall']}. Recording: {result['recording']}.")
                print("Use the page below to check that your agent records messages, then try a new session.")
            if not args.no_browser:
                import webbrowser

                webbrowser.open(url)
            print(f"Memory page (single-use link, valid for {host.UI_CODE_SECONDS // 60} minutes):\n{url}")
            return
        elif args.plugin_command in ("pause", "resume"):
            from . import host_recording

            result = host_recording.pause(directory, args.hours) if args.plugin_command == "pause" else host_recording.resume(directory)
        else:
            from . import host, lifecycle

            result = host.installation_status(directory)
            result["on_this_computer"] = lifecycle.footprint(directory)
            if sys.stdout.isatty():  # A person reads it: plain lines; a program gets the JSON below.
                print("\n".join(lifecycle.status_lines(result)))
                return
    except DesktopError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        raise SystemExit(1) from None
    except Exception as error:
        from .deletion_registry import RegistryError  # Imported only here: hooks must stay light.

        if not isinstance(error, RegistryError):
            raise
        # The installation was retired by activating a restored backup, or its recovery record is unreadable.
        print(f"{error.code}: {error} If you restored a backup into another directory, set MEMBRAIN_DIRECTORY "
              "to that directory; run membrain desktop recovery-status for details.", file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(result, indent=2, ensure_ascii=False))
