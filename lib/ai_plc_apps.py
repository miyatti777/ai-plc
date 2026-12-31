"""Apps (viewers and tools under experimental/) that the installers add by default.

Both planners (ai_plc_multi_env and the Codex-only one in ai_plc_safe_fs) call select(). Each app is its own
manifest component, so one app that cannot be installed is left out without stopping the rest of the update.
Installing only places files: nothing is started, built, scheduled, or sent anywhere.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import ai_plc_safe_fs as safe


PREFIX = "app_"  # manifest component names: app_backlog_live, ...
KNOWN_RELEASES = "experimental/APPS_KNOWN_RELEASES.sha256"
ALL = frozenset({"cc", "cursor", "codex"})
CLAUDE = frozenset({"cc", "codex"})  # Codex uses the .claude/ runtime
# component suffix, source folder, target folder, environments
PLACES = (
    ("backlog_live", "backlog-live", "tools/BacklogLive", ALL),
    ("yaml_viewer", "yaml-viewer", "tools/YamlViewer", ALL),
    ("registry_viewer", "registry-viewer", ".claude/db/registry_viewer", CLAUDE),
    ("registry_viewer_cursor", "registry-viewer", ".cursor/db/registry_viewer", frozenset({"cursor"})),
    ("decision_inbox", "decision-inbox", ".claude/db/decision_inbox", frozenset({"cc"})),  # answers Claude Code questions
    ("flow_viewer", "flow-viewer", "tools/FlowViewer", ALL),
    ("plc_flow", "plc-flow", "tools/plc-flow", ALL),
    ("ppm_bar", "ppm-bar", "tools/PPMBar", ALL),
    ("x_ingest", "x-ingest", "tools/XIngest", ALL),
)
# Runtime files only (no tests, no .gitignore). A test compares this list with the repository.
FILES = {
    "backlog-live": (
        "README.md", "VERSION", "server.py", "static/app.js", "static/index.html", "static/style.css",
    ),
    "yaml-viewer": (
        "README.md", "VERSION", "server.py", "static/app.js", "static/index.html", "static/style.css",
    ),
    "registry-viewer": (
        "README.md", "VERSION", "classification_vocab.example.yaml", "classify.py", "macapp/RegistryViewer.swift",
        "macapp/build.sh", "project_activity.py", "server.py", "static/index.html",
    ),
    "decision-inbox": (
        "README.md", "VERSION", "cases.py", "inbox.py", "server.py", "setup.py", "web/app.css", "web/app.js",
        "web/index.html",
    ),
    "flow-viewer": (
        "README.md", "VERSION", "server.py", "static/app.js", "static/index.html", "static/style.css",
    ),
    "plc-flow": (
        "README.md", "VERSION", "flows/local-sample.flow.yaml", "flows/sample-echo.flow.yaml",
        "flows/sample-summary.flow.yaml", "flows/task-complete.flow.yaml", "local_llm.py", "runner.py",
        "sandbox/no_outbound.sb", "sandbox/no_outbound_client.sb", "scripts/complete_task.py",
    ),
    "ppm-bar": (
        "App.swift", "Core.swift", "Panel.swift", "README.md", "VERSION", "build.py",
    ),
    "x-ingest": (
        "README.md", "VERSION", "apply_inbox.py", "ingest.py",
    ),
}


def is_app(component: str | None) -> bool:
    return bool(component) and component.startswith(PREFIX)


def known_releases(source: safe.SafeRoot) -> dict[str, set[str]]:
    known: dict[str, set[str]] = {}
    for line in source.read_bytes(KNOWN_RELEASES).decode().splitlines():
        if line.strip() and not line.startswith("#"):
            digest, path = line.split(None, 1)
            known.setdefault(path.strip(), set()).add(digest)
    return known


def inspect(root: safe.SafeRoot, targets: dict[str, set[str]]) -> tuple[str | None, set[str], list[str]]:
    """What is already there, for every file of one app: (a path that cannot be written, paths of a released
    copy that may be replaced, paths that differ from every release)."""
    unwritable, adopted, edited = None, set(), []
    for path, accepted in targets.items():
        try:
            if not root.exists(path):
                continue
            digest = safe.sha256(root.read_bytes(path))
        except (OSError, safe.InstallError):  # a symlink, a folder, or a file where a folder is needed
            unwritable = unwritable or path
            continue
        if digest in accepted:
            adopted.add(path)
        else:
            edited.append(path)
    return unwritable, adopted, edited


def select(distribution: Path, root: safe.SafeRoot, manifest: dict[str, Any] | None, environments: set[str],
           without: bool = False, backup_modified: bool = False) -> dict[str, Any]:
    """What to install. `removing` lists app components to take out (--without-apps on an installed target)."""
    installed = {name for name in (manifest or {}).get("components", {}) if is_app(name)}
    result: dict[str, Any] = {"entries": {}, "payloads": {}, "adopted": set(), "notes": [],
                              "removing": installed if without else set()}
    if without:
        return result
    with safe.SafeRoot(distribution) as source:
        known = known_releases(source)
        for suffix, folder, target, supported in PLACES:
            owners = environments & supported
            if not owners:
                continue
            component = PREFIX + suffix
            payloads = {f"{target}/{name}": source.read_bytes(f"experimental/{folder}/{name}") for name in FILES[folder]}
            if component not in installed:
                accepted = {f"{target}/{name}": known.get(f"experimental/{folder}/{name}", set())
                            | {safe.sha256(payloads[f"{target}/{name}"])} for name in FILES[folder]}
                unwritable, adopted, edited = inspect(root, accepted)
                reason = None
                if unwritable:
                    reason = f"リンクなど、インストーラーが書けない形で置かれています（{unwritable}）"
                elif edited and not backup_modified:
                    reason = f"配布版と違うファイルがあります（{edited[0]}）"
                if reason:
                    result["notes"].append(f"{target}: {reason}。このアプリは入れず、今あるものを残します")
                    continue
                result["adopted"] |= adopted
            result["payloads"].update(payloads)
            for path, data in payloads.items():
                result["entries"][path] = {"component": component, "source_sha256": safe.sha256(data),
                                           "owners": sorted(owners), "protection": None}
    return result


def print_notes(notes: list[str], stream: Any) -> None:
    for note in notes:
        print(f"[NOTE] {note}", file=stream)
    if any("配布版" in note for note in notes):
        print("[NOTE] 置き換えるときは、そのフォルダの名前を変えてから、もう一度実行してください", file=stream)
