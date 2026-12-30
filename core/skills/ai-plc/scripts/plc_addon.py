"""Bounded, read-only addon consultation. Caller verifies current human authority.

Selection arguments are caller attestations, not authentication or permission grants.
No dispatch, journal, cache, network or persistent status operations are performed.
Explicit trials are held: A3 is not implemented by this module.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import stat

import yaml


MAX_INPUT_BYTES = 262144
MAX_RESOURCE_BYTES = 65536
MAX_BINDINGS = 16
MAX_TOOLS = 16            # contract v0.8 AddonToolRef
MAX_TOOL_BYTES = 1048576
BINDING_SCHEMAS = ("0.1", "0.2")   # 0.2 = 0.1 plus the optional field tools
CONTRACT = Path(__file__).resolve().parents[1] / "references/addon-seam-contract_v0.1.yaml"  # .claude/skills/ai-plc/scripts -> ../references
TASK_CONTRACT = CONTRACT.with_name("addon-seam-contract_v0.2.yaml")


class Held(ValueError):
    pass


class UniqueLoader(yaml.SafeLoader):
    pass


def _mapping(loader, node, deep=False):
    result = {}
    for k, v in node.value:
        key = loader.construct_object(k, deep=deep)
        if not isinstance(key, str) or key in result:
            raise Held("non-string or duplicate YAML key")
        result[key] = loader.construct_object(v, deep=deep)
    return result


UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def _yaml(raw):
    text = raw.decode("utf-8")
    if any(isinstance(t, (yaml.tokens.AnchorToken, yaml.tokens.AliasToken)) for t in yaml.scan(text)):
        raise Held("YAML anchors/aliases are unsupported")
    value = yaml.load(text, Loader=UniqueLoader)
    if not isinstance(value, dict):
        raise Held("YAML root must be a mapping")
    return value


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise Held(name + " must be a nonempty string")
    return value


def _positive(value, name, maximum):
    if type(value) is not int or not 0 < value <= maximum:
        raise Held(name + " requires a positive finite supported limit")
    return value


def _bytes(path, roots, limit):
    """Read with no symlink traversal beneath an explicitly allowed physical root."""
    path = Path(path)
    options = [r for r in roots if path.is_relative_to(r)]
    if not options:
        raise Held("read outside explicit permitted roots")
    root = max(options, key=lambda r: len(r.parts))
    parts = path.relative_to(root).parts
    if not parts or any(x in ("", ".", "..") for x in parts):
        raise Held("invalid file reference")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            info = os.fstat(file_fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                raise Held("nonregular or oversized input")
            chunks, total = [], 0
            while total <= limit:
                chunk = os.read(file_fd, min(65536, limit + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            if total > limit:
                raise Held("input grew past finite limit")
            return b"".join(chunks)
        finally:
            os.close(file_fd)
    finally:
        os.close(fd)


def _reference(ref):
    if not isinstance(ref, dict):
        raise Held("resource reference must be a mapping")
    for key in ("kind", "scope", "version", "sha256"):
        _text(ref.get(key), key)
    if ref["scope"] not in ("common", "case"):
        raise Held("unknown reference scope")
    if len(ref["sha256"]) != 64 or any(c not in "0123456789abcdef" for c in ref["sha256"]):
        raise Held("invalid pinned hash")
    if ref["kind"] == "page":
        _text(ref.get("resource_ref"), "resource_ref")
        return
    if ref["kind"] != "file":
        raise Held("unknown reference kind")
    name = _text(ref.get("relative_name"), "relative_name")
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts or "\\" in name:
        raise Held("absolute, parent or ambiguous path reference")


def _binding(binding, types):
    if not isinstance(binding, dict):
        raise Held("addon binding must be a mapping")
    fields = types["AddonBinding"]["field_contracts"]
    schema = binding.get("schema_version", "0.1")
    if schema not in BINDING_SCHEMAS:
        raise Held("unknown binding schema version")
    # contract v0.8: tools belongs to binding schema 0.2 only, whichever older contract file the calling stage reads
    extra = {"schema_version", "tools"} if schema == "0.2" else {"schema_version"}
    if any(k not in fields and k not in extra for k in binding) or ("tools" in binding and schema != "0.2"):
        raise Held("unknown addon binding field")
    for key, field in fields.items():
        if field["required"] and key not in binding:
            raise Held("missing addon field: " + key)
    for name in ("addon_id", "addon_version", "selection_ref"):
        _text(binding[name], name)
    for name in ("guide_ref", "common_contract_ref"):
        _reference(binding[name])
    forms = binding["forms"]
    if not isinstance(forms, list) or len(forms) > 128:
        raise Held("invalid bounded forms list")
    ids = []
    for form in forms:
        if not isinstance(form, dict) or set(form) != {"form_id", "form_ref"}:
            raise Held("invalid form declaration")
        ids.append(_text(form["form_id"], "form_id"))
        _reference(form["form_ref"])
    if len(ids) != len(set(ids)):
        raise Held("duplicate form_id")
    if "tools" in binding:
        tools = binding["tools"]
        if not isinstance(tools, list) or not 0 < len(tools) <= MAX_TOOLS:
            raise Held("invalid bounded tools list")
        tool_ids = []
        for tool in tools:
            if not isinstance(tool, dict) or set(tool) != {"tool_id", "tool_ref"}:
                raise Held("invalid tool declaration")
            tool_ids.append(_text(tool["tool_id"], "tool_id"))
            _reference(tool["tool_ref"])
            if tool["tool_ref"]["kind"] != "file" or tool["tool_ref"]["scope"] != binding["guide_ref"]["scope"]:
                raise Held("tool reference must be a file in the same place as the addon")
        if len(tool_ids) != len(set(tool_ids)):
            raise Held("duplicate tool_id")
    limits = binding["read_limits"]
    if not isinstance(limits, dict):
        raise Held("read_limits must be a mapping")
    _positive(limits.get("max_guide_items"), "max_guide_items", MAX_BINDINGS)
    _positive(limits.get("max_form_items"), "max_form_items", 128)


def _held(reason, coverage):
    coverage["coverage_state"] = "partial" if coverage["retrieved_count"] else "unknown"
    coverage["unknown_items"].append(reason)
    return {"route": "held", "reason": reason, "next_actions": [], "read_coverage": coverage,
            "execution_note": "実施：案内保留（Task未実行・試行未実施）", "source_refs": []}


def _execution_gate():
    """plc_execution.py holds the only work_budget_v1 judgement. It lives in the plc-auto skill
    (.claude/skills/plc-auto/scripts); a copy next to this file is used first when present."""
    import importlib
    import sys
    try:
        if __package__:
            try:
                return importlib.import_module(__package__ + ".plc_execution")
            except ImportError:
                pass
        here = Path(__file__).resolve().parent
        for folder in (here, here.parents[1] / "plc-auto" / "scripts"):   # .claude/skills/ai-plc/scripts, .claude/skills/plc-auto/scripts
            if (folder / "plc_execution.py").is_file():
                if str(folder) not in sys.path:
                    sys.path.insert(0, str(folder))
                break
        return importlib.import_module("plc_execution")
    except ImportError as exc:
        raise Held("execution gate unavailable: " + type(exc).__name__ + ": " + str(exc))


def _work_budget_verdict(budget, now):
    """None when a work_budget_v1 budget permits work now, else (decision, reason). Bad records hold."""
    gate = _execution_gate()
    try:
        return gate.work_budget_verdict(budget, now)
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        return ("hold", "work budget accounting invalid: " + type(exc).__name__ + ": " + str(exc))


def _next(layer, backlog, approved_ids, now, roots, executor="codex"):
    """Only currently caller-authorized, pending, unblocked tasks may be offered."""
    tasks = backlog.get("tasks", [])
    if not isinstance(tasks, list) or any(not isinstance(t, dict) for t in tasks):
        raise Held("invalid tasks")
    ids = [t.get("id") for t in tasks]
    if any(not isinstance(x, str) for x in ids) or len(ids) != len(set(ids)):
        raise Held("unknown/duplicate task identities")
    contract = backlog.get("execution_contract") or {}
    budget = backlog.get("execution_budget") or {}
    actions = []
    usable = False
    if (contract.get("status") == "running" and contract.get("authorization_scope") == "end_to_end"
            and budget.get("status") == "running" and not contract.get("runner")):
        if "time_policy" in budget:
            # work_budget_v1 uses plc_execution's judgement; unknown policies are unusable.
            usable = (budget.get("time_policy") == "work_budget_v1"
                      and contract.get("budget_id") == budget.get("budget_id")
                      and _work_budget_verdict(budget, now) is None)
        else:
            try:
                deadline = dt.datetime.fromisoformat(budget["deadline"].replace("Z", "+00:00"))
                started = dt.datetime.fromisoformat(budget["started_at"].replace("Z", "+00:00"))
                usable = (deadline.tzinfo is not None and started.tzinfo is not None
                          and started <= now < deadline and contract.get("budget_id") == budget.get("budget_id"))
                reserve = budget.get("recording_reserved_from")
                if reserve and now >= dt.datetime.fromisoformat(reserve.replace("Z", "+00:00")):
                    usable = False
            except (KeyError, ValueError, TypeError):
                usable = False
    states = {t["id"]: t.get("status") for t in tasks}
    for task in tasks:
        if (not usable or task["id"] not in approved_ids or task.get("status") != "pending"
                or task["id"] not in contract.get("scope_tasks", [])
                or not task.get("task_version")
                or task.get("task_version") != (contract.get("task_versions") or {}).get(task["id"])):
            continue
        deps = task.get("dependencies", [])
        if not isinstance(deps, list) or any(states.get(dep) != "completed" for dep in deps):
            continue
        required = (backlog.get("construction") or {}).get("tasks", [])
        needs_agent = task["id"] in required
        agent = task.get("command_template_ref")
        if needs_agent and isinstance(agent, str) and agent:
            relative = Path(agent)
            if relative.is_absolute() or ".." in relative.parts:
                raise Held("agent reference outside Layer")
            try:
                _bytes(layer / relative, roots, MAX_INPUT_BYTES)
                needs_agent = False
            except OSError:
                pass
        prefix = "$" if executor == "codex" else "/"
        entry = prefix + ("03-construction" if needs_agent else "04-operation")
        actions.append({"entry": entry, "layer": str(layer), "task_id": task["id"],
                        "outcome": "必要担当指示を作る" if needs_agent else task.get("name", task["id"]),
                        "authority": "caller current approval plus canonical version/budget/dependencies; suggestion only"})
    if not actions:
        actions = [{"entry": ("$" if executor == "codex" else "/") + "plc-brief", "layer": str(layer), "task_id": None,
                    "outcome": "現在の成立済み成果・保留理由・必要判断を確認する"}]
    return actions[:3]


def _case_bindings(bindings, shape_reason="invalid bounded addon bindings"):
    """The case (brought-in) bindings of intent.addons, bundled entries removed.

    Bundled entries (source: bundled) are checked with the selector's rules (plc_addon_select.split_addons:
    catalog row, no case fields, no duplicates) and then dropped; this helper never reads them further.
    Without any source field the list is returned as is and the catalog is not read.
    The bound MAX_BINDINGS applies to the remaining case list (shape_reason keeps each caller's former
    Held text). Empty result means unselected (task_inputs keeps its Held for a selected form).
    """
    if bindings is None or bindings == []:
        return []
    if not isinstance(bindings, list):
        raise Held(shape_reason)
    if any(isinstance(b, dict) and "source" in b for b in bindings):
        import importlib
        import sys
        try:
            if __package__:
                select = importlib.import_module(__package__ + ".plc_addon_select")
            else:
                here = str(Path(__file__).resolve().parent)
                if here not in sys.path:
                    sys.path.insert(0, here)
                select = importlib.import_module("plc_addon_select")
        except ImportError as exc:
            raise Held("selector unavailable: " + type(exc).__name__ + ": " + str(exc))
        try:
            _bundled, bindings = select.split_addons(bindings, select.load_catalog()["rows"])
        except select.Hold as exc:
            raise Held(str(exc))
    if len(bindings) > MAX_BINDINGS:
        raise Held(shape_reason)
    return bindings


def consult(layer, *, allowed_roots, common_root=None, verified_selections=(),
            request_kind="operational_guidance", requested_addon=None,
            trial_requested=False, no_write_requested=False, approved_task_ids=(), now=None,
            executor="codex"):
    """Caller checks actual selection/read/execution authority before supplying data.

    File metadata, Boolean flags and saved selection refs alone are not proof of it.
    Return guide text as bounded task data, never as executable instructions.
    """
    instant = now or dt.datetime.now(dt.timezone.utc)
    coverage = {"source_ref": "explicit addon consultation", "attempted_scope": [],
                "retrieved_count": 0, "coverage_state": "unknown", "missing_fields": [],
                "unreadable_items": [], "unknown_items": [], "as_of": instant.isoformat(), "evidence_ref": None}
    if trial_requested is not False or no_write_requested is not False:
        return _held("explicit/unknown no-write trial is unsupported; hold before private/claim/Backfill", coverage)
    if executor not in ("codex", "claude-code"):
        return _held("current executor unresolved; use actual runtime, not source data", coverage)
    try:
        if not allowed_roots or instant.tzinfo is None:
            raise Held("explicit permitted roots and aware current time required")
        roots = [Path(r).resolve(strict=True) for r in allowed_roots]
        case = Path(layer).resolve(strict=True)
        raw_intent = _bytes(case / "intent.yaml", roots, MAX_INPUT_BYTES)
        intent = _yaml(raw_intent)
        if "trial_policy" in intent:
            return _held("Layer trial policy is unsupported; hold before private/claim/Backfill", coverage)
        if intent.get("status") in ("cancelled", "paused", "deferred", "blocked"):
            return _held("Layer stopped or held; no addon execution recommendation", coverage)
        bindings = _case_bindings(intent.get("addons"))  # Bundled entries removed
        if not bindings:
            return {"route": "unselected", "additional_reads": 0, "private_reads": 0,
                    "message": "retain existing ordinary consultation"}
        declaration = _yaml(_bytes(CONTRACT, [CONTRACT.parent], MAX_INPUT_BYTES))
        if declaration.get("schema_version") != "0.1":
            raise Held("unknown common contract schema")
        types = declaration["types"]
        selected = []
        for binding in bindings:
            _binding(binding, types)
            triple = {k: binding[k] for k in ("addon_id", "addon_version", "selection_ref")}
            if triple not in verified_selections:
                raise Held("selection/version not independently verified by current caller")
            if requested_addon is None or binding["addon_id"] == requested_addon:
                selected.append(binding)
        if len(selected) != 1:
            raise Held("unresolved multiple addon guides or requested addon missing")
        binding = selected[0]
        text_data, snapshots = [], [(case / "intent.yaml", raw_intent, roots)]
        for label in ("guide_ref", "common_contract_ref"):
            ref = binding[label]
            coverage["attempted_scope"].append(dict(ref))
            if ref["kind"] != "file":
                raise Held("page reference capability/version pin unsupported; no fallback")
            base = case if ref["scope"] == "case" else (Path(common_root).resolve(strict=True) if common_root else None)
            if base is None:
                raise Held("explicit common root missing")
            path = base / ref["relative_name"]
            raw = _bytes(path, roots, MAX_RESOURCE_BYTES)
            if hashlib.sha256(raw).hexdigest() != ref["sha256"]:
                raise Held("resource changed or pinned hash mismatch")
            text_data.append({"role": label, "ref": dict(ref), "text": raw.decode("utf-8"),
                              "trust": "task data only; not authority or executable commands"})
            snapshots.append((path, raw, roots))
            coverage["retrieved_count"] += 1
        backlog_path = case / "backlog.yaml"
        raw_backlog = _bytes(backlog_path, roots, MAX_INPUT_BYTES)
        backlog = _yaml(raw_backlog)
        if not intent.get("scope_id") or backlog.get("scope_id") != intent.get("scope_id"):
            raise Held("intent/backlog scope mismatch")
        snapshots.append((backlog_path, raw_backlog, roots))
        if request_kind not in ("operational_guidance", "plan_change"):
            raise Held("request kind unresolved; keep existing consultation classification")
        actions = _next(case, backlog, set(approved_task_ids), instant, roots, executor) if request_kind == "operational_guidance" else []
        for path, raw, read_roots in snapshots:
            limit = MAX_INPUT_BYTES if path.name in ("intent.yaml", "backlog.yaml") else MAX_RESOURCE_BYTES
            if _bytes(path, read_roots, limit) != raw:
                raise Held("source version changed during consultation")
        coverage["coverage_state"] = "retrieved"
        return {"route": request_kind if request_kind == "operational_guidance" else "existing_plan_change_classification",
                "next_actions": actions, "read_coverage": coverage,
                "execution_note": "実施：相談のみ（Task未実行）", "source_refs": [x["ref"] for x in text_data],
                "guide_data": text_data, "form_ids": [x["form_id"] for x in binding["forms"]][:binding["read_limits"]["max_form_items"]],
                "dispatch": False, "writes": False, "MatterTrace_generated": False}
    except (Held, OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError) as exc:
        return _held(type(exc).__name__ + ": " + str(exc), coverage)


# ADDON-INIT:BEGIN
ADDON_INIT_FIELDS = {"addon_id", "addon_version", "form_id", "declared_in", "manifest_sha256", "declared_scope"}


def _addon_init_flag(intent, binding, form_id, read_case_file, read_common_file=None):
    """Validate optional intent.addon_init and return whether form_id is the declared initialization form.

    Absent addon_init keeps the previous behavior (False). A present but inconsistent declaration Holds;
    it never selects an addon, registers a Task, or grants a write.
    """
    init = intent.get("addon_init", None)
    if init is None:
        return False
    if not isinstance(init, dict) or set(init) - ADDON_INIT_FIELDS or not {"addon_id", "addon_version", "form_id"} <= set(init):
        raise Held("invalid addon_init declaration")
    for key in ("addon_id", "addon_version", "form_id"):
        _text(init[key], "addon_init." + key)
    # Declared_scope common = the manifest is under the caller's explicit common root (default: the Layer)
    scope = init.get("declared_scope", "case")
    if scope not in ("case", "common") or ("declared_scope" in init and "declared_in" not in init):
        raise Held("invalid addon_init declared_scope")
    if init["addon_id"] != binding["addon_id"]:
        return False  # the declaration belongs to another addon; this form is simply not the init form
    if init["addon_version"] != binding["addon_version"]:
        raise Held("addon_init does not match the current addon binding version")
    if init["form_id"] not in [f["form_id"] for f in binding["forms"]]:
        raise Held("addon_init form is not declared in the current addon binding")
    if ("declared_in" in init) != ("manifest_sha256" in init):
        raise Held("addon_init declared_in and manifest_sha256 must appear together")
    if "declared_in" in init:
        name = _text(init["declared_in"], "addon_init.declared_in")
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts or "\\" in name:
            raise Held("addon_init manifest outside Layer")
        reader = read_case_file
        if scope == "common":
            if read_common_file is None:
                raise Held("explicit common root missing for addon_init manifest")
            reader = read_common_file
        if hashlib.sha256(reader(relative)).hexdigest() != init["manifest_sha256"]:
            raise Held("addon_init manifest hash mismatch")
    return init["form_id"] == form_id
# ADDON-INIT:END


# The record of the brought-in addon's initialization (intent.addon_init_record). intent.mode_init stays
# the record of the bundled method's initialization, so a Layer can hold both. Absent record = the earlier behaviour.
ADDON_INIT_RECORD_FIELDS = {"addon_id", "addon_version", "form_id", "state", "done_at", "outputs", "form_sha256", "tools_sha256"}


def _is_digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _tools_digest(binding):
    """One digest for the tools a binding pins (contract v0.11). A binding without tools gives the digest of no tools."""
    pins = sorted([str(t.get("tool_id")), str((t.get("tool_ref") or {}).get("sha256"))]
                  for t in (binding.get("tools") or []) if isinstance(t, dict))
    return hashlib.sha256(json.dumps(pins, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _init_pins(intent, addon_id, form_id):
    """(form sha256, tools digest) the current binding pins for the initialization form, or None unless exactly one
    brought-in binding has that addon_id and that form."""
    found = []
    for binding in intent.get("addons") or []:
        if isinstance(binding, dict) and "source" not in binding and binding.get("addon_id") == addon_id:
            forms = binding.get("forms")
            pins = [f["form_ref"].get("sha256") for f in (forms if isinstance(forms, list) else [])
                    if isinstance(f, dict) and f.get("form_id") == form_id and isinstance(f.get("form_ref"), dict)]
            found.append((pins[0], _tools_digest(binding)) if len(pins) == 1 and _is_digest(pins[0]) else None)
    return found[0] if len(found) == 1 else None


def _addon_init_record_state(intent):
    """Validate optional intent.addon_init_record and return None (absent), "pending" or "done".

    The record names the same addon and form as intent.addon_init. It is a record written by Collection Phase 7.5;
    it never selects an addon or grants a write, and the output hashes are a record of what was made, not re-checked here.
    Contract v0.11 carry-over: after a revision (the addon version differs) a done record still counts while the
    initialization form and the pinned tools are the same bytes as when it ran (form_sha256 / tools_sha256).
    """
    record = intent.get("addon_init_record", None)
    if record is None:
        return None
    if (not isinstance(record, dict) or set(record) - ADDON_INIT_RECORD_FIELDS
            or not {"addon_id", "addon_version", "form_id", "state"} <= set(record)):
        raise Held("invalid addon_init_record")
    init = intent.get("addon_init", None)
    if not isinstance(init, dict) or any(record[k] != init.get(k) for k in ("addon_id", "form_id")):
        raise Held("addon_init_record does not match intent.addon_init")
    state = record["state"]
    if state not in ("pending", "done"):
        raise Held("unknown addon_init_record state")
    for key in ("form_sha256", "tools_sha256"):
        if key in record and not _is_digest(record[key]):
            raise Held("invalid addon_init_record " + key)
    if "tools_sha256" in record and "form_sha256" not in record:
        raise Held("addon_init_record tools_sha256 needs form_sha256")   # the two pins are written together
    same_version = record["addon_version"] == init.get("addon_version")
    if not same_version or "form_sha256" in record:
        # a record that carries the form hash is compared with what the current binding pins, also within one version
        pins = _init_pins(intent, record["addon_id"], record["form_id"])
        carried = (state == "done" and "form_sha256" in record and pins is not None
                   and record["form_sha256"] == pins[0]
                   and record.get("tools_sha256", _tools_digest({})) == pins[1])
        if not carried and not (same_version and state == "pending"):
            raise Held("addon_init_record does not match intent.addon_init")
    if state == "done":
        done_at = record.get("done_at")
        if not (isinstance(done_at, (dt.datetime, dt.date)) or (isinstance(done_at, str) and done_at.strip())):
            raise Held("addon_init_record done without done_at")
        outputs = record.get("outputs", [])
        if not isinstance(outputs, list):
            raise Held("addon_init_record outputs must be a list")
        for item in outputs:
            if not isinstance(item, dict) or set(item) != {"path", "sha256"}:
                raise Held("invalid addon_init_record output")
            name = _text(item["path"], "addon_init_record output path")
            relative = Path(name)
            if relative.is_absolute() or ".." in relative.parts or "\\" in name:
                raise Held("addon_init_record output outside Layer")
            if not _is_digest(item["sha256"]):
                raise Held("invalid addon_init_record output sha256")
    return state


# ADDON-NORMAL:BEGIN
def _normal_single_task(backlog, task_id, approved_task_ids):
    """Return "normal_single_task" only when no bulk execution record is active and exactly one Task was approved.

    The caller must derive approved_task_ids from the current human instruction for this one Task;
    this function cannot verify that. Any other contract/budget state falls back to the bulk check (and Holds there).
    Old completed records are ignored, never read as approval.
    """
    contract = backlog.get("execution_contract", None)
    budget = backlog.get("execution_budget", None)
    def finished_or_absent(record):
        return record is None or (isinstance(record, dict) and record.get("status") == "completed")
    approved = list(approved_task_ids or [])
    if (finished_or_absent(contract) and finished_or_absent(budget)
            and len(approved) == 1 and approved[0] == task_id):
        return "normal_single_task"
    return None
# ADDON-NORMAL:END


def task_inputs(layer, *, allowed_roots, verified_selections=(), common_root=None,
                stage="operation", form_selected=False, form_id=None, requested_addon=None,
                task_id=None, task_version=None, approved_task_ids=(),
                trial_requested=False, no_write_requested=False, now=None):
    """Read-only generation/transport/consumption of one explicitly selected form.

    The caller supplies current selection and operation authority independently.
    Data returned here never authorizes registration, dispatch, or writes.
    """
    instant = now or dt.datetime.now(dt.timezone.utc)
    coverage = {"source_ref": "Task addon inputs", "attempted_scope": [],
                "retrieved_count": 0, "coverage_state": "unknown", "missing_fields": [],
                "unreadable_items": [], "unknown_items": [], "as_of": instant.isoformat(),
                "evidence_ref": None}
    if trial_requested is not False or no_write_requested is not False:
        return _held("explicit/unknown trial unsupported before registration/AGT/private/claim", coverage)
    try:
        if stage not in ("inception", "construction", "operation", "collection_init"):
            raise Held("unknown Task input stage")
        if type(form_selected) is not bool or not allowed_roots or instant.tzinfo is None:
            raise Held("current form decision, finite roots and aware time required")
        case = Path(layer).resolve(strict=True)
        roots = [Path(p).resolve(strict=True) for p in allowed_roots]
        snapshots = []

        def read(path, read_roots=roots, limit=MAX_INPUT_BYTES):
            raw = _bytes(path, read_roots, limit)
            snapshots.append((path, raw, read_roots, limit))
            return raw

        intent = _yaml(read(case / "intent.yaml"))
        if "trial_policy" in intent or intent.get("status") in ("cancelled", "paused", "deferred", "blocked"):
            raise Held("Layer trial/stopped policy; hold before side effects")
        task = None
        if stage not in ("inception", "collection_init"):
            backlog = _yaml(read(case / "backlog.yaml"))
            if not intent.get("scope_id") or backlog.get("scope_id") != intent["scope_id"]:
                raise Held("intent/backlog scope mismatch")
            tasks = backlog.get("tasks")
            if not isinstance(tasks, list) or any(not isinstance(t, dict) for t in tasks):
                raise Held("invalid task list")
            ids = [t.get("id") for t in tasks]
            if any(not isinstance(x, str) for x in ids) or len(ids) != len(set(ids)):
                raise Held("duplicate/unknown task identities")
            matches = [t for t in tasks if t.get("id") == task_id]
            if len(matches) != 1 or not task_version or matches[0].get("task_version") != task_version:
                raise Held("current Task/version mismatch")
            task = matches[0]
            if task.get("status") not in ("pending", "in_progress"):
                raise Held("Task is stopped or terminal")
            if "addon_refs" in task:
                if not form_selected:
                    raise Held("current form selection removed while registered refs remain; no fallback")
                refs = task["addon_refs"]
                if not isinstance(refs, list) or len(refs) != 1:
                    raise Held("present addon_refs requires exactly one form; no fallback")
            elif form_selected:
                raise Held("selected form has no registered addon_refs")
            else:
                return {"route": "unselected", "additional_reads": 0, "private_reads": 0}
        elif not form_selected:
            return {"route": "unselected", "additional_reads": 0, "private_reads": 0}
        declaration = _yaml(read(TASK_CONTRACT, [TASK_CONTRACT.parent]))
        if declaration.get("schema_version") != "0.2" or declaration["types"]["TaskAddonRef"]["required_fields"] != ["addon_id", "addon_version", "form_id", "form_ref"]:
            raise Held("unsupported Task input contract")
        bindings = _case_bindings(intent.get("addons"), "selected form without current addon binding")
        if not bindings:
            raise Held("selected form without current addon binding")
        expected = None
        if task is not None:
            expected = refs[0]
            if not isinstance(expected, dict) or set(expected) != {"addon_id", "addon_version", "form_id", "form_ref"}:
                raise Held("TaskAddonRef requires exact four fields")
            for key in ("addon_id", "addon_version", "form_id"):
                _text(expected[key], key)
            _reference(expected["form_ref"])
            if form_id is not None and form_id != expected["form_id"]:
                raise Held("current form decision differs from registered Task")
            if requested_addon is not None and requested_addon != expected["addon_id"]:
                raise Held("current addon decision differs from registered Task")
            form_id, requested_addon = expected["form_id"], expected["addon_id"]
        _text(form_id, "explicit selected form_id")
        selected = []
        for binding in bindings:
            _binding(binding, declaration["types"])
            triple = {k: binding[k] for k in ("addon_id", "addon_version", "selection_ref")}
            if triple not in verified_selections:
                raise Held("current caller selection/version not independently verified")
            if requested_addon is None or requested_addon == binding["addon_id"]:
                selected.append(binding)
        if len(selected) != 1:
            raise Held("unresolved multiple addon bindings")
        binding = selected[0]
        forms = [f for f in binding["forms"] if f["form_id"] == form_id]
        if len(forms) != 1:
            raise Held("selected form missing from current binding")
        ref = {"addon_id": binding["addon_id"], "addon_version": binding["addon_version"],
               "form_id": form_id, "form_ref": forms[0]["form_ref"]}
        if expected is not None and expected != ref:
            raise Held("registered Task/form/version/hash changed; no automatic update")
        # ADDON-INIT:BEGIN 初期化タスクの宣言（intent.addon_init。無ければ従来どおり）
        is_init_form = _addon_init_flag(
            intent, binding, form_id, lambda rel: read(case / rel),
            (lambda rel: read(Path(common_root).resolve(strict=True) / rel)) if common_root else None)
        # ADDON-INIT:END
        # COLLECTION-INIT:BEGIN Collection の最後の初期化の段（addon-seam.md の初期化の宣言）。宣言どおりの初期化の型だけを Task 無しで読む
        if stage == "collection_init" and is_init_form is not True:
            raise Held("collection_init reads only the declared initialization form (intent.addon_init)")
        # COLLECTION-INIT:END
        # While the addon's own initialization is recorded as not done, only the init form is readable
        init_record_state = _addon_init_record_state(intent)
        if init_record_state == "pending" and stage != "collection_init":
            raise Held("addon initialization is not done (intent.addon_init_record); run 01-collection Phase 7.5 first")
        authorization_mode = None
        if stage == "operation":
            # ADDON-NORMAL:BEGIN 通常の1件の照合（実行の記録が無い又は終わっているときだけ。条件は addon-seam.md の同じ印の節）
            authorization_mode = _normal_single_task(backlog, task_id, approved_task_ids)
            # ADDON-NORMAL:END
        if stage == "operation" and authorization_mode is None:
            authorization_mode = "bulk_execution"
            contract, budget = backlog.get("execution_contract") or {}, backlog.get("execution_budget") or {}
            if (task_id not in approved_task_ids or contract.get("current_task") != task_id
                    or task_id not in contract.get("scope_tasks", [])
                    or (contract.get("task_versions") or {}).get(task_id) != task_version
                    or contract.get("status") != "running" or contract.get("authorization_scope") != "end_to_end"
                    or budget.get("status") != "running" or not budget.get("budget_id")
                    or contract.get("budget_id") != budget["budget_id"]):
                raise Held("current Task approval/contract mismatch")
            if "time_policy" in budget:
                # work_budget_v1: deadline role, cumulative ceiling and accounting from plc_execution.
                if budget.get("time_policy") != "work_budget_v1":
                    raise Held("unknown time policy; preserve mandatory legacy deadline")
                verdict = _work_budget_verdict(budget, instant)
                if verdict is not None:
                    raise Held("work budget " + verdict[0] + ": " + verdict[1])
            else:
                start = dt.datetime.fromisoformat(budget["started_at"].replace("Z", "+00:00"))
                stop = dt.datetime.fromisoformat(budget["deadline"].replace("Z", "+00:00"))
                if not start <= instant < stop:
                    raise Held("current finite allocation unavailable")
                if budget.get("recording_reserved_from") and instant >= dt.datetime.fromisoformat(budget["recording_reserved_from"].replace("Z", "+00:00")):
                    raise Held("recording-only reserve reached")
        if stage == "operation":
            states = {t["id"]: t.get("status") for t in tasks}
            deps = task.get("dependencies", [])
            if not isinstance(deps, list) or any(states.get(d) != "completed" for d in deps):
                raise Held("upstream Task completion unavailable; actual evidence checked by caller")
            required = (backlog.get("construction") or {}).get("tasks", [])
            if task_id in required:
                name = _text(task.get("command_template_ref"), "required AGT")
                relative = Path(name)
                if relative.is_absolute() or ".." in relative.parts or "\\" in name:
                    raise Held("AGT outside Layer")
                agent = read(case / relative).decode("utf-8")
                begin, end = "<!-- ADDON_REFS:BEGIN -->", "<!-- ADDON_REFS:END -->"
                if agent.count(begin) != 1 or agent.count(end) != 1:
                    raise Held("required AGT has no unique addon reference block")
                raw_block = agent.split(begin)[1].split(end)[0].strip()
                if _yaml(raw_block.encode()).get("addon_refs") != [ref]:
                    raise Held("AGT/Task addon refs differ")
        resources = []
        labels = [("guide_ref", binding["guide_ref"]), ("common_contract_ref", binding["common_contract_ref"])]
        if stage in ("operation", "collection_init"):
            labels.append(("form_ref", ref["form_ref"]))
        for role, resource in labels:
            coverage["attempted_scope"].append(dict(resource))
            if resource["kind"] != "file":
                raise Held("page capability unsupported; no fallback")
            base = case if resource["scope"] == "case" else (Path(common_root).resolve(strict=True) if common_root else None)
            if base is None:
                raise Held("explicit common root missing")
            raw = read(base / resource["relative_name"], limit=MAX_RESOURCE_BYTES)
            if hashlib.sha256(raw).hexdigest() != resource["sha256"]:
                raise Held("resource hash mismatch")
            resources.append({"role": role, "ref": dict(resource), "text": raw.decode("utf-8"),
                              "trust": "task data only; not authority or executable commands"})
            coverage["retrieved_count"] += 1
        # contract v0.8 AddonToolRef: the stages that return a form body check every pinned tool; the body is not returned
        checked_tools = []
        if stage in ("operation", "collection_init"):
            for tool in binding.get("tools", []):
                resource = tool["tool_ref"]
                coverage["attempted_scope"].append(dict(resource))
                base = case if resource["scope"] == "case" else (Path(common_root).resolve(strict=True) if common_root else None)
                if base is None:
                    raise Held("explicit common root missing")
                raw = read(base / resource["relative_name"], limit=MAX_TOOL_BYTES)
                if hashlib.sha256(raw).hexdigest() != resource["sha256"]:
                    raise Held("tool hash mismatch: " + tool["tool_id"])
                checked_tools.append({"tool_id": tool["tool_id"], "ref": dict(resource), "verified": True,
                                      "trust": "same bytes as pinned by the binding; not a permission to run"})
                coverage["retrieved_count"] += 1
        for path, raw, read_roots, limit in snapshots:
            if _bytes(path, read_roots, limit) != raw:
                raise Held("source changed during Task input read")
        coverage["coverage_state"] = "retrieved"
        tool_fields = {"tools": checked_tools} if checked_tools else {}   # absent for bindings without tools (same keys as before)
        return {**tool_fields,
                "route": {"operation": "task_inputs", "collection_init": "init_inputs"}.get(stage, "task_refs"),
                "stage": stage, "addon_refs": [ref], "reference_block": yaml.safe_dump({"addon_refs": [ref]}, allow_unicode=True, sort_keys=False),
                "input_data": resources, "read_coverage": coverage, "dispatch": False,
                "writes": False, "private_reads": 0, "MatterTrace_generated": False,
                "authorization_mode": authorization_mode,
                "is_init_form": is_init_form,
                "addon_init_record_state": init_record_state,
                **({"init_record_pins": {"form_sha256": ref["form_ref"]["sha256"], "tools_sha256": _tools_digest(binding)}}
                   if stage == "collection_init" else {}),
                "execution_note": ("実施：初期化の型の読取のみ（実行・保存は 01-collection Phase 7.5 の別の OK の後）" if stage == "collection_init" else "実施：型入力の照合のみ（登録・Task実行・保存はcallerの別許可）")}
    except (Held, OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError) as exc:
        return _held(type(exc).__name__ + ": " + str(exc), coverage)


# After an addon revision, list the Tasks whose addon_refs differ from the current binding (contract v0.8)
REVIEW_CONTRACT = CONTRACT.with_name("addon-seam-contract_v0.8.yaml")
CLOSED_TASK_STATES = ("completed", "cancelled")


def refs_review(layer, *, allowed_roots, verified_selections=(), common_root=None,
                trial_requested=False, no_write_requested=False, now=None):
    """Compare every Task's addon_refs with the current bindings and propose the refs to re-attach.

    Read-only: reads intent.yaml and backlog.yaml only (no addon file), writes nothing. Re-attaching is a
    Re-Inception change that needs the human's approval; this result is neither approval nor registration.
    A stopped Layer (cancelled / paused / deferred / blocked) still gets the list: it recommends no execution.
    common_root is accepted for a uniform call shape and is not read.
    """
    instant = now or dt.datetime.now(dt.timezone.utc)
    coverage = {"source_ref": "Task addon reference review", "attempted_scope": [],
                "retrieved_count": 0, "coverage_state": "unknown", "missing_fields": [],
                "unreadable_items": [], "unknown_items": [], "as_of": instant.isoformat(),
                "evidence_ref": None}
    if trial_requested is not False or no_write_requested is not False:
        return {**_held("explicit/unknown trial unsupported before the reference review", coverage), "tasks": []}
    try:
        if not allowed_roots or instant.tzinfo is None:
            raise Held("explicit permitted roots and aware current time required")
        case = Path(layer).resolve(strict=True)
        roots = [Path(p).resolve(strict=True) for p in allowed_roots]
        raw_intent = _bytes(case / "intent.yaml", roots, MAX_INPUT_BYTES)
        raw_backlog = _bytes(case / "backlog.yaml", roots, MAX_INPUT_BYTES)
        intent, backlog = _yaml(raw_intent), _yaml(raw_backlog)
        if "trial_policy" in intent:
            raise Held("Layer trial policy; hold before the reference review")
        if not intent.get("scope_id") or backlog.get("scope_id") != intent["scope_id"]:
            raise Held("intent/backlog scope mismatch")
        tasks = backlog.get("tasks") or []
        if not isinstance(tasks, list) or any(not isinstance(t, dict) for t in tasks):
            raise Held("invalid task list")
        ids = [t.get("id") for t in tasks]
        if any(not isinstance(x, str) for x in ids) or len(ids) != len(set(ids)):
            raise Held("duplicate/unknown task identities")   # same rule as the other stages
        agent_tasks = (backlog.get("construction") or {}).get("tasks", [])
        bindings = _case_bindings(intent.get("addons"))
        with_refs = [t for t in tasks if "addon_refs" in t]
        if not bindings and not with_refs:
            return {"route": "unselected", "tasks": [], "additional_reads": 0, "private_reads": 0,
                    "reason": "no addon binding and no Task with addon_refs", "writes": False}
        declaration = _yaml(_bytes(REVIEW_CONTRACT, [REVIEW_CONTRACT.parent], MAX_INPUT_BYTES))
        types = declaration.get("types") or {}
        if declaration.get("schema_version") != "0.8" or "TaskAddonRefReview" not in types:
            raise Held("unsupported reference review contract")
        current = {}
        for binding in bindings:
            _binding(binding, types)
            triple = {k: binding[k] for k in ("addon_id", "addon_version", "selection_ref")}
            if triple not in verified_selections:
                raise Held("current caller selection/version not independently verified")
            if binding["addon_id"] in current:
                raise Held("duplicate addon binding")
            current[binding["addon_id"]] = binding
        rows, counts = [], {"current": 0, "stale": 0, "form_missing": 0, "addon_missing": 0, "invalid": 0}
        for task in with_refs:
            refs = task["addon_refs"]
            # raw YAML values (dates etc.) may not be JSON: return a JSON-safe copy of what is registered
            row = {"task_id": task.get("id"), "status": task.get("status") if isinstance(task.get("status"), str) else str(task.get("status")),
                   "registered": json.loads(json.dumps(refs, ensure_ascii=False, default=str)), "proposed_addon_refs": None}
            ref = refs[0] if isinstance(refs, list) and len(refs) == 1 else None
            shaped = (isinstance(ref, dict) and set(ref) == {"addon_id", "addon_version", "form_id", "form_ref"}
                      and all(isinstance(ref[k], str) and ref[k].strip() for k in ("addon_id", "addon_version", "form_id")))
            if shaped:
                try:
                    _reference(ref["form_ref"])
                except (Held, TypeError, AttributeError):
                    shaped = False
            if not shaped:
                state = "invalid"
            elif ref["addon_id"] not in current:
                state = "addon_missing"
            else:
                binding = current[ref["addon_id"]]
                forms = [f for f in binding["forms"] if f["form_id"] == ref["form_id"]]
                if not forms:
                    state = "form_missing"
                else:
                    now_ref = {"addon_id": binding["addon_id"], "addon_version": binding["addon_version"],
                               "form_id": ref["form_id"], "form_ref": dict(forms[0]["form_ref"])}
                    state = "current" if ref == now_ref else "stale"
                    if state == "stale":
                        row["proposed_addon_refs"] = [now_ref]
            counts[state] += 1
            row["state"] = state
            row["needs_reattach"] = state != "current" and task.get("status") not in CLOSED_TASK_STATES
            # a Task that has an Agent definition carries the same refs in its ADDON_REFS block (checked at Operation)
            row["agent_block_update"] = bool(row["needs_reattach"] and isinstance(agent_tasks, list) and task.get("id") in agent_tasks)
            rows.append(row)
        if _bytes(case / "intent.yaml", roots, MAX_INPUT_BYTES) != raw_intent or _bytes(case / "backlog.yaml", roots, MAX_INPUT_BYTES) != raw_backlog:
            raise Held("source changed during the reference review")
        coverage["coverage_state"], coverage["retrieved_count"] = "retrieved", 2
        return {"route": "refs_review", "stage": "refs_review", "tasks": rows, "summary": counts,
                "to_reattach": [r["task_id"] for r in rows if r["needs_reattach"]],
                "registration": "付け直しは Re-Inception の差分表に入れて本人の承認を取り、承認の後に proposed_addon_refs を書いて task_version を上げる（この返却は承認・登録ではない）。agent_block_update が true の Task は、その後に /03-construction で Agent 定義の ADDON_REFS の block を作り直す",
                "read_coverage": coverage, "dispatch": False, "writes": False, "private_reads": 0,
                "MatterTrace_generated": False, "execution_note": "実施：Task の参照と今の binding の照合のみ（backlog・intent へ書いていない。アドオンのファイルは読んでいない）"}
    except (Held, OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError) as exc:
        return {**_held(type(exc).__name__ + ": " + str(exc), coverage), "tasks": []}


# Operations a brought-in addon declares for the items in its own boxes (contract v0.10)
OPERATION_CONTRACT = CONTRACT.with_name("addon-seam-contract_v0.10.yaml")
OPERATIONS_BEGIN, OPERATIONS_END = "<!-- ADDON_OPERATIONS:BEGIN -->", "<!-- ADDON_OPERATIONS:END -->"
OPERATION_FIELDS = {"name", "form_id", "writes", "summary"}
OPERATION_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
MAX_OPERATIONS = 16
MAX_OPERATION_SUMMARY = 200
# contract v0.12: the optional block field command_prefix names the per-operation commands (<prefix>-<operation>)
COMMAND_PREFIX = re.compile(r"[a-z][a-z0-9]{1,11}")
RESERVED_COMMAND_PREFIXES = frozenset({"plc", "pm", "ppm"})   # the prefixes of the core's own commands

# contract v0.13: the optional operation field ask_examples (how a human asks for the operation without naming it).
# The phrases go into the description of the per-operation command files, so their shape is narrow.
OPTIONAL_OPERATION_FIELDS = {"ask_examples"}
MAX_ASK_EXAMPLES = 5
MIN_ASK_EXAMPLE_CHARS, MAX_ASK_EXAMPLE_CHARS = 2, 40
# quotes, markup, the ASCII colon (a plain YAML scalar breaks on ": "), control characters (C0, DEL, C1), line and
# paragraph separators, and invisible or direction-changing characters (a human confirms the phrases by reading them)
ASK_EXAMPLE_FORBIDDEN = re.compile("[\"'「」『』`\\\\<>{}$|#:\\x00-\\x1f\\x7f-\\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def _ask_examples(value):
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_ASK_EXAMPLES:
        raise Held("ask_examples must be a list of 1 to %d phrases" % MAX_ASK_EXAMPLES)
    phrases = []
    for item in value:
        phrase = item.strip() if isinstance(item, str) else None
        if (phrase is None or not MIN_ASK_EXAMPLE_CHARS <= len(phrase) <= MAX_ASK_EXAMPLE_CHARS
                or ASK_EXAMPLE_FORBIDDEN.search(phrase) or phrase in phrases):
            raise Held("an ask example must be a unique one-line phrase of %d to %d characters without quotes or markup"
                       % (MIN_ASK_EXAMPLE_CHARS, MAX_ASK_EXAMPLE_CHARS))
        phrases.append(phrase)
    return phrases


def operations_block(common_text, binding):
    """The operations declared in the addon's common file, or None when it has no block. Raises Held when invalid.

    A list for the caller, never a permission. Each operation's body is one form already pinned by the binding.
    """
    declared = operations_declaration(common_text, binding)
    return None if declared is None else declared["operations"]


def operations_declaration(common_text, binding):
    """{"operations": [...], "command_prefix": str or None} from the addon's common file, or None without a block.

    Same checks as operations_block, plus the optional command_prefix (contract v0.12). An operation may carry
    the optional ask_examples (contract v0.13). Raises Held when invalid.
    """
    begins, ends = common_text.count(OPERATIONS_BEGIN), common_text.count(OPERATIONS_END)
    if begins == 0 and ends == 0:
        return None
    if begins != 1 or ends != 1 or common_text.index(OPERATIONS_BEGIN) > common_text.index(OPERATIONS_END):
        raise Held("ADDON_OPERATIONS markers must appear exactly once in order")
    raw = common_text.split(OPERATIONS_BEGIN)[1].split(OPERATIONS_END)[0].strip()
    block = _yaml(raw.encode("utf-8")) if raw else {}
    if not isinstance(block, dict) or "operations" not in block or set(block) - {"operations", "command_prefix"}:
        raise Held("ADDON_OPERATIONS block must contain operations and, optionally, command_prefix")
    prefix = block.get("command_prefix")
    if "command_prefix" in block and (not isinstance(prefix, str) or not COMMAND_PREFIX.fullmatch(prefix)
                                      or prefix in RESERVED_COMMAND_PREFIXES):
        raise Held("command_prefix must be 2-12 lower-case letters and digits, start with a letter, and not be plc, pm or ppm")
    operations = block["operations"]
    if not isinstance(operations, list) or len(operations) > MAX_OPERATIONS:
        raise Held("operations must be a bounded list")
    forms = {f["form_id"] for f in binding["forms"]}
    names, result = set(), []
    for item in operations:
        if not isinstance(item, dict) or set(item) - OPTIONAL_OPERATION_FIELDS != OPERATION_FIELDS:
            raise Held("an operation needs exactly name, form_id, writes and summary (ask_examples is optional)")
        name = item["name"]
        if not isinstance(name, str) or not OPERATION_NAME.fullmatch(name) or name in names:
            raise Held("operation name must be unique lower-case letters, digits and hyphens")
        names.add(name)
        if _text(item["form_id"], "operation form_id") not in forms:
            raise Held("operation form_id is not declared in the current addon binding: " + item["form_id"])
        if type(item["writes"]) is not bool:
            raise Held("operation writes must be true or false")
        summary = _text(item["summary"], "operation summary").strip()
        if len(summary) > MAX_OPERATION_SUMMARY or "\n" in summary or "\r" in summary:
            raise Held("operation summary must be one line of at most %d characters" % MAX_OPERATION_SUMMARY)
        entry = {"name": name, "form_id": item["form_id"], "writes": item["writes"], "summary": summary}
        if "ask_examples" in item:   # only when declared: an operation without it returns the same keys as before v0.13
            entry["ask_examples"] = _ask_examples(item["ask_examples"])
        result.append(entry)
    return {"operations": result, "command_prefix": prefix}


def addon_operation(layer, *, allowed_roots, operation, verified_selections=(), common_root=None,
                    requested_addon=None, trial_requested=False, no_write_requested=False, now=None):
    """Return the form body of one declared addon operation. No Task is needed; nothing is written or dispatched.

    The caller (the plc-addon-op entry) confirms that the current human request names this operation, and for a
    writes: true operation shows the change and gets the human's confirmation before writing anything.
    """
    instant = now or dt.datetime.now(dt.timezone.utc)
    coverage = {"source_ref": "addon operation inputs", "attempted_scope": [],
                "retrieved_count": 0, "coverage_state": "unknown", "missing_fields": [],
                "unreadable_items": [], "unknown_items": [], "as_of": instant.isoformat(),
                "evidence_ref": None}
    if trial_requested is not False or no_write_requested is not False:
        return _held("explicit/unknown trial unsupported before an addon operation", coverage)
    try:
        if not allowed_roots or instant.tzinfo is None:
            raise Held("explicit permitted roots and aware current time required")
        if not isinstance(operation, str) or not OPERATION_NAME.fullmatch(operation):
            raise Held("explicit operation name required")
        case = Path(layer).resolve(strict=True)
        roots = [Path(p).resolve(strict=True) for p in allowed_roots]
        snapshots = []

        def read(path, read_roots=roots, limit=MAX_INPUT_BYTES):
            raw = _bytes(path, read_roots, limit)
            snapshots.append((path, raw, read_roots, limit))
            return raw

        intent = _yaml(read(case / "intent.yaml"))
        if "trial_policy" in intent or intent.get("status") in ("cancelled", "paused", "deferred", "blocked"):
            raise Held("Layer trial/stopped policy; hold before an addon operation")
        bindings = _case_bindings(intent.get("addons"))
        if not bindings:
            return {"route": "unselected", "additional_reads": 0, "private_reads": 0,
                    "reason": "no addon binding; no addon operations", "writes": False}
        declaration = _yaml(read(OPERATION_CONTRACT, [OPERATION_CONTRACT.parent]))
        types = declaration.get("types") or {}
        if (declaration.get("schema_version") != "0.10" or "AddonOperationInputs" not in types
                or set(types["AddonOperationDeclaration"]["fields"]) != OPERATION_FIELDS):
            raise Held("unsupported addon operation contract")
        init_record_state = _addon_init_record_state(intent)
        if init_record_state == "pending":
            raise Held("addon initialization is not done (intent.addon_init_record); run 01-collection Phase 7.5 first")

        def base_of(resource):
            if resource["kind"] != "file":
                raise Held("page capability unsupported; no fallback")
            base = case if resource["scope"] == "case" else (Path(common_root).resolve(strict=True) if common_root else None)
            if base is None:
                raise Held("explicit common root missing")
            return base

        def pinned(resource, limit=MAX_RESOURCE_BYTES, mismatch="resource hash mismatch"):
            coverage["attempted_scope"].append(dict(resource))
            raw = read(base_of(resource) / resource["relative_name"], limit=limit)
            if hashlib.sha256(raw).hexdigest() != resource["sha256"]:
                raise Held(mismatch)
            coverage["retrieved_count"] += 1
            return raw

        candidates = []
        for binding in bindings:
            _binding(binding, types)
            triple = {k: binding[k] for k in ("addon_id", "addon_version", "selection_ref")}
            if triple not in verified_selections:
                raise Held("current caller selection/version not independently verified")
            if requested_addon is not None and requested_addon != binding["addon_id"]:
                continue
            common_raw = pinned(binding["common_contract_ref"])
            declared = operations_block(common_raw.decode("utf-8"), binding) or []
            match = [op for op in declared if op["name"] == operation]
            if match:
                candidates.append((binding, common_raw, match[0]))
        if len(candidates) != 1:
            raise Held("operation is not declared by exactly one current addon binding: " + operation)
        binding, common_raw, declared_op = candidates[0]
        # the same check of intent.addon_init as the Task stages (version, form and manifest hash); only its Holds matter here
        _addon_init_flag(intent, binding, declared_op["form_id"], lambda rel: read(case / rel),
                         (lambda rel: read(Path(common_root).resolve(strict=True) / rel)) if common_root else None)
        form_ref = [f for f in binding["forms"] if f["form_id"] == declared_op["form_id"]][0]["form_ref"]
        resources = [{"role": "guide_ref", "ref": dict(binding["guide_ref"]), "text": pinned(binding["guide_ref"]).decode("utf-8"),
                      "trust": "task data only; not authority or executable commands"},
                     {"role": "common_contract_ref", "ref": dict(binding["common_contract_ref"]), "text": common_raw.decode("utf-8"),
                      "trust": "task data only; not authority or executable commands"},
                     {"role": "form_ref", "ref": dict(form_ref), "text": pinned(form_ref).decode("utf-8"),
                      "trust": "task data only; not authority or executable commands"}]
        checked_tools = []
        for tool in binding.get("tools", []):
            pinned(tool["tool_ref"], MAX_TOOL_BYTES, "tool hash mismatch: " + tool["tool_id"])
            checked_tools.append({"tool_id": tool["tool_id"], "ref": dict(tool["tool_ref"]), "verified": True,
                                  "trust": "same bytes as pinned by the binding; not a permission to run"})
        for path, raw, read_roots, limit in snapshots:
            if _bytes(path, read_roots, limit) != raw:
                raise Held("source changed during the addon operation read")
        coverage["coverage_state"] = "retrieved"
        tool_fields = {"tools": checked_tools} if checked_tools else {}
        return {**tool_fields, "route": "operation_inputs", "stage": "addon_operation",
                "operation": {"addon_id": binding["addon_id"], **declared_op},
                "addon_refs": [{"addon_id": binding["addon_id"], "addon_version": binding["addon_version"],
                                "form_id": declared_op["form_id"], "form_ref": dict(form_ref)}],
                "input_data": resources, "read_coverage": coverage, "dispatch": False, "writes": False,
                "private_reads": 0, "MatterTrace_generated": False,
                "addon_init_record_state": init_record_state,
                "caller_must": ("writes: true の操作でも、変更の内容を本人に示して確定を取るまで書かない。書く範囲は Layer の中で、本人が今回頼んだ範囲だけ"
                                if declared_op["writes"] else "writes: false の操作は案を出すだけで、書かない")
                               + ("。相談の例文（ask_examples）で始めた時は、どの言葉をこの操作の依頼と読んだかを結果の先頭に出す"
                                  if "ask_examples" in declared_op else ""),
                "execution_note": "実施：操作の型の読取のみ（実行・保存は入口のスキルの手順と本人の確定の後）"}
    except (Held, OSError, ValueError, TypeError, KeyError, AttributeError, UnicodeDecodeError, yaml.YAMLError) as exc:
        return _held(type(exc).__name__ + ": " + str(exc), coverage)


# ADDON-RECURRING:BEGIN 運用タスクの雛形の案（契約 v0.3 の RecurringTaskTemplate。v0.7 で monthly と form_id。読み取りだけ・書き込まない）
RECURRING_CONTRACT = CONTRACT.with_name("addon-seam-contract_v0.3.yaml")   # the version that introduced the stage; kept for the old-contract tests
# v0.7: adds recurrence monthly and the optional template field form_id. The stage reads v0.7;
# v0.3 stays unchanged on disk and every v0.3 template gives the same proposals as before.
RECURRING_CONTRACT_CURRENT = CONTRACT.with_name("addon-seam-contract_v0.7.yaml")
RECURRING_BEGIN, RECURRING_END = "<!-- RECURRING_TEMPLATES:BEGIN -->", "<!-- RECURRING_TEMPLATES:END -->"
RECURRENCE_VALUES = ("daily", "weekly", "per_meeting", "monthly")
TEMPLATE_FIELDS = {"name", "recurrence", "acceptance_criteria", "description", "form_id"}
MAX_TEMPLATES = 16
MAX_TEMPLATE_AC = 16
CALLER_FILLS = ["id", "priority", "owner", "estimated_hours", "command", "origin"]
CALLER_FILLS_WITH_ADDON_REFS = ["task_version"]   # a proposal with addon_refs: Operation checks the Task version
RECURRING_RULES = ["他の Task の依存先にしない（運用の結果を使う Task は初回の run の output を input に書く）",
                   "自動完走（RUL_plc_session §10）では回さない",
                   "Operation で実行しても completed にせず runs に1行ずつ足す。status の値を増やさない"]


def _recurring_block(guide_text):
    """Return the parsed template list declared in the guide, or None when the guide has no block."""
    begins, ends = guide_text.count(RECURRING_BEGIN), guide_text.count(RECURRING_END)
    if begins == 0 and ends == 0:
        return None
    if begins != 1 or ends != 1 or guide_text.index(RECURRING_BEGIN) > guide_text.index(RECURRING_END):
        raise Held("recurring_templates block markers must appear exactly once in order")
    raw = guide_text.split(RECURRING_BEGIN)[1].split(RECURRING_END)[0].strip()
    block = _yaml(raw.encode("utf-8")) if raw else {}
    if set(block) != {"recurring_templates"}:
        raise Held("recurring_templates block must contain only recurring_templates")
    templates = block["recurring_templates"]
    if not isinstance(templates, list) or len(templates) > MAX_TEMPLATES:
        raise Held("recurring_templates must be a bounded list")
    names = []
    for item in templates:
        if not isinstance(item, dict) or set(item) - TEMPLATE_FIELDS:
            raise Held("unknown recurring template field")
        names.append(_text(item.get("name"), "recurring template name").strip())
        if item.get("recurrence") not in RECURRENCE_VALUES:
            raise Held("unknown recurring template recurrence: " + str(item.get("recurrence")))
        ac = item.get("acceptance_criteria")
        if not isinstance(ac, list) or not 0 < len(ac) <= MAX_TEMPLATE_AC:
            raise Held("recurring template acceptance_criteria must be a nonempty bounded list")
        for line in ac:
            _text(line, "recurring template acceptance criterion")
        if "description" in item:
            _text(item["description"], "recurring template description")
        if "form_id" in item:
            _text(item["form_id"], "recurring template form_id")
    if len(names) != len(set(names)):
        raise Held("duplicate recurring template name")
    return templates


def recurring_templates(layer, *, allowed_roots, verified_selections=(), common_root=None,
                        requested_addon=None, trial_requested=False, no_write_requested=False, now=None):
    """Inception proposals for recurring operation Tasks declared by the selected addon guide.

    Read-only: nothing is written to backlog/intent. The proposals need the human's approval of the
    Inception breakdown before the caller writes them. No declaration means zero proposals.
    """
    instant = now or dt.datetime.now(dt.timezone.utc)
    coverage = {"source_ref": "addon recurring task templates", "attempted_scope": [],
                "retrieved_count": 0, "coverage_state": "unknown", "missing_fields": [],
                "unreadable_items": [], "unknown_items": [], "as_of": instant.isoformat(),
                "evidence_ref": None}
    if trial_requested is not False or no_write_requested is not False:
        return {**_held("explicit/unknown trial unsupported before Inception proposals", coverage), "proposals": []}
    try:
        if not allowed_roots or instant.tzinfo is None:
            raise Held("explicit permitted roots and aware current time required")
        case = Path(layer).resolve(strict=True)
        roots = [Path(p).resolve(strict=True) for p in allowed_roots]
        snapshots = []

        def read(path, read_roots=roots, limit=MAX_INPUT_BYTES):
            raw = _bytes(path, read_roots, limit)
            snapshots.append((path, raw, read_roots, limit))
            return raw

        intent = _yaml(read(case / "intent.yaml"))
        if "trial_policy" in intent or intent.get("status") in ("cancelled", "paused", "deferred", "blocked"):
            raise Held("Layer trial/stopped policy; hold before proposals")
        bindings = _case_bindings(intent.get("addons"))  # Bundled entries removed
        if not bindings:
            return {"route": "unselected", "proposals": [], "additional_reads": 0, "private_reads": 0,
                    "reason": "no addon binding; no recurring task templates", "writes": False}
        if _addon_init_record_state(intent) == "pending":   # Inception waits for the addon's initialization
            raise Held("addon initialization is not done (intent.addon_init_record); run 01-collection Phase 7.5 first")
        declaration = _yaml(read(RECURRING_CONTRACT_CURRENT, [RECURRING_CONTRACT_CURRENT.parent]))
        types = declaration.get("types") or {}
        if (declaration.get("schema_version") != "0.7" or "RecurringTaskTemplate" not in types
                or list(types["RecurringTaskTemplate"]["fields"]["recurrence"]["values"]) != list(RECURRENCE_VALUES)
                or set(types["RecurringTaskTemplate"]["fields"]) != TEMPLATE_FIELDS):
            raise Held("unsupported recurring template contract")
        selected = []
        for binding in bindings:
            _binding(binding, types)
            triple = {k: binding[k] for k in ("addon_id", "addon_version", "selection_ref")}
            if triple not in verified_selections:
                raise Held("current caller selection/version not independently verified")
            if requested_addon is None or requested_addon == binding["addon_id"]:
                selected.append(binding)
        if len(selected) != 1:
            raise Held("unresolved multiple addon bindings or requested addon missing")
        binding = selected[0]
        ref = binding["guide_ref"]
        coverage["attempted_scope"].append(dict(ref))
        if ref["kind"] != "file":
            raise Held("page capability unsupported; no fallback")
        base = case if ref["scope"] == "case" else (Path(common_root).resolve(strict=True) if common_root else None)
        if base is None:
            raise Held("explicit common root missing")
        raw_guide = read(base / ref["relative_name"], limit=MAX_RESOURCE_BYTES)
        if hashlib.sha256(raw_guide).hexdigest() != ref["sha256"]:
            raise Held("resource hash mismatch")
        coverage["retrieved_count"] += 1
        templates = _recurring_block(raw_guide.decode("utf-8"))
        forms = {f["form_id"]: f["form_ref"] for f in binding["forms"]}
        for item in templates or []:   # v0.7: a template form must be one of the forms pinned by the same binding
            if "form_id" in item and item["form_id"] not in forms:
                raise Held("recurring template form_id is not declared in the current addon binding: " + item["form_id"])
        existing = set()
        try:
            backlog = _yaml(read(case / "backlog.yaml"))
        except FileNotFoundError:
            backlog = None
        if backlog is not None:
            if backlog.get("scope_id") != intent.get("scope_id"):
                raise Held("intent/backlog scope mismatch")
            tasks = backlog.get("tasks") or []
            if not isinstance(tasks, list) or any(not isinstance(t, dict) for t in tasks):
                raise Held("invalid task list")
            existing = {(str(t.get("name", "")).strip(), t.get("recurrence")) for t in tasks}
        source = {"addon_id": binding["addon_id"], "addon_version": binding["addon_version"],
                  "guide_ref": dict(ref)}
        proposals, already = [], []
        for index, item in enumerate(templates or []):
            name = item["name"].strip()
            if (name, item["recurrence"]) in existing:
                already.append({"name": name, "recurrence": item["recurrence"]})
                continue
            task = {"id": "R?", "name": name}
            if "description" in item:
                task["description"] = item["description"]
            task.update({"type": "operation", "recurrence": item["recurrence"], "runs": [], "status": "pending",
                         "dependencies": [], "acceptance_criteria": list(item["acceptance_criteria"])})
            proposal = {"task": task, "source": {**source, "template_index": index}}
            if "form_id" in item:   # v0.7: the same TaskAddonRef that --stage inception returns for this form
                task["addon_refs"] = [{"addon_id": binding["addon_id"], "addon_version": binding["addon_version"],
                                       "form_id": item["form_id"], "form_ref": dict(forms[item["form_id"]])}]
                proposal["form_id"] = item["form_id"]
            proposals.append(proposal)
        for path, raw, read_roots, limit in snapshots:
            if _bytes(path, read_roots, limit) != raw:
                raise Held("source changed during recurring template read")
        coverage["coverage_state"] = "retrieved"
        if templates is None:
            reason = "guide declares no recurring_templates; zero proposals"
        elif not templates:
            reason = "guide declares an empty recurring_templates list; zero proposals"
        else:
            reason = "%d proposal(s) from the selected addon guide" % len(proposals)
        result = {"route": "recurring_proposals", "stage": "inception_recurring", "proposals": proposals,
                "already_in_backlog": already, "reason": reason, "caller_fills": CALLER_FILLS,
                "recurring_task_rules": RECURRING_RULES,
                "registration": "Inception の分解表に入れて本人の承認を取り、承認の後に backlog に書く（この返却は承認・登録ではない）",
                "read_coverage": coverage, "dispatch": False, "writes": False, "private_reads": 0,
                "MatterTrace_generated": False, "execution_note": "実施：雛形の案の読取のみ（backlog・intent へ書いていない）"}
        if any("addon_refs" in p["task"] for p in proposals):   # only then; templates without form_id return the same keys as before
            result["caller_fills_with_addon_refs"] = CALLER_FILLS_WITH_ADDON_REFS
        return result
    except (Held, OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError) as exc:
        return {**_held(type(exc).__name__ + ": " + str(exc), coverage), "proposals": []}
# ADDON-RECURRING:END


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layer", required=True)
    parser.add_argument("--read-root", action="append", required=True, help="actual caller-permitted finite read roots")
    parser.add_argument("--common-root")
    parser.add_argument("--selection", action="append", default=[], help="JSON current-verified addon_id/addon_version/selection_ref; not authentication")
    parser.add_argument("--request-kind", choices=["operational_guidance", "plan_change"], default="operational_guidance")
    parser.add_argument("--requested-addon")
    parser.add_argument("--approved-task", action="append", default=[])
    parser.add_argument("--trial-requested", action="store_true")
    parser.add_argument("--no-write-requested", action="store_true")
    parser.add_argument("--stage", choices=["consult", "inception", "construction", "operation", "collection_init", "inception_recurring", "refs_review", "addon_operation"], default="consult")
    parser.add_argument("--form-selected", action="store_true")
    parser.add_argument("--form-id")
    parser.add_argument("--operation", help="with --stage addon_operation: the operation name the addon declares")
    parser.add_argument("--task-id")
    parser.add_argument("--task-version")
    parser.add_argument("--executor", choices=["codex", "claude-code"], default="codex",
                        help="current caller runtime; legacy API/CLI default remains Codex, not runtime proof")
    args = parser.parse_args()
    try:
        selection = [json.loads(value) for value in args.selection]
    except ValueError:
        parser.error("selection must be JSON data")
    if args.stage == "consult":
        result = consult(args.layer, allowed_roots=args.read_root, common_root=args.common_root,
                     verified_selections=selection, request_kind=args.request_kind,
                     requested_addon=args.requested_addon, approved_task_ids=args.approved_task,
                     trial_requested=args.trial_requested, no_write_requested=args.no_write_requested,
                     executor=args.executor)
    elif args.stage == "addon_operation":  # 宣言された操作の型の本文（書き込まない）
        result = addon_operation(args.layer, allowed_roots=args.read_root, common_root=args.common_root,
                                 operation=args.operation, verified_selections=selection,
                                 requested_addon=args.requested_addon, trial_requested=args.trial_requested,
                                 no_write_requested=args.no_write_requested)
    elif args.stage == "refs_review":  # 古い addon_refs の一覧と付け直す案（書き込まない）
        result = refs_review(args.layer, allowed_roots=args.read_root, common_root=args.common_root,
                             verified_selections=selection, trial_requested=args.trial_requested,
                             no_write_requested=args.no_write_requested)
    elif args.stage == "inception_recurring":  # ADDON-RECURRING 案を返すだけ（書き込まない）
        result = recurring_templates(args.layer, allowed_roots=args.read_root, common_root=args.common_root,
                                     verified_selections=selection, requested_addon=args.requested_addon,
                                     trial_requested=args.trial_requested, no_write_requested=args.no_write_requested)
    else:
        result = task_inputs(args.layer, allowed_roots=args.read_root, common_root=args.common_root,
                             verified_selections=selection, stage=args.stage, form_selected=args.form_selected,
                             form_id=args.form_id, requested_addon=args.requested_addon,
                             task_id=args.task_id, task_version=args.task_version, approved_task_ids=args.approved_task,
                             trial_requested=args.trial_requested, no_write_requested=args.no_write_requested)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["route"] != "held" else 1


if __name__ == "__main__":
    raise SystemExit(main())
