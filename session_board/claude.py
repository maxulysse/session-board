"""Claude Code: running sessions from <config>/sessions/*.json, transcripts and subagents from <config>/projects."""

import glob
import json
import os
from pathlib import Path

from .common import HOME, merge, pid_alive

_title_cache = {}


def config_dirs():
    """Claude Code config folders: ~/.claude*, and $CLAUDE_CONFIG_DIR if set."""
    dirs = set(HOME.glob(".claude*"))
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        dirs.add(Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser())
    return sorted(d for d in dirs if (d / "projects").is_dir())


def live(config_dirs):
    """Running sessions, from each config dir's sessions/*.json."""
    out = []
    for cfg in config_dirs:
        for f in glob.glob(str(cfg / "sessions/*.json")):
            try:
                d = json.loads(Path(f).read_text())
            except (OSError, ValueError):
                continue
            if not isinstance(d.get("pid"), int) or not pid_alive(d["pid"], b"claude", d.get("procStart")):
                continue
            changed = d.get("statusUpdatedAt") or d.get("updatedAt")
            out.append({
                "tool": "claude", "account": cfg.name.lstrip("."), "id": d.get("sessionId"),
                "name": d.get("name"), "cwd": d.get("cwd"),
                "state": "working" if d.get("status") in ("busy", "shell") else "waiting",
                "time": changed / 1000 if changed else None, "started": (d.get("startedAt") or 0) / 1000,
            })
    return out


def transcript_info(path):
    """Title and cwd of one transcript."""
    title = first_prompt = cwd = None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            # cheap substring test first: most lines are never parsed (~30 ms for a 60 MB transcript)
            if '"ai-title"' not in line and (first_prompt or '"user"' not in line):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") == "ai-title":
                title = d.get("aiTitle") or title
            elif d.get("type") == "user" and not d.get("isSidechain"):
                cwd = cwd or d.get("cwd")
                content = (d.get("message") or {}).get("content")
                # tool results and injected <command-...> blocks are not prompts
                if isinstance(content, str) and content.strip() and not content.startswith("<"):
                    first_prompt = content.strip().splitlines()[0][:100]
    return {"title": title or first_prompt, "cwd": cwd}


def recent(projects, since):
    """Top-level transcripts touched after `since` (subagent transcripts live in subfolders).

    Titles are cached by mtime and size; the cache holds only this scan's transcripts."""
    global _title_cache
    out = []
    cache = {}
    for d in projects:
        for f in glob.glob(str(d / "*/*.jsonl")):
            path = Path(f)
            try:
                st = path.stat()
                if st.st_mtime < since:
                    continue
                stamp = (st.st_mtime, st.st_size)
                hit = _title_cache.get(path)
                cache[path] = hit if hit and hit[0] == stamp else (stamp, transcript_info(path))
            except OSError:  # deleted by Claude Code's cleanup since the glob, or unreadable
                continue
            info = cache[path][1]
            out.append({"tool": "claude", "id": path.stem, "name": info["title"], "cwd": info["cwd"],
                        "state": "recent", "time": st.st_mtime})
    _title_cache = cache
    return out


def subagents(projects, since, live):
    """Parent session id -> its subagents, from <project>/<session>/subagents/*.meta.json.

    "finished" appears only once an agent ends, and a session that died mid-agent never writes it:
    an agent runs if it has no "finished", its session is in `live` (id -> process start), and it wrote since
    that start: a resumed session keeps the id of its dead run's agents."""
    out = {}
    for d in projects:
        for f in glob.glob(str(d / "*/*/subagents/agent-*.meta.json")):
            path = Path(f)
            try:
                mtime = path.with_name(path.name.replace(".meta.json", ".jsonl")).stat().st_mtime
                if mtime < since:
                    continue
                meta = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            parent = path.parent.parent.name
            out.setdefault(parent, []).append({
                "type": meta.get("agentType"), "description": meta.get("description"),
                "running": parent in live and mtime >= live[parent] and not meta.get("finished")})
    return out


def sessions(config_dirs, since):
    """Running sessions, then the other recent ones, with transcript titles and subagents."""
    # ~/.claude-pro/projects may be a symlink to ~/.claude/projects: scan each folder once
    projects = list(dict.fromkeys((cfg / "projects").resolve() for cfg in config_dirs))
    running = live(config_dirs)
    agents = subagents(projects, since, {s["id"]: s.pop("started") for s in running})
    out = merge(running, recent(projects, since))
    for s in out:
        s["agents"] = agents.get(s["id"], [])
    return out
