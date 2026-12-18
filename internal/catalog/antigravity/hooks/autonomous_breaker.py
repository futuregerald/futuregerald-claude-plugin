#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from breaker_rules import (
    is_authorized,
    classify_swarm_steps,
    read_ranges_overlap,
    read_coverage,
    is_re_read,
    normalize_command,
    is_test_runner,
    is_code_file,
    decode_json_strings,
    rule_mode,
    probe_target_path,
    append_breaker_log,
    extract_conversation_id,
    compaction_step_indices,
    context_estimate_tokens,
    load_baton_state,
    save_baton_state,
)

STRIP_KEYS = {"toolAction", "toolSummary", "WaitMsBeforeAsync", "Description", "Instruction", "IsDaemon"}

def _normalize_tool_path(raw_path: str) -> str:
    if not isinstance(raw_path, str):
        return ""
    s = raw_path.strip().replace("\\", "/")
    if not s:
        return ""
    m_drive = re.match(r"^([a-zA-Z]:)(/.*)?$", s)
    if m_drive:
        drive = m_drive.group(1)
        rest = (m_drive.group(2) or "").lstrip("/")
        if not rest:
            return ""
        norm_rest = posixpath.normpath(rest)
        if norm_rest in ("", ".", "..") or norm_rest.startswith("../"):
            return ""
        norm = f"{drive}/{norm_rest}"
        if re.match(r"^[a-zA-Z]:/\.\.(?:/|$)", norm):
            return ""
        return norm
    if re.match(r"^[a-zA-Z]:", s):
        return ""
    if s.startswith("/"):
        rest = s.lstrip("/")
        if not rest:
            return ""
        norm_rest = posixpath.normpath(rest)
        if norm_rest in ("", ".", "..") or norm_rest.startswith("../"):
            return ""
        return f"/{norm_rest}"
    norm = posixpath.normpath(s)
    if norm in ("", ".", "..") or norm.startswith("../"):
        return ""
    return norm

def _parse_env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    s = raw.strip()
    if not s:
        return default
    try:
        return int(s)
    except (ValueError, TypeError):
        return default

def _has_dotdot_segment(raw_path: str) -> bool:
    if not isinstance(raw_path, str):
        return True
    s = raw_path.strip()
    if not s:
        return True
    return ".." in re.split(r"[\\/]+", s)

def _is_safe_leaf_md_path(raw_path: str) -> tuple[bool, str, str]:
    if not isinstance(raw_path, str) or _has_dotdot_segment(raw_path):
        return False, "", ""
    norm = _normalize_tool_path(raw_path)
    if not norm:
        return False, "", ""
    low = norm.lower()
    if not low.endswith(".md"):
        return False, "", ""
    s = raw_path.strip()
    if os.name != "nt" and re.match(r"^[a-zA-Z]:[\\/]", s):
        return True, low, ""
    expanded = os.path.expanduser(s)
    if os.path.islink(expanded):
        return False, "", ""
    try:
        resolved = Path(expanded).resolve(strict=False)
    except OSError:
        return False, "", ""
    if resolved.suffix.lower() != ".md":
        return False, "", ""
    return True, low, expanded

def _is_contained_in_dir(real_target: str, expected_dir: str) -> bool:
    try:
        norm_target = os.path.normpath(real_target)
        norm_dir = os.path.normpath(expected_dir)
        return os.path.commonpath([norm_target, norm_dir]) == norm_dir and norm_target != norm_dir
    except ValueError:
        return False

def _trusted_symlink_roots() -> list[str]:
    roots = [
        os.path.abspath(os.getcwd()),
        os.path.abspath(os.path.expanduser("~")),
        os.path.abspath(tempfile.gettempdir()),
        "/tmp",
        "/private/tmp",
        "/var",
        "/private/var",
    ]
    uniq = []
    for r in roots:
        norm_r = os.path.normpath(r)
        if norm_r not in uniq:
            uniq.append(norm_r)
    return uniq

def _has_symlink_below_root(abs_path: str, stop_root: str) -> bool:
    cur = os.path.normpath(abs_path)
    stop = os.path.normpath(stop_root)
    while True:
        if cur == stop:
            return False
        if os.path.islink(cur):
            return True
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent

def _has_symlink_component(expanded: str, extra_roots: tuple[str, ...] = ()) -> bool:
    if not expanded:
        return False
    abs_path = os.path.abspath(expanded)
    roots = _trusted_symlink_roots()
    for er in extra_roots:
        if er:
            norm_er = os.path.normpath(os.path.abspath(er))
            if norm_er not in roots:
                roots.append(norm_er)
    best_root = None
    for r in roots:
        try:
            if os.path.commonpath([abs_path, r]) == r:
                if best_root is None or len(r) > len(best_root):
                    best_root = r
        except ValueError:
            continue
    if best_root is None:
        best_root = os.path.sep
    return _has_symlink_below_root(abs_path, best_root)

def _is_active_context_md_path(raw_path: str) -> bool:
    ok, low, expanded = _is_safe_leaf_md_path(raw_path)
    if not ok:
        return False
    if not (low == "active_context.md" or low.endswith("/active_context.md") or low.endswith("-active_context.md")):
        return False
    p = re.sub(r"^[a-z]:/", "/", low)
    if p.startswith("~/"):
        p = "/" + p
    if "/.gemini/antigravity/brain/" in p or "/.gemini/handoffs/" in p:
        return _is_temp_or_brain_md_path(raw_path)
    if expanded:
        if _has_symlink_component(expanded):
            return False
        abs_exp = os.path.abspath(expanded)
        if not _is_contained_in_dir(os.path.realpath(abs_exp), os.path.realpath(os.path.dirname(abs_exp))):
            return False
    return True

def _is_temp_or_brain_md_path(raw_path: str) -> bool:
    ok, low, expanded = _is_safe_leaf_md_path(raw_path)
    if not ok:
        return False
    p = re.sub(r"^[a-z]:/", "/", low)
    if p.startswith("~/"):
        p = "/" + p
    if not p.startswith("/"):
        return False
    if "/.gemini/antigravity/brain/" in p or "/.gemini/handoffs/" in p:
        if not expanded:
            return True
        home_gemini = os.path.abspath(os.path.expanduser("~/.gemini"))
        real_gemini = os.path.realpath(home_gemini)
        real_target = os.path.realpath(expanded)
        expected_dir = (
            os.path.join(real_gemini, "antigravity", "brain")
            if "/.gemini/antigravity/brain/" in p
            else os.path.join(real_gemini, "handoffs")
        )
        if not _is_contained_in_dir(real_target, expected_dir):
            return False
        if _has_symlink_below_root(os.path.abspath(expanded), home_gemini):
            return False
        return True
    sys_tmp_raw = tempfile.gettempdir()
    sys_tmp_norm = _normalize_tool_path(sys_tmp_raw)
    sys_tmp_p = re.sub(r"^[a-z]:/", "/", sys_tmp_norm.lower()).rstrip("/") if sys_tmp_norm else ""
    sys_tmp_base = sys_tmp_p[len("/private"):] if sys_tmp_p.startswith("/private/") else sys_tmp_p
    matched_temp = False
    if p.startswith(("/tmp/", "/private/tmp/", "/temp/")):
        matched_temp = True
    elif bool(sys_tmp_base) and sys_tmp_base != "/" and (
        p.startswith(sys_tmp_base + "/") or p.startswith("/private" + sys_tmp_base + "/")
    ):
        matched_temp = True
    elif (not expanded or os.name == "nt") and "/appdata/local/temp/" in p:
        matched_temp = True
    if not matched_temp:
        return False
    if expanded:
        if _has_symlink_component(expanded):
            return False
        real_target = os.path.realpath(expanded)
        resolved_p = Path(real_target).as_posix().lower()
        resolved_sys_tmp = os.path.realpath(sys_tmp_raw)
        in_resolved_temp = (
            _is_contained_in_dir(real_target, os.path.realpath("/tmp"))
            or _is_contained_in_dir(real_target, "/tmp")
            or _is_contained_in_dir(real_target, "/private/tmp")
            or _is_contained_in_dir(real_target, "/temp")
            or _is_contained_in_dir(real_target, resolved_sys_tmp)
            or (bool(sys_tmp_base) and sys_tmp_base != "/" and (
                resolved_p.startswith(sys_tmp_base + "/") or resolved_p.startswith("/private" + sys_tmp_base + "/")
            ))
            or (os.name == "nt" and "/appdata/local/temp/" in resolved_p)
        )
        if not in_resolved_temp:
            return False
    return True

