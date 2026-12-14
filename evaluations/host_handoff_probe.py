"""Reproduce the scripted handoff probe with an installed [embedded] wheel, no agent or model calls.

Run this same file with each isolated environment's Python. Both arms have identical quotes, task cues,
link requests, message order and budgets. A cue is deliberately shared even on near-miss controls.
Only the agent's link differs on those controls. This measures transport and evidence, not model judgment.
"""

import asyncio
import json
import os
import socket
import tempfile
import time
from pathlib import Path

from membrain import desktop, host, local_profile, plugin
from membrain.mcp_server import create_server

# Two user messages, their quoted purposes and values, a shared category, a future query, and the host judgment.
CASES = [
    [
        "I use Figma to sketch app screens.",
        "我改用墨刀画应用界面。",
        "sketch app screens",
        "Figma",
        "画应用界面",
        "墨刀",
        "手机原型设计",
        "做原型用啥",
        True,
    ],
    [
        "I use Audacity to remove podcast noise.",
        "我改用 Adobe Audition 消除播客底噪。",
        "remove podcast noise",
        "Audacity",
        "消除播客底噪",
        "Adobe Audition",
        "音频降噪",
        "之前怎么降噪的",
        True,
    ],
    [
        "I use Excel to track household spending.",
        "我改用随手记记录家庭开销。",
        "track household spending",
        "Excel",
        "记录家庭开销",
        "随手记",
        "日常记账",
        "现在拿什么记账",
        True,
    ],
    [
        "I use Anki to memorize French words.",
        "我改用 Quizlet 背法语单词。",
        "memorize French words",
        "Anki",
        "背法语单词",
        "Quizlet",
        "词汇记忆",
        "复习词汇用哪个",
        True,
    ],
    [
        "I use Lightroom to adjust portrait colors.",
        "我改用 Photoshop 修人像皮肤。",
        "adjust portrait colors",
        "Lightroom",
        "修人像皮肤",
        "Photoshop",
        "照片磨皮",
        "磨皮用的啥",
        False,
    ],
    [
        "I use Strava to log cycling routes.",
        "我改用高德地图规划骑行路线。",
        "log cycling routes",
        "Strava",
        "规划骑行路线",
        "高德地图",
        "单车选路",
        "出发前怎么选路",
        False,
    ],
]


def run(directory):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, database = a.getsockname()[1], b.getsockname()[1]
    local_profile.ensure_profile(
        directory, api_port=api, database_port=database, database_engine="embedded"
    )
    host.start(directory)
    with host.ready_client(directory) as client:
        server = create_server(client, directory=directory)

        def call(name, **kwargs):
            return asyncio.run(server.call_tool(name, kwargs))[1]

        for n, case in enumerate(CASES):
            for part, text in enumerate(case[:2]):
                session = f"pair-{n}-{part}"
                host.prompt_context(directory, session, text, turn_id="turn", include_source=True)
                host.finish_turn(directory, session, "OK.", turn_id="turn")
        messages = call("memory_consolidate")["messages"]
        assert [m["text"] for m in messages] == [text for row in CASES for text in row[:2]]
        entries = []
        for n, (_, _, old_task, old, new_task, new, cue, _, linked) in enumerate(CASES):
            left, right = (m["id"] for m in messages[n * 2 : n * 2 + 2])
            use = dict(purpose=old_task, value=old, action="use", mode="use")
            change = dict(purpose=new_task, value=new, action="改用", mode="switch")
            if linked:
                change["same_purpose_as"] = left
            entries.extend(
                [
                    dict(id=left, cues=[cue], experience=use),
                    dict(id=right, cues=[cue], experience=change),
                ]
            )
        saved = call("memory_consolidate", cues=entries)
        deadline = time.monotonic() + 90
        while True:
            status = client.dashboard()["status"]
            if not status["pending_jobs"] and not status.get("index_lag"):
                break
            assert time.monotonic() < deadline
            time.sleep(0.2)
        opening = plugin.session_start({"session_id": "new"}, directory)
        print(
            json.dumps(
                {
                    "indexed": saved["indexed"],
                    "reviewed": saved["experiences_indexed"],
                    "handoff_switches": opening.count("suggest a switch"),
                }
            )
        )
        for i, (first, second, *_, query, linked) in enumerate(CASES):
            context = host.recall_context(client, query, current_conversation="later") or ""
            print(
                json.dumps(
                    {
                        "case": i + 1,
                        "link": linked,
                        "originals": [t in context for t in (first, second)],
                        "switch": "a switch" in context and "Current choice unconfirmed" in context,
                        "other_originals": sum(
                            t in context for j, case in enumerate(CASES) if i != j for t in case[:2]
                        ),
                    }
                )
            )


if __name__ == "__main__":
    os.environ.update(
        MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1"
    )
    with tempfile.TemporaryDirectory(prefix="mb-host-handoff-") as temporary:
        directory = Path(temporary) / "brain"
        try:
            run(directory)
        finally:
            desktop.stop(directory)
