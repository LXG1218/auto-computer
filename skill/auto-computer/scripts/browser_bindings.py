"""Scoped, read-only website locator aliases for verified browser reads."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import adapter_registry

_ALIAS_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_ROLE_RE = re.compile(r"^(?:alert|alertdialog|application|article|banner|button|cell|checkbox|columnheader|combobox|complementary|contentinfo|definition|dialog|directory|document|feed|figure|form|generic|grid|gridcell|group|heading|img|link|list|listbox|listitem|log|main|marquee|math|menu|menubar|menuitem|menuitemcheckbox|menuitemradio|navigation|none|note|option|paragraph|presentation|progressbar|radio|radiogroup|region|row|rowgroup|rowheader|scrollbar|search|searchbox|separator|slider|spinbutton|status|switch|tab|table|tablist|tabpanel|term|textbox|timer|toolbar|tooltip|tree|treegrid|treeitem)$")
_IDENT = r"[A-Za-z_][A-Za-z0-9_-]{0,63}"
_CSS_RE = re.compile(rf"^(?:#{_IDENT}|\.{_IDENT}|\[(?:data-testid|name)=\"[A-Za-z0-9_.:-]{{1,100}}\"\])$")
_SENSITIVE_RE = re.compile(r"(?:[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}|\b\d{7,}\b|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}|password|passwd|token|secret|手机号|身份证|验证码)", re.I)
_READ_ONLY_OPS = {"read", "read_list", "wait_for"}


def _clean_text(value: Any, field: str, maximum: int = 200) -> str:
    cleaned = adapter_registry._valid_text(value, field)
    if len(cleaned) > maximum:
        raise ValueError(f"{field} is too long")
    return cleaned


def _alias(value: Any) -> str:
    value = _clean_text(value, "alias", 64)
    if not _ALIAS_RE.fullmatch(value) or _SENSITIVE_RE.search(value):
        raise ValueError("alias must be a stable name using letters, numbers, dot, underscore, or hyphen")
    return value


def _scope(browser: Any, profile: Any, url: Any) -> tuple[str, str, str]:
    if browser not in {"chrome", "edge"}:
        raise ValueError("browser must be chrome or edge")
    profile = _clean_text(profile, "profile", 64)
    if not re.fullmatch(r"[A-Za-z0-9 _-]{1,64}", profile):
        raise ValueError("profile is invalid")
    if not isinstance(url, str) or not url or len(url) > 2048 or url.strip() != url or any(ord(c) < 32 for c in url):
        raise ValueError("invalid binding URL")
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username is not None or parsed.password is not None:
        raise ValueError("url must be an exact credential-free http/https URL")
    return browser, profile, url


def _root() -> Path:
    return (adapter_registry.REGISTRY_DIR / "site-bindings").resolve()


def _path(browser: str, profile: str, url: str, alias: str) -> Path:
    root = _root()
    url_hash = hashlib.sha256(url.encode("utf-8")).hexdigest()
    key = hashlib.sha256(f"{browser}\0{profile.casefold()}\0{url_hash}\0{alias.casefold()}".encode("utf-8")).hexdigest()
    result = (root / f"{key}.json").resolve()
    if result.parent != root:
        raise ValueError("binding path escaped registry")
    return result


def _safe_locator(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) - {"selector", "role", "name", "label", "scope"}:
        raise ValueError("binding locator must contain only a simple selector or semantic locator")
    scope = value.get("scope")
    if scope is not None:
        if not isinstance(scope, str) or not _CSS_RE.fullmatch(scope):
            raise ValueError("binding scope must be a simple id, class, testid, or name selector")
        if _SENSITIVE_RE.search(scope):
            raise ValueError("binding scope contains a sensitive value")
    has_selector = "selector" in value
    has_role = "role" in value or "name" in value
    has_label = "label" in value
    if sum((has_selector, has_role, has_label)) != 1:
        raise ValueError("binding must use exactly one simple selector, role+name, or label")
    clean: dict[str, Any] = {}
    if has_selector:
        selector = value["selector"]
        if not isinstance(selector, str) or not _CSS_RE.fullmatch(selector) or _SENSITIVE_RE.search(selector):
            raise ValueError("binding selector must be a simple stable id, class, testid, or name selector")
        clean["selector"] = selector
    elif has_role:
        role, name = value.get("role"), value.get("name")
        if not isinstance(role, str) or not _ROLE_RE.fullmatch(role) or not isinstance(name, str) or not name.strip() or len(name) > 100 or _SENSITIVE_RE.search(name):
            raise ValueError("binding role and name must be simple and non-sensitive")
        clean.update(role=role, name=name.strip())
    else:
        label = value.get("label")
        if not isinstance(label, str) or not label.strip() or len(label) > 100 or _SENSITIVE_RE.search(label):
            raise ValueError("binding label must be simple and non-sensitive")
        clean.update(label=label.strip())
    if scope is not None:
        clean["scope"] = scope
    return clean


def _read_record(path: Path, browser: str, profile: str, url: str, alias: str) -> dict[str, Any]:
    try:
        item = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"unknown website binding alias: {alias}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"website binding alias is corrupt: {alias}") from exc
    if (not isinstance(item, dict) or item.get("schema_version") != 1
            or item.get("browser") != browser or str(item.get("profile")).casefold() != profile.casefold()
            or item.get("url_hash") != hashlib.sha256(url.encode("utf-8")).hexdigest()
            or str(item.get("alias")).casefold() != alias.casefold() or not isinstance(item.get("locator"), dict)):
        raise ValueError(f"website binding alias is invalid or ambiguous: {alias}")
    item["locator"] = _safe_locator(item["locator"])
    return item


def prepare(raw_args: dict[str, Any]) -> dict[str, Any]:
    """Replace action `binding` aliases with locators, failing before browser use."""
    if not isinstance(raw_args, dict):
        raise ValueError("arguments must be an object")
    result = dict(raw_args)
    browser, profile, url = _scope(result.get("browser", "chrome"), result.get("profile", "Default"), result.get("url"))
    actions = result.get("actions", [])
    if not isinstance(actions, list):
        raise ValueError("actions must be an array")
    prepared = []
    for index, action in enumerate(actions):
        if not isinstance(action, dict):
            raise ValueError(f"actions[{index}] must be an object")
        item = dict(action)
        if "frame" in item and ("binding" in item or "remember_as" in item):
            raise ValueError("Frame locators cannot use a top-level binding")
        alias_value = item.pop("binding", None)
        item.pop("remember_as", None)
        if alias_value is not None:
            alias = _alias(alias_value)
            if item.get("op", item.get("action", item.get("type"))) not in _READ_ONLY_OPS:
                raise ValueError("website bindings are read-only and may only be used with read, read_list, or wait_for")
            if any(key in item for key in ("selector", "role", "name", "label", "scope", "item_selector", "exact")):
                raise ValueError("an action cannot combine a binding alias with a locator")
            record = _read_record(_path(browser, profile, url, alias), browser, profile, url, alias)
            item.update(record["locator"])
        prepared.append(item)
    result["browser"], result["profile"], result["url"] = browser, profile, url
    result["actions"] = prepared
    return result


def save_verified(raw_args: dict[str, Any], result: dict[str, Any]) -> list[str]:
    """Persist `remember_as` locators only after an exact, successful read task."""
    if not isinstance(raw_args, dict) or not isinstance(result, dict):
        return []
    try:
        browser, profile, url = _scope(raw_args.get("browser", "chrome"), raw_args.get("profile", "Default"), raw_args.get("url"))
    except (TypeError, ValueError):
        return []
    if (result.get("ok") is not True or result.get("verified_url") != url
            or result.get("background_window_status") == "changed" or result.get("needs_readback")
            or result.get("target_tab_verified") is not True
            or result.get("profile_verified") is not True
            or result.get("page_changed") is not False):
        return []
    actions, steps = raw_args.get("actions"), result.get("steps")
    if not isinstance(actions, list) or not isinstance(steps, list) or len(actions) != len(steps):
        return []
    if (not steps or not any(isinstance(step, dict) and step.get("op") in {"read", "read_list"}
                             and step.get("ok") is not False and "error" not in step for step in steps)
            or any(not isinstance(step, dict) or step.get("ok") is False or "error" in step for step in steps)):
        return []
    saved: list[str] = []
    for action, step in zip(actions, steps):
        if not isinstance(action, dict) or not isinstance(step, dict):
            continue
        alias_value = action.get("remember_as")
        if alias_value is None:
            continue
        op = action.get("op", action.get("action", action.get("type")))
        if op not in {"read", "read_list"} or step.get("op") != op or step.get("ok") is False or "error" in step:
            continue
        if action.get("exact", True) is not True or step.get("count") == 0:
            continue
        if step.get("text") == "[redacted]" or step.get("value") == "[redacted]":
            continue
        try:
            alias = _alias(alias_value)
            locator_input = {key: action[key] for key in ("selector", "role", "name", "label", "scope") if key in action}
            if "item_selector" in action and "selector" not in locator_input:
                locator_input["selector"] = action["item_selector"]
            locator = _safe_locator(locator_input)
            path = _path(browser, profile, url, alias)
            record = {
                "schema_version": 1, "browser": browser, "profile": profile,
                "url_hash": hashlib.sha256(url.encode("utf-8")).hexdigest(),
                "alias": alias, "locator": locator,
                "verified_by": op, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            adapter_registry._atomic_json(path, record)
            saved.append(alias)
        except (TypeError, ValueError, OSError):
            continue
    return saved