def _is_h2_handoff_path(raw_path: str) -> bool:
    if _is_temp_or_brain_md_path(raw_path):
        return True
    ok, low, expanded = _is_safe_leaf_md_path(raw_path)
    if not ok:
        return False
    p = re.sub(r"^[a-z]:/", "/", low)
    if p.startswith("~/"):
        p = "/" + p
    if expanded:
        if p.startswith(("/tmp/", "/private/tmp/", "/temp/")) or "/.gemini/antigravity/brain/" in p or "/.gemini/handoffs/" in p:
            return False
        if _has_symlink_component(expanded):
            return False
    if "handoff" in low:
        return True
    if "/brain/" in low:
        return True
    return False

def _is_subagent_unlock_md_path(raw_path: str) -> bool:
    ok, low, _ = _is_safe_leaf_md_path(raw_path)
    if not ok:
        return False
    if re.search(r"(^|/)docs/plans/[^/]+\.md$", low):
        return False
    if _is_temp_or_brain_md_path(raw_path):
        return True
    if _is_active_context_md_path(raw_path):
        return True
    return False

def _is_subagent_wrapup_md_path(raw_path: str) -> bool:
    ok, low, expanded = _is_safe_leaf_md_path(raw_path)
    if not ok:
        return False
    if re.search(r"(^|/)docs/plans/[^/]+\.md$", low):
        if expanded:
            if _has_symlink_component(expanded):
                return False
            abs_exp = os.path.abspath(expanded)
            plans_dir = os.path.dirname(abs_exp)
            docs_dir = os.path.dirname(plans_dir)
            parent_root = os.path.dirname(docs_dir)
            expected_plans = os.path.join(os.path.realpath(parent_root), "docs", "plans")
            if not _is_contained_in_dir(os.path.realpath(abs_exp), expected_plans):
                return False
        return True
    if _is_h2_handoff_path(raw_path):
        return True
    if posixpath.basename(low) == "plan.md":
        if expanded:
            if _has_symlink_component(expanded):
                return False
            abs_exp = os.path.abspath(expanded)
            if not _is_contained_in_dir(os.path.realpath(abs_exp), os.path.realpath(os.path.dirname(abs_exp))):
                return False
        return True
    return False

def _extract_tool_paths(tool_args: dict) -> list[str]:
    if not isinstance(tool_args, dict):
        return []
    decoded = decode_json_strings(tool_args)
    if not isinstance(decoded, dict):
        return []
    return [str(decoded[k]) for k in ("Path", "TargetFile", "AbsolutePath") if k in decoded and decoded[k] is not None]

def _all_tool_paths_match(tool_args: dict, predicate) -> bool:
    paths = _extract_tool_paths(tool_args)
    return bool(paths) and all(predicate(p) for p in paths)

def deny(name, s_idx, r):
    sys.stdout.write(json.dumps({"decision": "deny", "reason": r}))
    sys.exit(0)

def check_and_handle_trigger(rule, target, reason, tool_name, step_idx, conv_id, is_subagent, collector=None, stop_on_enforce=True):
    mode = rule_mode(rule)
    if mode == "off":
        return False
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "conversation_id": conv_id,
        "is_subagent": is_subagent,
        "rule": rule,
        "target": target,
        "mode": mode,
    }
    append_breaker_log(entry)
    if collector is not None:
        collector.append({
            "rule": rule,
            "target": target,
            "reason": reason,
            "mode": mode,
        })
    if stop_on_enforce and mode == "enforce":
        deny(tool_name, step_idx, reason)
    return True

def canonicalize_call(name, args):
    decoded_top = decode_json_strings(args)
    if not isinstance(decoded_top, dict):
        decoded_top = {}
    decoded = {k: v for k, v in decoded_top.items() if k not in STRIP_KEYS}
    canon_name = name
    canon_args = {}
    if canon_name in ("read_file", "view_file"):
        canon_name = "READ_FILE"
        if "AbsolutePath" in decoded:
            canon_args["Path"] = decoded["AbsolutePath"]
        elif "Path" in decoded:
            canon_args["Path"] = decoded["Path"]
        if "StartLine" in decoded and decoded["StartLine"] is not None:
            try:
                canon_args["StartLine"] = int(decoded["StartLine"])
            except Exception:
                pass
        if "EndLine" in decoded and decoded["EndLine"] is not None:
            try:
                canon_args["EndLine"] = int(decoded["EndLine"])
            except Exception:
                pass
        if "ByteOffset" in decoded and decoded["ByteOffset"] is not None:
            try:
                canon_args["ByteOffset"] = int(decoded["ByteOffset"])
            except Exception:
                pass
    elif canon_name in ("edit_file", "replace_file_content"):
        canon_name = "EDIT_FILE"
        if "TargetFile" in decoded:
            canon_args["Path"] = decoded["TargetFile"]
        elif "Path" in decoded:
            canon_args["Path"] = decoded["Path"]
        elif "AbsolutePath" in decoded:
            canon_args["Path"] = decoded["AbsolutePath"]
        for k, v in sorted(decoded.items()):
            if k not in ("TargetFile", "Path", "AbsolutePath"):
                canon_args[k] = v
    elif canon_name in ("write_file", "write_to_file"):
        canon_name = "WRITE_FILE"
        if "TargetFile" in decoded:
            canon_args["Path"] = decoded["TargetFile"]
        elif "Path" in decoded:
            canon_args["Path"] = decoded["Path"]
        elif "AbsolutePath" in decoded:
            canon_args["Path"] = decoded["AbsolutePath"]
        for k, v in sorted(decoded.items()):
            if k not in ("TargetFile", "Path", "AbsolutePath"):
                canon_args[k] = v
    elif canon_name == "run_command":
        canon_name = "run_command"
        if "CommandLine" in decoded:
            cmd = decoded["CommandLine"]
            if isinstance(cmd, str):
                canon_args["CommandLine"] = cmd.strip()
            else:
                canon_args["CommandLine"] = cmd
        for k, v in sorted(decoded.items()):
            if k != "CommandLine":
                canon_args[k] = v
    elif canon_name == "call_mcp_tool":
        canon_name = "call_mcp_tool"
        canon_args = decoded
    else:
        canon_args = decoded
    return canon_name, canon_args

def effective_tool_calls(step, is_last_planner_step, step_idx, in_c_name, in_c_args):
    t_calls = step.get("tool_calls") or []
    if not is_last_planner_step or not t_calls:
        return t_calls
    s_idx_val = step.get("step_index")
    if isinstance(s_idx_val, int) and s_idx_val < step_idx <= s_idx_val + len(t_calls):
        inflight_pos = step_idx - s_idx_val - 1
        cand = t_calls[inflight_pos]
        cand_name, cand_args = canonicalize_call(cand.get("name", ""), cand.get("args") or {})
        if cand_name == in_c_name and cand_args == in_c_args:
            return t_calls[:inflight_pos]
    if isinstance(s_idx_val, int) and step_idx == s_idx_val:
        if len(t_calls) > 0:
            cand = t_calls[-1]
            cand_name, cand_args = canonicalize_call(cand.get("name", ""), cand.get("args") or {})
            if cand_name == in_c_name and cand_args == in_c_args:
                return t_calls[:-1]
    return t_calls

BUILTIN_SUBAGENT_TYPES = ("browser", "image-generator")
DEPRECATED_MEDIUM_MODELS = ("gemini-helium-medium", "gemini-4-neon-medium", "gemini-neon-medium")
RE_REVIEWER_ROLE = re.compile(r"^(plan|code|sec|sql|editor)-rev(-[a-z0-9_-]+)?$")
RE_MONITOR_ROLE = re.compile(r"^monitor(-\d+)?$")
RE_IMPL_ROLE = re.compile(r"^impl(-[a-z0-9_-]+)?$")
REVIEWER_ALLOWED_MODELS = frozenset({"gemini-4-neon-xhigh", "claude-opus-5-5-high"})
MONITOR_ALLOWED_MODELS = frozenset({"gemini-helium-low"})
IMPL_ALLOWED_MODELS = frozenset({"gemini-4-neon-high", "gemini-helium-xhigh"})

def _normalize_model_token(val: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", val.strip().lower()).strip("-")

def _contains_flash_model(val) -> bool:
    if isinstance(val, str):
        return "flash" in val.strip().lower()
    if isinstance(val, list):
        return any(_contains_flash_model(item) for item in val)
    if isinstance(val, dict):
        return any(_contains_flash_model(item) for item in val.values())
    return False

def _contains_hydrogen_model(val) -> bool:
    if isinstance(val, str):
        return "hydrogen" in val.strip().lower()
    if isinstance(val, list):
        return any(_contains_hydrogen_model(item) for item in val)
    if isinstance(val, dict):
        return any(_contains_hydrogen_model(item) for item in val.values())
    return False

def _contains_invalid_helium_id(val) -> bool:
    if isinstance(val, str):
        return "gemini-4-helium" in _normalize_model_token(val)
    if isinstance(val, list):
        return any(_contains_invalid_helium_id(item) for item in val)
    if isinstance(val, dict):
        return any(_contains_invalid_helium_id(item) for item in val.values())
    return False

def _contains_deprecated_medium_model(val) -> bool:
    if isinstance(val, str):
        norm = _normalize_model_token(val)
        return any(m in norm for m in DEPRECATED_MEDIUM_MODELS)
    if isinstance(val, list):
        return any(_contains_deprecated_medium_model(item) for item in val)
    if isinstance(val, dict):
        return any(_contains_deprecated_medium_model(item) for item in val.values())
    return False

def _all_models_in_allowlist(raw_model_vals, allowlist) -> bool:
    if not raw_model_vals:
        return False
    for v in raw_model_vals:
        if not isinstance(v, str):
            return False
        if v.strip().lower() not in allowlist:
            return False
    return True

def _is_allowed_builtin_model(val) -> bool:
    if val is None:
        return True
    if isinstance(val, str):
        return val.strip().lower() in ("", "inherit")
    return False

def _normalized_swarm_actions(args) -> list[str]:
    if not isinstance(args, dict):
        return []
    return [
        v.strip().lower()
        for k, v in args.items()
        if str(k).strip().lower() == "action" and isinstance(v, str) and v.strip()
    ]

def _normalized_swarm_names(args) -> list[str]:
    if not isinstance(args, dict):
        return []
    return [
        v.strip().lower()
        for k, v in args.items()
        if str(k).strip().lower() == "name" and isinstance(v, str) and v.strip()
    ]

def _is_swarm_cleanup_action(args) -> bool:
    if not isinstance(args, dict):
        return False
    raw_vals = [v for k, v in args.items() if str(k).strip().lower() == "action"]
    if not raw_vals:
        return False
    return all(isinstance(v, str) and v.strip().lower() in ("status", "kill") for v in raw_vals)

def _check_swarm_only_policy(tool_name, tool_args, step_idx, conv_id, collector=None, stop_on_enforce=True):
    if tool_name not in ("invoke_subagent", "swarm"):
        return
    decoded_args = decode_json_strings(tool_args)
    if not isinstance(decoded_args, dict):
        decoded_args = {}
    if tool_name == "invoke_subagent":
        raw_type_vals = [
            v for k, v in decoded_args.items()
            if str(k).strip().lower() in ("typename", "type_name")
        ]
        raw_model_vals = [
            v for k, v in decoded_args.items()
            if str(k).strip().lower() == "model"
        ]
        if not raw_type_vals or any(not isinstance(v, str) or not v.strip() for v in raw_type_vals):
            reason = (
                "CIRCUIT BREAKER (Swarm-Only Policy): invoke_subagent requires a valid built-in TypeName "
                "('browser' or 'image-generator'). Use swarm{action: \"add\", name: \"<role>\", "
                "model: \"gemini-helium-low\" | \"gemini-helium-high\" | \"gemini-helium-xhigh\" | \"gemini-4-neon-*\", "
                "workspace: \"inherit\" | \"share\", brief: \"...\"} for all other agents (Flash and legacy Hydrogen are forbidden)."
            )
            check_and_handle_trigger(
                "SWARM_ONLY",
                "invoke_subagent:missing_type_name",
                reason,
                tool_name,
                step_idx,
                conv_id,
                False,
                collector=collector,
                stop_on_enforce=stop_on_enforce,
            )
            return
        type_vals = [v.strip().lower() for v in raw_type_vals]
        non_builtin = [t for t in type_vals if t not in BUILTIN_SUBAGENT_TYPES]
        if non_builtin:
            reason = (
                f"CIRCUIT BREAKER (Swarm-Only Policy): invoke_subagent(TypeName=\"{non_builtin[0]}\") is blocked in Antigravity. "
                "Use swarm{action: \"add\", name: \"<role>\", model: \"gemini-helium-low\" | \"gemini-helium-high\" | "
                "\"gemini-helium-xhigh\" | \"gemini-4-neon-high\" | \"gemini-4-neon-xhigh\", workspace: \"inherit\" | \"share\", "
                "brief: \"...\"} instead (only built-in 'browser' and 'image-generator' may use invoke_subagent, and never with Flash or legacy Hydrogen)."
            )
            check_and_handle_trigger(
                "SWARM_ONLY",
                f"invoke_subagent:{non_builtin[0]}",
                reason,
                tool_name,
                step_idx,
                conv_id,
                False,
                collector=collector,
                stop_on_enforce=stop_on_enforce,
            )
            return
        disallowed_models = [v for v in raw_model_vals if not _is_allowed_builtin_model(v)]
        if disallowed_models:
            has_flash = any(_contains_flash_model(v) for v in disallowed_models)
            has_hydrogen = any(_contains_hydrogen_model(v) for v in disallowed_models)
            has_invalid_helium = any(_contains_invalid_helium_id(v) for v in disallowed_models)
            has_deprecated_medium = any(_contains_deprecated_medium_model(v) for v in disallowed_models)
            if has_flash:
                reason = (
                    f"CIRCUIT BREAKER (Swarm-Only Policy): Flash and legacy Hydrogen models are forbidden in Antigravity. "
                    f"For built-in invoke_subagent(TypeName=\"{type_vals[0]}\"), omit Model or pass Model=\"inherit\" "
                    "(never \"flash\", \"flash_lite\", or \"hydrogen\"). For all other agents, use swarm with "
                    "\"gemini-helium-low\", \"gemini-helium-high\", \"gemini-helium-xhigh\", or \"gemini-4-neon-*\"."
                )
                target = f"invoke_subagent:{type_vals[0]}:flash"
            elif has_hydrogen:
                reason = (
                    f"CIRCUIT BREAKER (Swarm-Only Policy): Legacy Hydrogen and Flash models are forbidden in Antigravity. "
                    f"For built-in invoke_subagent(TypeName=\"{type_vals[0]}\"), omit Model or pass Model=\"inherit\" "
                    "(never \"hydrogen\" or \"flash\"). For all other agents, use swarm with "
                    "\"gemini-helium-low\", \"gemini-helium-high\", \"gemini-helium-xhigh\", or \"gemini-4-neon-*\"."
                )
                target = f"invoke_subagent:{type_vals[0]}:hydrogen"
            elif has_invalid_helium:
                reason = (
                    f"CIRCUIT BREAKER (Swarm-Only Policy): Invalid Helium model ID (exact Helium IDs have NO \"-4-\" prefix). "
                    f"For built-in invoke_subagent(TypeName=\"{type_vals[0]}\"), omit Model or pass Model=\"inherit\". "
                    "For swarm agents, use \"gemini-helium-low\", \"gemini-helium-high\", or \"gemini-helium-xhigh\"."
                )
                target = f"invoke_subagent:{type_vals[0]}:invalid_helium_id"
            elif has_deprecated_medium:
                reason = (
                    f"CIRCUIT BREAKER (Swarm-Only Policy): Deprecated middle-tier models (\"gemini-helium-medium\" and \"gemini-4-neon-medium\") are disabled in Antigravity. "
                    f"For built-in invoke_subagent(TypeName=\"{type_vals[0]}\"), omit Model or pass Model=\"inherit\". "
                    "For swarm agents, use \"gemini-helium-high\" (Q&A/ops/docs), \"gemini-helium-xhigh\" (clear coding), or \"gemini-4-neon-high\" (complex/auth coding)."
                )
                target = f"invoke_subagent:{type_vals[0]}:deprecated_medium"
            else:
                reason = (
                    f"CIRCUIT BREAKER (Swarm-Only Policy): Explicit Model override is forbidden for built-in "
                    f"invoke_subagent(TypeName=\"{type_vals[0]}\"). Omit Model or pass Model=\"inherit\" "
                    "(never \"pro\", \"flash\", \"flash_lite\", \"hydrogen\", or non-string values). For all other agents, "
                    "use swarm with \"gemini-helium-low\", \"gemini-helium-high\", \"gemini-helium-xhigh\", or \"gemini-4-neon-*\"."
                )
                target = f"invoke_subagent:{type_vals[0]}:model"
            check_and_handle_trigger(
                "SWARM_ONLY",
                target,
                reason,
                tool_name,
                step_idx,
                conv_id,
                False,
                collector=collector,
                stop_on_enforce=stop_on_enforce,
            )
            return
    elif tool_name == "swarm":
        action_vals = _normalized_swarm_actions(decoded_args)
        raw_model_vals = [
            v for k, v in decoded_args.items()
            if str(k).strip().lower() == "model"
        ]
        matched_action = next(
            (a for a in action_vals if a in ("add", "model")),
            action_vals[0] if action_vals else "unknown",
        )
        if any(_contains_flash_model(v) for v in raw_model_vals):
            reason = (
                "CIRCUIT BREAKER (Swarm-Only Policy): Flash and legacy Hydrogen models are forbidden in Antigravity swarm workers. "
                "Use Gemini Helium (\"gemini-helium-low\", \"gemini-helium-high\", or \"gemini-helium-xhigh\") "
                "or \"gemini-4-neon-*\" instead."
            )
            check_and_handle_trigger(
                "SWARM_ONLY",
                f"swarm:{matched_action}:flash",
                reason,
                tool_name,
                step_idx,
                conv_id,
                False,
                collector=collector,
                stop_on_enforce=stop_on_enforce,
            )
            return
        if any(_contains_hydrogen_model(v) for v in raw_model_vals):
            reason = (
                "CIRCUIT BREAKER (Swarm-Only Policy): Legacy Hydrogen and Flash models are forbidden in Antigravity swarm workers. "
                "Use Gemini Helium (\"gemini-helium-low\", \"gemini-helium-high\", or \"gemini-helium-xhigh\") "
                "or \"gemini-4-neon-*\" instead."
            )
            check_and_handle_trigger(
                "SWARM_ONLY",
                f"swarm:{matched_action}:hydrogen",
                reason,
                tool_name,
                step_idx,
                conv_id,
                False,
                collector=collector,
                stop_on_enforce=stop_on_enforce,
            )
            return
        if any(_contains_invalid_helium_id(v) for v in raw_model_vals):
            reason = (
                "CIRCUIT BREAKER (Swarm-Only Policy): Invalid Helium model ID (exact Helium IDs have NO \"-4-\" prefix). "
                "Use \"gemini-helium-low\", \"gemini-helium-high\", or \"gemini-helium-xhigh\" instead."
            )
            check_and_handle_trigger(
                "SWARM_ONLY",
                f"swarm:{matched_action}:invalid_helium_id",
                reason,
                tool_name,
                step_idx,
                conv_id,
                False,
                collector=collector,
                stop_on_enforce=stop_on_enforce,
            )
            return
        if any(_contains_deprecated_medium_model(v) for v in raw_model_vals):
            reason = (
                "CIRCUIT BREAKER (Swarm-Only Policy): Deprecated middle-tier models (\"gemini-helium-medium\" and \"gemini-4-neon-medium\") are disabled in Antigravity. "
                "Use \"gemini-helium-high\" (Q&A/ops/docs), \"gemini-helium-xhigh\" (clear coding), or \"gemini-4-neon-high\" (complex/auth coding) instead."
            )
            check_and_handle_trigger(
                "SWARM_ONLY",
                f"swarm:{matched_action}:deprecated_medium",
                reason,
                tool_name,
                step_idx,
                conv_id,
                False,
                collector=collector,
                stop_on_enforce=stop_on_enforce,
            )
            return
        if matched_action not in ("add", "model"):
            return
        for worker_name in _normalized_swarm_names(decoded_args):
            if RE_REVIEWER_ROLE.match(worker_name):
                if not _all_models_in_allowlist(raw_model_vals, REVIEWER_ALLOWED_MODELS):
                    reason = (
                        f"CIRCUIT BREAKER (Swarm-Only Policy): Adversarial reviewer worker \"{worker_name}\" must use "
                        "\"gemini-4-neon-xhigh\" (or opt-in \"claude-opus-5-5-high\" only when explicitly requested by the user)."
                    )
                    check_and_handle_trigger(
                        "SWARM_ONLY",
                        f"swarm:{matched_action}:role_reviewer",
                        reason,
                        tool_name,
                        step_idx,
                        conv_id,
                        False,
                        collector=collector,
                        stop_on_enforce=stop_on_enforce,
                    )
                    return
            elif RE_MONITOR_ROLE.match(worker_name):
                if not _all_models_in_allowlist(raw_model_vals, MONITOR_ALLOWED_MODELS):
                    reason = (
                        f"CIRCUIT BREAKER (Swarm-Only Policy): Stall monitor worker \"{worker_name}\" must use "
                        "\"gemini-helium-low\"."
                    )
                    check_and_handle_trigger(
                        "SWARM_ONLY",
                        f"swarm:{matched_action}:role_monitor",
                        reason,
                        tool_name,
                        step_idx,
                        conv_id,
                        False,
                        collector=collector,
                        stop_on_enforce=stop_on_enforce,
                    )
                    return
            elif RE_IMPL_ROLE.match(worker_name):
                if not _all_models_in_allowlist(raw_model_vals, IMPL_ALLOWED_MODELS):
                    reason = (
                        f"CIRCUIT BREAKER (Swarm-Only Policy): Implementer worker \"{worker_name}\" must use "
                        "\"gemini-4-neon-high\" (complex/ambiguous/auth/security/concurrency) or \"gemini-helium-xhigh\" "
                        "(clear, unambiguous non-security coding) — never \"gemini-helium-high\", \"gemini-helium-low\", or omitted model."
                    )
                    check_and_handle_trigger(
                        "SWARM_ONLY",
                        f"swarm:{matched_action}:role_impl",
                        reason,
                        tool_name,
                        step_idx,
                        conv_id,
                        False,
                        collector=collector,
                        stop_on_enforce=stop_on_enforce,
                    )
                    return

def _run_breaker(payload, stop_on_enforce=True, collector=None):
    passthrough_out = os.environ.get("BREAKER_PASSTHROUGH_OUT", "")
    if os.environ.get("BREAKER_DISABLED") == "1":
        if stop_on_enforce:
            if passthrough_out:
                sys.stdout.write(passthrough_out)
            sys.exit(0)
        return collector or []
    if not isinstance(payload, dict):
        if stop_on_enforce:
            if passthrough_out:
                sys.stdout.write(passthrough_out)
            sys.exit(0)
        return collector or []

    step_idx = payload.get("stepIdx", 0)
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        tool_call = {}
    tool_name = tool_call.get("name", "")
    tool_args = decode_json_strings(tool_call.get("args"))
    if not isinstance(tool_args, dict):
        tool_args = {}
    conv_id = extract_conversation_id(payload)
    state_dir = os.environ.get("BREAKER_STATE_DIR", "~/.gemini/state")

    _check_swarm_only_policy(tool_name, tool_args, step_idx, conv_id, collector=collector, stop_on_enforce=stop_on_enforce)

    t_path_str = payload.get("transcriptPath")
    if not t_path_str:
        if not conv_id:
            if stop_on_enforce:
                if passthrough_out:
                    sys.stdout.write(passthrough_out)
                sys.exit(0)
            return collector or []
        t_path = Path.home() / ".gemini" / "antigravity" / "brain" / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    else:
        t_path = Path(str(t_path_str))

    if t_path.name == "transcript_full.jsonl":
        compact_path = t_path.parent / "transcript.jsonl"
        full_path = t_path
        if compact_path.is_file():
            t_path = compact_path
    else:
        full_path = t_path.parent / "transcript_full.jsonl"

    if not t_path.is_file():
        if stop_on_enforce:
            if passthrough_out:
                sys.stdout.write(passthrough_out)
            sys.exit(0)
        return collector or []

    lines = []
    try:
        with open(t_path, "r", encoding="utf-8") as f:
            for line in f:
                line_str = line.strip()
                if line_str:
                    lines.append(line_str)
    except Exception:
        if stop_on_enforce:
            if passthrough_out:
                sys.stdout.write(passthrough_out)
            sys.exit(0)
        return collector or []

    full_lines = None
    full_lines_bytes = []
    if full_path.is_file():
        try:
            with open(full_path, "rb") as ff:
                full_lines_bytes = [len(bline) for bline in ff]
        except Exception:
            full_lines_bytes = []
    if not full_lines_bytes:
        try:
            with open(t_path, "rb") as tf:
                full_lines_bytes = [len(bline) for bline in tf]
        except Exception:
            full_lines_bytes = []

    steps = []
    for idx, l in enumerate(lines):
        try:
            step = json.loads(l)
        except Exception:
            continue
        trunc = step.get("truncated_fields") or []
        need_tools = "tool_calls" in trunc
        need_checkpoint_content = step.get("type") == "CHECKPOINT" and "content" in trunc
        if (need_tools or need_checkpoint_content) and full_path.is_file():
            if full_lines is None:
                try:
                    with open(full_path, "r", encoding="utf-8") as ff:
                        full_lines = [fl.strip() for fl in ff if fl.strip()]
                except Exception:
                    full_lines = []
            if full_lines and idx < len(full_lines):
                try:
                    full_step = json.loads(full_lines[idx])
                    if need_tools:
                        step["tool_calls"] = full_step.get("tool_calls", step.get("tool_calls", []))
                    if need_checkpoint_content:
                        step["content"] = full_step.get("content", step.get("content", ""))
                except Exception:
                    pass
        steps.append(step)

    is_subagent = (len(steps) > 0) and not any(s.get("type") == "USER_INPUT" for s in steps)
    in_c_name, in_c_args = canonicalize_call(tool_name, tool_args)

    last_global_planner_idx = -1
    for idx, s in enumerate(steps):
        if s.get("type") == "PLANNER_RESPONSE":
            last_global_planner_idx = idx
        elif s.get("type") == "USER_INPUT":
            last_global_planner_idx = -1

    if is_subagent:
        subagent_explore_count = 0
        for idx, s in enumerate(steps):
            if s.get("type") == "PLANNER_RESPONSE":
                t_calls = effective_tool_calls(s, idx == last_global_planner_idx, step_idx, in_c_name, in_c_args)
                for c in t_calls:
                    c_name, c_args = canonicalize_call(c.get("name", ""), c.get("args") or {})
                    if c_name in ("READ_FILE", "call_mcp_tool"):
                        subagent_explore_count += 1
                    elif c_name == "run_command":
                        cmd = str(c_args.get("CommandLine", ""))
                        if not is_test_runner(cmd):
                            subagent_explore_count += 1

        in_is_exploratory = (
            in_c_name in ("READ_FILE", "call_mcp_tool") or
            (in_c_name == "run_command" and not is_test_runner(str(in_c_args.get("CommandLine", ""))))
        )
        explore_max = _parse_env_int("BREAKER_SUBAGENT_EXPLORE_MAX", 0)
        if explore_max > 0 and in_is_exploratory and subagent_explore_count >= explore_max:
            target = f"{tool_name}:{subagent_explore_count}/{explore_max}"
            reason = f"CIRCUIT BREAKER (Subagent Exploration Budget Reached): You have reached the maximum exploration budget ({explore_max}) in this subagent. Stop reading files or running exploratory commands. Immediately call write_file / write_to_file to save your digest or handoff with the evidence gathered so far, then finish your turn."
            check_and_handle_trigger("EXPLORE", target, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)

        consecutive_test_failures = 0
        for idx, s in enumerate(steps):
            if s.get("type") == "PLANNER_RESPONSE":
                t_calls = effective_tool_calls(s, idx == last_global_planner_idx, step_idx, in_c_name, in_c_args)
                for c in t_calls:
                    c_name, c_args = canonicalize_call(c.get("name", ""), c.get("args") or {})
                    if c_name == "run_command":
                        cmd = str(c_args.get("CommandLine", ""))
                        if is_test_runner(cmd):
                            for next_s in steps[idx + 1:]:
                                if next_s.get("type") == "PLANNER_RESPONSE":
                                    break
                                if next_s.get("type") == "GENERIC":
                                    content = next_s.get("content", "")
                                    if "The command exited with code 0." in content:
                                        consecutive_test_failures = 0
                                        break
                                    elif re.search(r"The command exited with code [1-9]\d*\.", content):
                                        consecutive_test_failures += 1
                                        break

        strikes_max = _parse_env_int("BREAKER_TEST_STRIKES_MAX", 4)
        is_strikes_wrapup_edit = (
            in_c_name == "EDIT_FILE"
            and _all_tool_paths_match(tool_args, _is_subagent_wrapup_md_path)
        )
        if consecutive_test_failures >= strikes_max and (in_c_name in ("run_command", "EDIT_FILE")) and not is_strikes_wrapup_edit:
            target = f"{tool_name}:{consecutive_test_failures}/{strikes_max}"
            reason = "CIRCUIT BREAKER (4-Strike Test-Fix Escalation): Tests have failed 4 consecutive times in this subagent. Stop editing code or re-running tests. Immediately write your 5-section handoff (including the failing test output and diff) using write_file / write_to_file and return control to the Lead Orchestrator for root-cause escalation."
            check_and_handle_trigger("STRIKES", target, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)

        step_max = _parse_env_int("BREAKER_SUBAGENT_STEP_MAX", 0)
        if step_max > 0:
            planner_count = sum(1 for s in steps if s.get("type") == "PLANNER_RESPONSE")
            if planner_count >= step_max:
                is_handoff_write = (
                    tool_name in ("write_file", "write_to_file", "edit_file", "replace_file_content")
                    and _all_tool_paths_match(tool_args, _is_h2_handoff_path)
                )
                if tool_name not in ("send_message", "post_message", "read_board", "swarm_wait") and not is_handoff_write:
                    target = f"planner_turns:{planner_count}/{step_max}"
                    reason = f"CIRCUIT BREAKER (Subagent Step Cap): {planner_count}/{step_max} planner turns used: write your 5-section handoff and return via send_message"
                    check_and_handle_trigger("H2", target, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)

    last_user_idx = -1
    last_user_content = ""
    for i, s in enumerate(steps):
        if s.get("type") == "USER_INPUT":
            last_user_idx = i
            last_user_content = s.get("content") or ""

    has_coordinator_swarm_add, is_swarm_worker = classify_swarm_steps(
        steps,
        inflight_name=in_c_name,
        inflight_args=in_c_args,
        tool_calls_extractor=lambda idx, s: effective_tool_calls(s, idx == last_global_planner_idx, step_idx, in_c_name, in_c_args),
    )

    comp_indices = compaction_step_indices(steps)
    current_segment = len(comp_indices)
    estimate = context_estimate_tokens(full_lines_bytes, comp_indices, steps=steps)
    baton_state = load_baton_state(conv_id, current_segment, state_dir=state_dir)
    baton_block_tokens = _parse_env_int("BATON_BLOCK_TOKENS", 350000)
    baton_warn_tokens = _parse_env_int("BATON_WARN_TOKENS", 310000)
    baton_hard_ceiling_tokens = _parse_env_int("BATON_HARD_CEILING_TOKENS", 450000)
    subagent_token_cap = _parse_env_int("SUBAGENT_TOKEN_CAP", 350000)

    if is_swarm_worker:
        if baton_block_tokens > 0 and estimate >= baton_block_tokens:
            handoff_at_estimate = baton_state.get("handoff_at_estimate")
            is_worker_unlocked = (handoff_at_estimate is not None and estimate <= handoff_at_estimate + 25000)
            within_unlock_or_initial = (handoff_at_estimate is None or is_worker_unlocked)
            if (
                within_unlock_or_initial
                and tool_name in ("write_file", "write_to_file", "edit_file", "replace_file_content")
                and _all_tool_paths_match(tool_args, _is_subagent_unlock_md_path)
            ):
                if handoff_at_estimate is None:
                    baton_state["handoff_at_estimate"] = estimate
                    save_baton_state(conv_id, baton_state, state_dir=state_dir)
                if stop_on_enforce:
                    if passthrough_out:
                        sys.stdout.write(passthrough_out)
                    sys.exit(0)
                return collector or []

            if not is_worker_unlocked:
                is_worker_wrapup_write = (
                    handoff_at_estimate is None
                    and tool_name in ("write_file", "write_to_file", "edit_file", "replace_file_content")
                    and _all_tool_paths_match(tool_args, _is_subagent_wrapup_md_path)
                )
                is_worker_context_read = (
                    tool_name in ("read_file", "view_file")
                    and _all_tool_paths_match(tool_args, _is_subagent_unlock_md_path)
                )
                is_worker_exempt = (
                    in_c_name in ("post_message", "read_board", "swarm_wait", "send_message")
                    or (in_c_name == "swarm" and _is_swarm_cleanup_action(in_c_args))
                    or (tool_name == "manage_task" and in_c_args.get("Action") in ("kill", "list", "status"))
                    or is_worker_wrapup_write
                    or is_worker_context_read
                )
                if not is_worker_exempt:
                    target = f"worker_estimate:{estimate}/{baton_block_tokens}"
                    if handoff_at_estimate is None:
                        reason = (
                            f"CIRCUIT BREAKER (Swarm Worker Context Cap): Context estimate {estimate} >= {baton_block_tokens} in swarm worker. "
                            "Read-only reviewers/monitors: immediately call post_message (@coordinator [blocked] context-cap). "
                            "Share-workspace implementers: call write_file or edit_file (not run_command) on /tmp/subagent-context-*.md first "
                            "to unlock +25k tokens, commit WIP, then call post_message (@coordinator [blocked] context-cap SHARE_ROOT=<path> SHA=<sha>). "
                            "Child Orchestrators/planners: write ACTIVE_CONTEXT.md (unlocks +25k tokens to git fetch/verify and swarm kill child workers) "
                            "or PLAN.md / docs/plans/*.md, then call post_message (@coordinator BATON_CONTINUE: <path>)."
                        )
                    else:
                        reason = (
                            f"CIRCUIT BREAKER (Swarm Worker Context Cap): Context estimate {estimate} exceeds the +25k WIP unlock window "
                            f"(handoff at {handoff_at_estimate}). Immediately swarm kill any remaining child workers and call post_message "
                            "(@coordinator [blocked] context-cap or @coordinator BATON_CONTINUE: <path>) without further edits or commands."
                        )
                    check_and_handle_trigger("BATON", target, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)
    elif is_subagent:
        if subagent_token_cap > 0 and estimate >= subagent_token_cap:
            handoff_at_estimate = baton_state.get("handoff_at_estimate")
            is_subagent_unlocked = (handoff_at_estimate is not None and estimate <= handoff_at_estimate + 25000)
            within_sub_unlock_or_initial = (handoff_at_estimate is None or is_subagent_unlocked)
            if (
                within_sub_unlock_or_initial
                and tool_name in ("write_file", "write_to_file", "edit_file", "replace_file_content")
                and _all_tool_paths_match(tool_args, _is_subagent_unlock_md_path)
            ):
                if handoff_at_estimate is None:
                    baton_state["handoff_at_estimate"] = estimate
                    save_baton_state(conv_id, baton_state, state_dir=state_dir)
                if stop_on_enforce:
                    if passthrough_out:
                        sys.stdout.write(passthrough_out)
                    sys.exit(0)
                return collector or []

            is_subagent_wrapup_write = (
                handoff_at_estimate is None
                and tool_name in ("write_file", "write_to_file", "edit_file", "replace_file_content")
                and _all_tool_paths_match(tool_args, _is_subagent_wrapup_md_path)
            )
            is_subagent_context_read = (
                tool_name in ("read_file", "view_file")
                and _all_tool_paths_match(tool_args, _is_subagent_unlock_md_path)
            )
            is_subagent_exempt = (
                tool_name in ("send_message", "post_message", "read_board", "swarm_wait")
                or in_c_name in ("send_message", "post_message", "read_board", "swarm_wait")
                or (in_c_name == "swarm" and _is_swarm_cleanup_action(in_c_args))
                or (tool_name == "manage_task" and in_c_args.get("Action") in ("kill", "list", "status"))
                or is_subagent_wrapup_write
                or is_subagent_context_read
            )
            if not is_subagent_unlocked and not is_subagent_exempt:
                target = f"subagent_estimate:{estimate}/{subagent_token_cap}"
                if handoff_at_estimate is None:
                    reason = (
                        f"CIRCUIT BREAKER (Subagent Context Cap): Context estimate {estimate} >= {subagent_token_cap} in subagent helper. "
                        "Stop reading codebase files, running commands, or editing code. Write ACTIVE_CONTEXT.md or /tmp/*.md "
                        "using write_file / edit_file (unlocks +25k tokens to git fetch/verify any share-workspace SHA and swarm kill child workers), "
                        "or write PLAN.md / docs/plans/*.md, then finish via send_message (returning BATON_CONTINUE: <path> if work remains)."
                    )
                else:
                    reason = (
                        f"CIRCUIT BREAKER (Subagent Context Cap): Context estimate {estimate} exceeds the +25k cleanup unlock window "
                        f"(handoff at {handoff_at_estimate}). Immediately swarm kill any remaining child workers and finish via "
                        "send_message (returning BATON_CONTINUE: <path> if work remains) without further commands or edits."
                    )
                check_and_handle_trigger("BATON", target, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)
    elif len(steps) > 0:
        is_active_context_path = _all_tool_paths_match(tool_args, _is_active_context_md_path)

        if is_active_context_path and tool_name in ("write_file", "write_to_file", "edit_file", "replace_file_content"):
            refresh_floor = baton_warn_tokens if baton_warn_tokens > 0 else baton_block_tokens
            prior_handoff = baton_state.get("handoff_at_estimate")
            if prior_handoff is None or prior_handoff < refresh_floor:
                baton_state["handoff_at_estimate"] = estimate
                save_baton_state(conv_id, baton_state, state_dir=state_dir)
            if stop_on_enforce:
                if passthrough_out:
                    sys.stdout.write(passthrough_out)
                sys.exit(0)
            return collector or []

        handoff_at_estimate = baton_state.get("handoff_at_estimate")
        is_unlocked = (handoff_at_estimate is not None and estimate <= handoff_at_estimate + 50000)

        is_prism_call = (tool_name == "call_mcp_tool" and tool_args.get("ServerName") == "prism")
        is_active_context_read = (tool_name in ("read_file", "view_file") and is_active_context_path)
        is_context_md_read = (tool_name in ("read_file", "view_file") and _all_tool_paths_match(tool_args, _is_temp_or_brain_md_path))
        is_swarm_cleanup = (
            (in_c_name == "swarm" and _is_swarm_cleanup_action(in_c_args))
            or in_c_name in ("read_board", "post_message")
        )
        is_delegation_spawn = (
            tool_name == "invoke_subagent"
            or (in_c_name == "swarm" and "add" in _normalized_swarm_actions(in_c_args))
        )
        effective_hard_ceiling = max(baton_block_tokens, baton_hard_ceiling_tokens)
        at_hard_ceiling = (
            baton_block_tokens > 0
            and baton_hard_ceiling_tokens > 0
            and estimate >= effective_hard_ceiling
        )
        is_child_message_relay = (
            (tool_name == "send_message" or in_c_name == "send_message")
            and baton_hard_ceiling_tokens > 0
            and not at_hard_ceiling
        )
        is_swarm_wait_relay = (
            (tool_name == "swarm_wait" or in_c_name == "swarm_wait")
            and baton_hard_ceiling_tokens > 0
            and not at_hard_ceiling
        )
        is_baton_exempt_call = (
            is_prism_call
            or is_active_context_read
            or is_context_md_read
            or is_swarm_cleanup
            or is_child_message_relay
            or is_swarm_wait_relay
        )

        if at_hard_ceiling and ((not is_unlocked and not is_baton_exempt_call) or is_delegation_spawn):
            target = f"estimate:{estimate}/{effective_hard_ceiling}"
            reason = (
                f"CIRCUIT BREAKER (Baton Block): Context estimate {estimate} >= {effective_hard_ceiling} "
                "(approaching 512k compaction ceiling). Finalize ACTIVE_CONTEXT.md (unlocks +50k cleanup tokens to git fetch/verify "
                "any share-workspace SHA before swarm kill), kill all Root-owned swarm workers, save Prism handoff, and emit the manual "
                "'Ingest ~/.gemini/handoffs/...-ACTIVE_CONTEXT.md and continue from Pending Steps.' prompt for a fresh chat."
            )
            check_and_handle_trigger("BATON", target, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)
        elif baton_block_tokens > 0 and estimate >= baton_block_tokens and not is_unlocked and not is_baton_exempt_call:
            target = f"estimate:{estimate}/{baton_block_tokens}"
            if has_coordinator_swarm_add:
                reason = (
                    f"CIRCUIT BREAKER (Baton Block): Context estimate {estimate} >= {baton_block_tokens}. "
                    "Write ACTIVE_CONTEXT.md first (unlocks +50k tokens to git fetch/verify any share-workspace SHA before swarm kill), "
                    "kill all Root-owned swarm workers, save Prism handoff, and immediately spawn a fresh Child Orchestrator via "
                    "swarm(action=\"add\", name=\"orch-next\", model=\"gemini-4-neon-high\", workspace=\"inherit\") in this SAME chat to ingest ACTIVE_CONTEXT.md "
                    f"and finish Pending Steps (only ask the user to open a new chat if estimate >= {baton_hard_ceiling_tokens} or explicitly requested)."
                )
            else:
                reason = (
                    f"CIRCUIT BREAKER (Baton Block): Context estimate {estimate} >= {baton_block_tokens}. "
                    "Write ACTIVE_CONTEXT.md first (unlocks +50k tokens; only ACTIVE_CONTEXT.md, /tmp/*.md reads, send_message, swarm status/kill, "
                    "and Prism saves are exempt before unlock), then immediately spawn a fresh Child Orchestrator via "
                    "swarm(action=\"add\", name=\"orch-next\", model=\"gemini-4-neon-high\", workspace=\"inherit\") "
                    "in this SAME chat to ingest ACTIVE_CONTEXT.md and finish Pending Steps (only ask the user to open a new chat "
                    f"if estimate >= {baton_hard_ceiling_tokens} or explicitly requested)."
                )
            check_and_handle_trigger("BATON", target, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)

        warned_at_estimate = baton_state.get("warned_at_estimate")
        if baton_warn_tokens > 0 and baton_warn_tokens <= estimate < baton_block_tokens and not is_unlocked and warned_at_estimate is None and not is_baton_exempt_call:
            is_auth = is_authorized(last_user_content, conv_id, state_dir=state_dir)
            prev_is_sys = False
            if last_global_planner_idx > 0 and steps[last_global_planner_idx - 1].get("type") == "SYSTEM_MESSAGE":
                prev_is_sys = True
            elif steps and steps[-1].get("type") == "SYSTEM_MESSAGE":
                prev_is_sys = True

            trigger_warn = (not is_auth) or (is_delegation_spawn or prev_is_sys or estimate >= baton_warn_tokens + 10000)
            if trigger_warn:
                target = f"estimate:{estimate}/{baton_warn_tokens}"
                if has_coordinator_swarm_add:
                    reason = (
                        f"CIRCUIT BREAKER (Baton Warn): Context estimate {estimate} >= {baton_warn_tokens} with active swarm. "
                        "Write ACTIVE_CONTEXT.md (unlocks +50k tokens), git fetch/verify any share-workspace SHA before swarm kill, "
                        "kill all Root-owned swarm workers, and immediately spawn a fresh Child Orchestrator via "
                        "swarm(action=\"add\", name=\"orch-next\", model=\"gemini-4-neon-high\", workspace=\"inherit\") "
                        "in this SAME chat to ingest ACTIVE_CONTEXT.md and finish Pending Steps (only ask the user to open a new chat "
                        f"if estimate >= {baton_hard_ceiling_tokens} or explicitly requested)."
                    )
                else:
                    reason = (
                        f"CIRCUIT BREAKER (Baton Warn): Context estimate {estimate} >= {baton_warn_tokens}. "
                        "Write ACTIVE_CONTEXT.md (unlocks +50k tokens), anchor/kill any Root-owned swarm workers, and immediately "
                        "spawn a fresh Child Orchestrator via swarm(action=\"add\", name=\"orch-next\", model=\"gemini-4-neon-high\", workspace=\"inherit\") "
                        f"in this SAME chat to ingest ACTIVE_CONTEXT.md and finish Pending Steps (only ask the user to open a new chat if estimate >= {baton_hard_ceiling_tokens} "
                        "or explicitly requested)."
                    )
                mode = rule_mode("BATON")
                if mode in ("enforce", "log"):
                    baton_state["warned_at_estimate"] = estimate
                    save_baton_state(conv_id, baton_state, state_dir=state_dir)
                check_and_handle_trigger("BATON", target, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)

    if not is_subagent and not is_swarm_worker and last_user_idx >= 0 and is_authorized(last_user_content, conv_id, state_dir=state_dir):
        edit_max = _parse_env_int("BREAKER_MAIN_EDIT_MAX", 6)
        if edit_max > 0:
            in_p = str(tool_args.get("Path") or tool_args.get("TargetFile") or tool_args.get("AbsolutePath") or "")
            if tool_name in ("edit_file", "replace_file_content", "write_file", "write_to_file") and is_code_file(in_p):
                post_user_steps = steps[last_user_idx + 1:]
                post_user_planner_indices = [i for i, s in enumerate(post_user_steps) if s.get("type") == "PLANNER_RESPONSE"]
                last_post_user_planner_idx = post_user_planner_indices[-1] if post_user_planner_indices else -1
                code_edits = 0
                for i, s in enumerate(post_user_steps):
                    if s.get("type") == "PLANNER_RESPONSE":
                        is_last = (i == last_post_user_planner_idx)
                        t_calls = effective_tool_calls(s, is_last, step_idx, in_c_name, in_c_args)
                        for c in t_calls:
                            c_name, c_args = canonicalize_call(c.get("name", ""), c.get("args") or {})
                            if c.get("name") == "invoke_subagent" or c_name == "invoke_subagent" or (c_name == "swarm" and "add" in _normalized_swarm_actions(c_args)):
                                code_edits = 0
                            elif c_name in ("EDIT_FILE", "WRITE_FILE"):
                                p = str(c_args.get("Path") or "")
                                if is_code_file(p):
                                    code_edits += 1
                if code_edits >= edit_max:
                    target = f"{in_p}:{code_edits}/{edit_max}"
                    reason = f"CIRCUIT BREAKER (Main-Session Code-Edit Cap): {code_edits}/{edit_max} code edits in this stream. Send this to an implementation helper agent via swarm (action=\"add\", workspace=\"share\")."
                    check_and_handle_trigger("H1", target, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)

    segment_steps = steps[last_user_idx + 1:] if last_user_idx >= 0 else steps
    segment_planner_indices = [i for i, s in enumerate(segment_steps) if s.get("type") == "PLANNER_RESPONSE"]
    last_segment_planner_idx = segment_planner_indices[-1] if segment_planner_indices else -1

    if tool_name == "run_command":
        raw_cmd = str(tool_args.get("CommandLine", ""))
        probe_target = probe_target_path(raw_cmd)
        if probe_target:
            probe_count = 0
            for i, s in enumerate(segment_steps):
                if s.get("type") == "PLANNER_RESPONSE":
                    is_last = (i == last_segment_planner_idx)
                    t_calls = effective_tool_calls(s, is_last, step_idx, in_c_name, in_c_args)
                    for c in t_calls:
                        c_name, c_args = canonicalize_call(c.get("name", ""), c.get("args") or {})
                        if c_name in ("EDIT_FILE", "WRITE_FILE"):
                            if os.path.expanduser(c_args.get("Path", "")) == os.path.expanduser(probe_target):
                                probe_count = 0
                        elif c_name == "run_command":
                            c_cmd = str(c_args.get("CommandLine", ""))
                            if probe_target_path(c_cmd) == probe_target:
                                probe_count += 1
            if probe_count + 1 >= 3:
                name = Path(probe_target).stem or "probe"
                reason = f"CIRCUIT BREAKER (Probe Tripwire): 3rd inline probe of {probe_target}: write /tmp/parse_{name}.py once and run it"
                check_and_handle_trigger("PROBE", probe_target, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)

    if in_c_name == "READ_FILE":
        read_path = in_c_args.get("Path", "")
        norm_read_path = os.path.abspath(os.path.expanduser(read_path)) if read_path else ""
        s_line = in_c_args.get("StartLine")
        e_line = in_c_args.get("EndLine")
        b_off = in_c_args.get("ByteOffset")
        try:
            s_line = int(s_line) if s_line is not None else None
        except Exception:
            s_line = None
        try:
            e_line = int(e_line) if e_line is not None else None
        except Exception:
            e_line = None
        try:
            b_off = int(b_off) if b_off is not None else 0
        except Exception:
            b_off = 0
        in_rng = (s_line, e_line, b_off)

        trueloop_window = _parse_env_int("BREAKER_TRUELOOP_WINDOW", 20)
        planner_steps = [(i, s) for i, s in enumerate(segment_steps) if s.get("type") == "PLANNER_RESPONSE"]
        if len(planner_steps) > trueloop_window:
            window_steps = planner_steps[-trueloop_window:]
        else:
            window_steps = planner_steps

        prior_reads = []
        for i, s in window_steps:
            is_last = (i == last_segment_planner_idx)
            t_calls = effective_tool_calls(s, is_last, step_idx, in_c_name, in_c_args)
            for c in t_calls:
                c_name, c_args = canonicalize_call(c.get("name", ""), c.get("args") or {})
                if c_name in ("EDIT_FILE", "WRITE_FILE"):
                    c_p = c_args.get("Path", "")
                    if c_p and norm_read_path and os.path.abspath(os.path.expanduser(c_p)) == norm_read_path:
                        prior_reads = []
                elif c_name == "READ_FILE":
                    c_p = c_args.get("Path", "")
                    if c_p and norm_read_path and os.path.abspath(os.path.expanduser(c_p)) == norm_read_path:
                        c_s = c_args.get("StartLine")
                        c_e = c_args.get("EndLine")
                        c_bo = c_args.get("ByteOffset")
                        try:
                            c_s = int(c_s) if c_s is not None else None
                        except Exception:
                            c_s = None
                        try:
                            c_e = int(c_e) if c_e is not None else None
                        except Exception:
                            c_e = None
                        try:
                            c_bo = int(c_bo) if c_bo is not None else 0
                        except Exception:
                            c_bo = 0
                        prior_reads.append((c_s, c_e, c_bo))

        qualifying_read_count = sum(1 for c_rng in prior_reads if is_re_read(in_rng, [c_rng]))
        if qualifying_read_count + 1 >= 3:
            reason = f"CIRCUIT BREAKER (True-Loop Tripwire): 3rd overlapping read of {read_path} (lines {in_rng[0] or 1}-{in_rng[1] or 'end'}). Proceed using data already in context, change approach, or ask the user."
            check_and_handle_trigger("TRUELOOP", read_path, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)

    elif in_c_name == "run_command":
        raw_cmd = str(in_c_args.get("CommandLine", ""))
        norm_cmd = normalize_command(raw_cmd)
        if norm_cmd and not is_test_runner(norm_cmd):
            trueloop_window = _parse_env_int("BREAKER_TRUELOOP_WINDOW", 20)
            planner_steps = [(i, s) for i, s in enumerate(segment_steps) if s.get("type") == "PLANNER_RESPONSE"]
            if len(planner_steps) > trueloop_window:
                window_steps = planner_steps[-trueloop_window:]
            else:
                window_steps = planner_steps

            cmd_count = 0
            for i, s in window_steps:
                is_last = (i == last_segment_planner_idx)
                t_calls = effective_tool_calls(s, is_last, step_idx, in_c_name, in_c_args)
                for c in t_calls:
                    c_name, c_args = canonicalize_call(c.get("name", ""), c.get("args") or {})
                    if c_name in ("EDIT_FILE", "WRITE_FILE"):
                        cmd_count = 0
                    elif c_name == "run_command":
                        c_raw = str(c_args.get("CommandLine", ""))
                        c_norm = normalize_command(c_raw)
                        if c_norm == norm_cmd:
                            cmd_count += 1
            if cmd_count + 1 >= 3:
                reason = f"CIRCUIT BREAKER (True-Loop Tripwire): 3rd execution of '{norm_cmd}' with no file edit in between. Change approach, inspect prior output, or ask the user."
                check_and_handle_trigger("TRUELOOP", norm_cmd, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)

    post_user_steps = steps[last_user_idx + 1:] if last_user_idx >= 0 else steps
    planner_step_indices = [i for i, s in enumerate(post_user_steps) if s.get("type") == "PLANNER_RESPONSE"]
    dup_window = _parse_env_int("BREAKER_DUP_WINDOW", 6)

    last_post_planner_idx = planner_step_indices[-1] if planner_step_indices else -1
    non_empty_planner_indices = []
    for i in planner_step_indices:
        s = post_user_steps[i]
        t_calls = effective_tool_calls(s, i == last_post_planner_idx, step_idx, in_c_name, in_c_args)
        if t_calls:
            non_empty_planner_indices.append((i, t_calls))

    window_start_idx = non_empty_planner_indices[-dup_window][0] if len(non_empty_planner_indices) >= dup_window else 0

    tracked_calls = []
    for i, t_calls in non_empty_planner_indices:
        for c in t_calls:
            c_name, c_args = canonicalize_call(c.get("name", ""), c.get("args") or {})
            if c_name in ("EDIT_FILE", "WRITE_FILE"):
                p = c_args.get("Path")
                tracked_calls = [
                    tc for tc in tracked_calls
                    if not (tc[1] == "READ_FILE" and tc[2].get("Path") == p) and tc[1] != "run_command"
                ]
            tracked_calls.append((i, c_name, c_args))

    active_window_calls = [tc for tc in tracked_calls if tc[0] >= window_start_idx]
    is_test_cmd = (in_c_name == "run_command" and is_test_runner(str(in_c_args.get("CommandLine", ""))))
    if not is_test_cmd and tool_name in ("read_file", "view_file", "run_command", "call_mcp_tool", "edit_file", "replace_file_content"):
        for _, c_name, c_args in active_window_calls:
            if c_name == in_c_name and c_args == in_c_args:
                target = str(in_c_args.get("Path") or in_c_args.get("CommandLine") or in_c_args)
                reason = "CIRCUIT BREAKER (Duplicate Call): You already executed this exact tool call with identical arguments recently without modifying the target file in between. Do not repeat identical calls. Proceed using the data already in your context or take a different action."
                check_and_handle_trigger("DUP", target, reason, tool_name, step_idx, conv_id, is_subagent, collector=collector, stop_on_enforce=stop_on_enforce)
                break

    return collector or []

def evaluate(payload: dict, env: dict | None = None) -> list[dict]:
    orig_environ = os.environ.copy()
    temp_dir = None
    try:
        effective_env = dict(env) if env else {}
        if "BREAKER_STATE_DIR" not in effective_env:
            temp_dir = tempfile.mkdtemp()
            effective_env["BREAKER_STATE_DIR"] = temp_dir
        if "BREAKER_LOG_PATH" not in effective_env:
            effective_env["BREAKER_LOG_PATH"] = os.devnull
        for k, v in effective_env.items():
            os.environ[k] = str(v)
        collector = []
        _run_breaker(payload, stop_on_enforce=False, collector=collector)
        return collector
    finally:
        os.environ.clear()
        os.environ.update(orig_environ)
        if temp_dir and os.path.exists(temp_dir):
            try:
                shutil.rmtree(temp_dir)
            except Exception:
                pass

def main():
    passthrough_out = os.environ.get("BREAKER_PASSTHROUGH_OUT", "")
    if os.environ.get("BREAKER_DISABLED") == "1":
        if passthrough_out:
            sys.stdout.write(passthrough_out)
        sys.exit(0)
    try:
        raw_input = sys.stdin.read()
        if not raw_input.strip():
            sys.exit(0)
        payload = json.loads(raw_input)
    except Exception:
        if passthrough_out:
            sys.stdout.write(passthrough_out)
        sys.exit(0)

    _run_breaker(payload, stop_on_enforce=True)
    if passthrough_out:
        sys.stdout.write(passthrough_out)
    sys.exit(0)

if __name__ == "__main__":
    try:
        main()
    except Exception:
        passthrough_out = os.environ.get("BREAKER_PASSTHROUGH_OUT", "")
        if passthrough_out:
            sys.stdout.write(passthrough_out)
        sys.exit(0)
