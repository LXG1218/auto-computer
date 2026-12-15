#!/usr/bin/env python3
"""Run one bounded task against an exact active tab in an authorized daily browser."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from _common import configure_utf8_stdio, emit_json
import browser_session as sessions
import browser_continuation as continuation

MAX_ACTIONS = 20
MAX_SELECTOR = 512
MAX_VALUE = 2048
ACTION_OPS = {"click", "fill", "select", "check", "uncheck", "read", "wait_for", "read_list", "inspect"}
MIN_DAILY_CLI = (0, 1, 25)


def _int_opt(val: Any, default: int, low: int, high: int, label: str) -> int:
    if val is None:
        return default
    if isinstance(val, bool) or not isinstance(val, int) or not (low <= val <= high):
        raise ValueError(f"{label} must be an integer between {low} and {high}")
    return val


def _valid_url(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 2048 or any(ch in value for ch in "\0\r\n"):
        raise ValueError("url must be a non-empty http/https URL")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("url must be a non-empty http/https URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("credential-bearing URLs are not allowed")
    return value


def _validate(args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    browser = args.get("browser", "chrome")
    profile = args.get("profile", "Default")
    if browser not in {"chrome", "edge"}:
        raise ValueError("browser must be chrome or edge")
    profile = sessions._profile_name(profile)
    url = _valid_url(args.get("url"))
    actions = args.get("actions", [])
    if not isinstance(actions, list) or len(actions) > MAX_ACTIONS:
        raise ValueError(f"actions must be an array with at most {MAX_ACTIONS} items")
    clean_actions = []
    for index, action in enumerate(actions):
        op = action.get("op") or action.get("action") or action.get("type") if isinstance(action, dict) else None
        if not isinstance(action, dict) or op not in ACTION_OPS:
            raise ValueError(f"actions[{index}].op must be one of {', '.join(sorted(ACTION_OPS))}")
        item: dict[str, Any] = {"op": op}
        if "frame" in action:
            frame = action["frame"]
            if not isinstance(frame, str) or not frame.strip() or len(frame) > MAX_SELECTOR or any(ch in frame for ch in "\0\r\n"):
                raise ValueError(f"actions[{index}].frame must identify one iframe")
            if "remember_as" in action or "binding" in action:
                raise ValueError("Frame locators cannot use a top-level binding")
            item["frame"] = frame
        if op == "inspect":
            raw_sel = action.get("selector", action.get("scope"))
            if raw_sel is not None:
                if not isinstance(raw_sel, str) or not raw_sel.strip() or len(raw_sel) > MAX_SELECTOR or any(ch in raw_sel for ch in "\0\r\n"):
                    raise ValueError(f"actions[{index}].scope must be a valid selector")
                item["selector"] = raw_sel
            item["filter"] = action.get("filter", "")
            if not isinstance(item["filter"], str) or len(item["filter"]) > MAX_SELECTOR or any(ch in item["filter"] for ch in "\0\r\n"):
                raise ValueError(f"actions[{index}].filter must be a string of at most {MAX_SELECTOR} characters")
            item["limit"] = _int_opt(action.get("limit"), 20, 1, 50, f"actions[{index}].limit")
            fmt = action.get("format", "controls")
            if fmt not in {"controls", "aria"}:
                raise ValueError(f"actions[{index}].format must be controls or aria")
            item["format"] = fmt
        else:
            raw_sel = action.get("selector") or (action.get("item_selector") if op == "read_list" else None)
            if raw_sel is not None:
                if not isinstance(raw_sel, str) or not raw_sel.strip() or len(raw_sel) > MAX_SELECTOR or any(ch in raw_sel for ch in "\0\r\n"):
                    raise ValueError(f"actions[{index}].selector must be a valid selector")
                item["selector"] = raw_sel
            if op in {"click", "fill", "select", "check", "uncheck", "read", "wait_for", "read_list"} and raw_sel is None:
                role, name, label = action.get("role"), action.get("name"), action.get("label")
                if bool(role) == bool(label) or (role and not isinstance(name, str)):
                    raise ValueError(f"actions[{index}] requires selector or role+name or label")
                if role:
                    if not isinstance(role, str) or not role.strip() or len(role) > 40:
                        raise ValueError(f"actions[{index}].role is invalid")
                    if not name.strip() or len(name) > MAX_SELECTOR:
                        raise ValueError(f"actions[{index}].name must be non-empty and at most {MAX_SELECTOR} characters")
                    item.update(role=role, name=name)
                else:
                    if not isinstance(label, str) or not label.strip() or len(label) > MAX_SELECTOR:
                        raise ValueError(f"actions[{index}].label must be non-empty and at most {MAX_SELECTOR} characters")
                    item["label"] = label
                item["exact"] = action.get("exact", True)
                if not isinstance(item["exact"], bool): raise ValueError(f"actions[{index}].exact must be a boolean")
                if op in {"click", "fill", "select", "check", "uncheck"} and not item["exact"]:
                    raise ValueError(f"actions[{index}].exact must remain true for write actions")
            elif raw_sel is not None and any(k in action for k in ("role", "name", "label")):
                raise ValueError(f"actions[{index}] must use either selector or semantic locator")
            scope = action.get("scope")
            if scope is not None:
                if not isinstance(scope, str) or not scope.strip() or len(scope) > MAX_SELECTOR or any(ch in scope for ch in "\0\r\n"):
                    raise ValueError(f"actions[{index}].scope is invalid")
                item["scope"] = scope
        if op in {"fill", "select"}:
            value = action.get("value")
            if not isinstance(value, str) or len(value) > MAX_VALUE or "\0" in value:
                raise ValueError(f"actions[{index}].value must be a string of at most {MAX_VALUE} characters")
            item["value"] = value
        elif op == "wait_for":
            item["timeout_ms"] = _int_opt(action.get("timeout_ms"), 3000, 100, 10000, f"actions[{index}].timeout_ms")
            item["min_count"] = _int_opt(action.get("min_count"), 1, 1, 1000, f"actions[{index}].min_count")
        elif op == "read":
            item["text_limit"] = _int_opt(action.get("text_limit"), 2000, 50, 2000, f"actions[{index}].text_limit")
            read_as = action.get("as")
            if read_as is None or read_as == "":
                read_as = "text"
            if not isinstance(read_as, str) or read_as not in {"text", "count", "attribute"}:
                raise ValueError(f"actions[{index}].as must be text, count, or attribute")
            item["as"] = read_as
            if read_as == "attribute":
                attr = action.get("attribute")
                if not isinstance(attr, str) or not attr.strip() or len(attr) > 128 or any(ch in attr for ch in "\0\r\n"):
                    raise ValueError(f"actions[{index}].attribute must be a non-empty string of at most 128 characters")
                item["attribute"] = attr
        elif op == "read_list":
            item["limit"] = _int_opt(action.get("limit"), 10, 1, 30, f"actions[{index}].limit")
            item["text_limit"] = _int_opt(action.get("text_limit"), 240, 50, 600, f"actions[{index}].text_limit")
        clean_actions.append(item)
    summary = args.get("read_summary", not bool(clean_actions))
    if not isinstance(summary, bool):
        raise ValueError("read_summary must be a boolean")
    open_site = args.get("open_site", False)
    if not isinstance(open_site, bool):
        raise ValueError("open_site must be a boolean")
    if not isinstance(args.get("finish_page", False), bool) or args.get("finish_page") and args.get("keep_session"):
        raise ValueError("finish_page must be boolean and cannot be combined with keep_session")
    return {"browser": browser, "profile": profile, "url": url, "actions": clean_actions, "read_summary": summary, "open_site": open_site}


def _command(session: str, *command: str, timeout: float = 15) -> str:
    if not sessions.CLI.is_file():
        raise FileNotFoundError(f"Playwright CLI not found: {sessions.CLI}")
    node = os.environ.get("AUTO_COMPUTER_NODE") or "node"
    proc = subprocess.run(
        [node, str(sessions.CLI), f"-s={session}", *command],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=sessions._cli_env(),
    )
    if proc.returncode:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(detail[:500] or f"Playwright CLI {command[0]} failed with exit {proc.returncode}")
    return proc.stdout


def _cli_version() -> tuple[int, int, int] | None:
    if not sessions.CLI.is_file():
        raise FileNotFoundError(f"Playwright CLI not found: {sessions.CLI}")
    package_file = sessions.CLI.parent / "package.json"
    try:
        version = json.loads(package_file.read_text(encoding="utf-8")).get("version", "")
    except (OSError, json.JSONDecodeError):
        return None
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:[-+][A-Za-z0-9.-]+)?", version)
    return tuple(int(match.group(i)) for i in range(1, 4)) if match else None


def _task_code(
    url: str,
    actions: list[dict[str, Any]],
    read_summary: bool,
    *,
    open_site: bool = False,
    page_key: str | None = None,
    resume_page: bool = False,
) -> str:
    payload = json.dumps(
        {
            "url": url,
            "actions": actions,
            "read_summary": read_summary,
            "open_site": open_site,
            **({"pageKey": page_key, "resumePage": resume_page} if page_key else {}),
        },
        ensure_ascii=True,
        separators=(",", ":"),
    )
    aria_helper = ""
    if any(a.get("op") == "inspect" and a.get("format") == "aria" for a in actions):
        aria_helper = (
            "const ariaInspect = (snapshot, filter, limit) => { const allowed = new Set(['button','link','checkbox','radio','switch','textbox','searchbox','combobox','listbox','option','menuitem','tab','heading']); "
            "const found = []; let visited = 0, cut = false; const walk = (node, depth) => { if (++visited > 1000 || depth > 8) {cut = true; return;} if (!node || typeof node !== 'object') return; "
            "if (Array.isArray(node)) { for (const child of node) { if (visited > 1000) break; walk(child, depth); } return; } "
            "if (typeof node.role === 'string' && allowed.has(node.role)) { const row = {role:node.role}; "
            "if (typeof node.name === 'string') row.name = node.name.slice(0,160); "
            "for (const key of ['checked','disabled','expanded','pressed','selected','required']) if (typeof node[key] === 'boolean') row[key] = node[key]; "
            "if (!filter || (row.role+' '+(row.name || '')).toLowerCase().includes(filter.toLowerCase())) found.push(row); } "
            "if (Array.isArray(node.children)) for (const child of node.children) { if (visited > 1000) break; walk(child, depth+1); } }; "
            "walk(snapshot,0); return {items:found.slice(0,limit),total:found.length,truncated:found.length>limit || cut}; }; "
        )
    return (
        "async page => { const task = " + payload + "; const steps = []; "
        "const expected = new URL(task.url); if (!['http:', 'https:'].includes(expected.protocol) || expected.username || expected.password) "
        "return { ok: false, available: false, reason: 'invalid_target_url', steps }; "
        "const safeOriginPath = u => { try { const x = new URL(u); return (x.protocol === 'http:' || x.protocol === 'https:') ? (x.origin + x.pathname) : (x.protocol + '//'); } catch { return ''; } }; "
        "const exactUrl = expected.href; const pages = page.context().pages(); "
        "let matches = pages.filter(p => { try { return new URL(p.url()).href === exactUrl; } catch { return false; } }); "
        "if (matches.length === 0 && task.open_site && page.url() === 'about:blank' && pages.length === 1 && pages[0] === page) { "
        "const beforeNavigationUrl = page.url(); try { await page.goto(exactUrl, { waitUntil: 'domcontentloaded', timeout: 10000 }); } "
        "catch (error) { const moved = page.isClosed() || page.url() !== beforeNavigationUrl; return { ok: false, available: false, "
        "reason: moved ? 'open_site_result_unknown' : 'open_site_navigation_failed', ...(moved ? { needs_readback: true } : {}), "
        "error: String(error.message || error).slice(0, 300), steps }; } "
        "if (page.isClosed() || new URL(page.url()).href !== exactUrl) return { ok: false, available: false, reason: 'open_site_navigation_unverified', steps }; "
        "matches = [page]; } "
        "if (matches.length !== 1) { const openUrls = Array.from(new Set(pages.map(p => safeOriginPath(p.url())).filter(Boolean))).slice(0, 8); "
        "return { ok: false, available: false, reason: matches.length ? 'ambiguous_target_url' : 'target_tab_unavailable', open_urls: openUrls, steps }; } "
        "const targetPage = matches[0]; const matchedHref = new URL(targetPage.url()).href; let writeAttempted = false; "
        "if (task.pageKey) { const key = Symbol.for('auto-computer.page'); "
        "if (task.resumePage && targetPage[key] !== task.pageKey) return {ok:false,reason:'continuation_page_changed',steps}; "
        "if (!task.resumePage) targetPage[key] = task.pageKey; } "
        "const samePage = () => !targetPage.isClosed() && (() => { try { return new URL(targetPage.url()).href === exactUrl; } catch { return false; } })(); "
        "const fail = (reason, needsReadback = writeAttempted) => ({ ok: false, reason, steps, ...(needsReadback ? { needs_readback: true } : {}) }); "
        + aria_helper +
        "if (!samePage()) return fail('target_tab_url_mismatch'); "
        "try { await targetPage.waitForLoadState('domcontentloaded', { timeout: 5000 }); "
        "await targetPage.locator('body').waitFor({ state: 'attached', timeout: 2000 }); } "
        "catch (error) { return fail(samePage() ? 'target_page_not_ready' : 'page_url_changed'); } "
        "if (!samePage()) return fail('page_url_changed'); "
        "for (let i = 0; i < task.actions.length; i++) { const action = task.actions[i]; "
        "if (!samePage()) return fail('page_url_changed'); let surface = targetPage; "
        "if (action.frame) { try { const iframe = targetPage.locator(action.frame); const n = await iframe.count(); "
        "if (n !== 1) return fail(n ? 'ambiguous_frame' : 'frame_unavailable'); "
        "const handle = await iframe.elementHandle({timeout:2000}); const frame = await handle?.contentFrame(); "
        "if (!frame || new URL(frame.url()).origin !== expected.origin) return fail('frame_origin_unverified'); "
        "surface = frame; if (!samePage()) return fail('page_url_changed'); "
        "} catch { return fail('frame_unavailable'); } } "
        "const root = (action.scope || (action.op === 'inspect' ? action.selector : null)) ? surface.locator(action.scope || action.selector) : surface; "
        "if (action.op === 'inspect') { try { if (action.scope || action.selector) { const scopeCount = await root.count(); if (scopeCount !== 1) return fail(scopeCount ? 'ambiguous_scope' : 'scope_unavailable'); } "
        "if (action.format === 'aria') { const unavailable = reason => ({...fail(reason),hint:'Use inspect format controls'}); "
        "if (typeof root.ariaSnapshotJSON !== 'function') return unavailable('aria_snapshot_unavailable'); "
        "let snapshot; try { snapshot = await root.ariaSnapshotJSON({mode:'default'}); } catch { return unavailable('aria_snapshot_failed'); } "
        "if (!snapshot || typeof snapshot !== 'object') return unavailable('aria_snapshot_invalid'); "
        "const data = ariaInspect(snapshot,action.filter || '',action.limit || 20); if (!samePage()) return fail('page_url_changed'); "
        "steps.push({op:action.op,format:'aria',items:data.items,count:data.items.length,truncated:data.truncated}); continue; } "
        "const nodes = await root.locator('button,a[href],input:not([type=hidden]):not([type=password]),textarea,select,[role],[contenteditable=true]').evaluateAll((els, cfg) => { "
        "const out = []; for (const el of els) { if (!(el instanceof Element) || !el.getClientRects().length || getComputedStyle(el).visibility === 'hidden') continue; "
        "const tag = el.tagName.toLowerCase(), type = (el.getAttribute('type') || '').toLowerCase(); if (type === 'password' || type === 'hidden') continue; "
        "let role = el.getAttribute('role') || ({button:'button',a:'link',input:({checkbox:'checkbox',radio:'radio',submit:'button',button:'button',search:'searchbox'})[type] || 'textbox',textarea:'textbox',select:'combobox'})[tag] || ''; "
        "if (!role) continue; const lab = el.labels && el.labels.length ? Array.from(el.labels).map(x => x.innerText || x.textContent || '').join(' ').trim() : ''; "
        "const labelled = (el.getAttribute('aria-labelledby') || '').split(/\\s+/).map(id => document.getElementById(id)?.innerText || '').join(' '); "
        "const name = String(el.getAttribute('aria-label') || labelled || lab || el.getAttribute('title') || (tag === 'button' || tag === 'a' ? el.innerText : '') || '').replace(/\\s+/g,' ').trim().slice(0,160); "
        "const row = {role, name, enabled: !el.disabled && el.getAttribute('aria-disabled') !== 'true'}; "
        "if (['checkbox','radio','switch'].includes(role)) row.checked = !!el.checked || el.getAttribute('aria-checked') === 'true'; if (!cfg.filter || (role+' '+name).toLowerCase().includes(cfg.filter.toLowerCase())) out.push(row); if (out.length > cfg.limit) break; } "
        "return {items:out.slice(0,cfg.limit), total:out.length}; }, {filter:action.filter || '',limit:action.limit || 20}); "
        "if (!samePage()) return fail('page_url_changed'); steps.push({op:action.op, items:nodes.items, count:nodes.items.length, truncated:nodes.total>nodes.items.length}); continue; } catch(error) { steps.push({op:action.op,ok:false,error:String(error.message || error).slice(0,300)}); return fail('action_failed',writeAttempted); } } "
        "try { if (action.scope) { const n = await root.count(); if (n !== 1) return fail(n ? 'ambiguous_scope' : 'scope_unavailable'); if (!samePage()) return fail('page_url_changed'); } "
        "const target = action.selector ? (action.scope || action.frame ? root.locator(action.selector) : targetPage.locator(action.selector)) : action.role ? root.getByRole(action.role, {name:action.name, exact:action.exact !== false}) : root.getByLabel(action.label, {exact:action.exact !== false}); const options = { timeout: 3000 }; "
        "if (action.op === 'click') { const popup = await target.evaluate(el=>{"
        "const link=el.closest('a[href],area[href]'); const dest=link?.target || el.formTarget || el.form?.target || "
        "((link || el.form) && el.ownerDocument.querySelector('base[target]')?.target); "
        "return !!((dest && dest.toLowerCase()!=='_self') || el.type==='file'); }, null,options); "
        "if (popup === true) return fail('would_open_window'); if (!samePage()) return fail('page_url_changed'); "
        "writeAttempted = true; await target.click(options); } else if (action.op === 'fill') { writeAttempted = true; await target.fill(action.value, options); } "
        "else if (action.op === 'select') { writeAttempted = true; await target.selectOption(action.value, options); } else if (action.op === 'check') { writeAttempted = true; await target.check(options); } "
        "else if (action.op === 'uncheck') { writeAttempted = true; await target.uncheck(options); } "
        "else if (action.op === 'wait_for') { const minC = action.min_count || 1; "
        "await target.nth(minC-1).waitFor({state:'attached',timeout:action.timeout_ms || 3000}); "
        "if (!samePage()) return fail('page_url_changed'); const cnt = await target.count(); if (cnt < minC) return fail('target_changed'); "
        "steps.push({ op: action.op, count: cnt }); continue; } "
        "else if (action.op === 'read_list') { const list = await target.evaluateAll((els, cfg) => ({total:els.length,items:els.slice(0, cfg.limit).map(el => { "
        "if (el instanceof HTMLInputElement && el.type.toLowerCase() === 'password') return { text: '[password value hidden]' }; "
        "const link = el.matches && el.matches('a[href]') ? el : el.querySelector('a[href]'); "
        "const row = { text: (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, cfg.textLimit) }; "
        "if (link && link.href) row.href = String(link.href).slice(0, 1024); "
        "const ttl = link ? (link.innerText || link.getAttribute('title') || '').replace(/\\s+/g, ' ').trim().slice(0, 160) : ''; "
        "if (ttl && !row.text.includes(ttl)) row.title = ttl; return row; })}), { limit: action.limit || 10, textLimit: action.text_limit || 240 }); const items = list.items; "
        "if (!samePage()) return fail('page_url_changed'); steps.push({ op: action.op, count: items.length, items, ...(list.total>items.length ? {truncated:true,total:list.total} : {}) }); continue; } "
        "else if (action.op === 'read') { const readAs = action.as || 'text'; "
        "if (readAs === 'count') { const cnt = await target.count(); if (!samePage()) return fail('page_url_changed'); steps.push({ op: action.op, count: cnt }); continue; } "
        "if (readAs === 'attribute') { const value = await target.evaluate((el, attr) => { "
        "const type = String(el.getAttribute('type') || '').toLowerCase(); const autocomplete = String(el.getAttribute('autocomplete') || '').toLowerCase(); "
        "if (el.hidden || type === 'hidden' || type === 'password' || autocomplete.includes('password')) return '[redacted]'; "
        "const v = el.getAttribute(attr); return v === null ? null : String(v).slice(0, 2000); }, action.attribute, options); "
        "if (!samePage()) return fail('page_url_changed'); steps.push({ op: action.op, attribute: action.attribute, value }); continue; } "
        "const text = await target.evaluate((el, cfg) => { "
        "const type = String(el.getAttribute('type') || '').toLowerCase(); const autocomplete = String(el.getAttribute('autocomplete') || '').toLowerCase(); "
        "if (el.hidden || type === 'hidden' || type === 'password' || autocomplete.includes('password')) return '[redacted]'; "
        "if ((typeof HTMLInputElement !== 'undefined' && el instanceof HTMLInputElement) || (typeof HTMLTextAreaElement !== 'undefined' && el instanceof HTMLTextAreaElement)) return el.value.slice(0, cfg.limit); "
        "return (el.innerText || el.textContent || '').trim().slice(0, cfg.limit); }, {limit:action.text_limit || 2000}, options); "
        "if (!samePage()) return fail('page_url_changed'); steps.push({ op: action.op, text: String(text).slice(0, action.text_limit || 2000) }); continue; } "
        "steps.push({ op: action.op, ok: true }); "
        "} catch (error) { steps.push({ op: action.op, ok: false, attempted: writeAttempted && ['click','fill','select','check','uncheck'].includes(action.op), error: String(error.message || error).slice(0, 300) }); return fail('action_failed', writeAttempted); } "
        "if (!samePage()) return fail('page_url_changed'); } "
        "const result = { ok: true, available: true, verified_url: matchedHref, page_changed: !samePage(), "
        "target_tab_verified: true, active_tab_verified: targetPage === page, steps }; "
        "if (task.read_summary && samePage()) { result.title = await targetPage.title(); "
        "result.summary = (await targetPage.locator('body').innerText({ timeout: 3000 }).catch(() => '')).slice(0, 1200); } if (!samePage()) return fail('page_url_changed'); return result; }"
    )


def _run_code_result(output: str) -> dict[str, Any]:
    try:
        value = json.loads(output)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Playwright CLI returned invalid run-code JSON") from exc
    if not isinstance(value, dict) or not isinstance(value.get("ok"), bool):
        raise RuntimeError("Playwright CLI returned an unsupported run-code result")
    return value


def run_task(raw_args: Any) -> dict[str, Any]:
    use_bindings = isinstance(raw_args, dict) and isinstance(raw_args.get("actions"), list) and any(
        isinstance(action, dict) and ("binding" in action or "remember_as" in action)
        for action in raw_args["actions"]
    )
    if use_bindings:
        import browser_bindings
        args = _validate(browser_bindings.prepare(raw_args))
    else:
        args = _validate(raw_args)
    args["keep_session"] = raw_args.get("keep_session", False)
    args["finish_page"] = raw_args.get("finish_page", False)
    if not isinstance(args["keep_session"], bool):
        raise ValueError("keep_session must be a boolean")
    for key, size in (("continuation", 32), ("delta_base", 16)):
        if key in raw_args:
            value = raw_args[key]
            if not isinstance(value, str) or len(value) != size or not re.fullmatch("[0-9a-f]+", value):
                raise ValueError(f"invalid {key} identifier")
            args[key] = value
    request_id = raw_args.get("_request_id") if isinstance(raw_args, dict) else None
    if request_id is None:
        request_id = uuid.uuid4().hex
    if not isinstance(request_id, str) or not sessions.SESSION_RE.fullmatch(request_id):
        raise ValueError("_request_id must be a session-safe request identifier")
    browser, profile = args["browser"], args["profile"]
    timeout_ms = raw_args.get("total_timeout_ms", 60000)
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or not 1 <= timeout_ms <= 120000:
        raise ValueError("total_timeout_ms must be an integer between 1 and 120000")
    started = time.monotonic()
    deadline = started + timeout_ms / 1000
    with sessions._session_scope_lock(browser, profile, timeout_ms) as lock_acquired:
        if not lock_acquired:
            return {"ok": False, "available": False, "reason": "profile_session_busy", "profile_verified": False}
        lease, reason = continuation.resume(args)
        # An extension ticket has no Playwright owner. Only the same installation
        # may resume it, never a different profile or a new Playwright page.
        if not lease and reason in (None, "continuation_expired") and (
                sessions.get_auto_computer_home() / "secrets" / f"quiet-{browser}.dpapi").is_file():
            import quiet_bridge
            with sessions._window_events() as observed:
                before = sessions._window_snapshot(sessions._browser_exe(browser))
                native = quiet_bridge.try_task(args, deadline)
                if native is not None:
                    after = sessions._window_snapshot(sessions._browser_exe(browser))
                    state = "changed" if observed(before, after) else sessions._background_window_status(before, after)
                    native.update(background_window_status=state, elapsed_ms=round((time.monotonic()-started)*1000, 2))
                    if use_bindings and native.get("ok") and state == "preserved":
                        try:
                            saved = browser_bindings.save_verified(raw_args, native)
                            if saved:
                                native["saved_bindings"] = saved
                        except (OSError, ValueError):
                            native["binding_save_failed"] = True
                    return native
        if reason:
            return {"ok": False, "reason": reason, "action_started": False, "steps": []}
        args["_lease"] = lease
        if lease or args["keep_session"]:
            args["_page_key"] = lease["chain"] if lease else uuid.uuid4().hex
        result = None
        try:
            with sessions._window_events() as events:
                result = _run_task_locked(args, request_id, deadline, events)
            if result.get("available") is False and not result.get("ok"):
                result["background_only"] = True
            if "session_reused" in result:
                result["elapsed_ms"] = round((time.monotonic() - started) * 1000, 2)
            if use_bindings and result.get("ok"):
                try:
                    saved = browser_bindings.save_verified(raw_args, result)
                    if saved:
                        result["saved_bindings"] = saved
                    if len(saved) < sum("remember_as" in action for action in raw_args["actions"]):
                        result["binding_save_failed"] = True
                except (OSError, ValueError):
                    result["binding_save_failed"] = True
            return result
        finally:
            if not result or not result.get("continuation"):
                sessions._clear_owner(browser, profile, request_id)


def _run_task_locked(args: dict[str, Any], request_id: str, deadline: float, events) -> dict[str, Any]:
    browser, profile, url = args["browser"], args["profile"], args["url"]
    managed_session = sessions._default_session(browser, profile)
    pre_action_timeout = {"ok": False, "available": False, "reason": "timeout",
                          "action_started": False, "steps": []}
    if time.monotonic() >= deadline:
        return pre_action_timeout
    cli_version = _cli_version()
    if cli_version is None or cli_version < MIN_DAILY_CLI:
        return {
            "ok": False, "available": False, "browser": browser, "profile": profile, "url": url,
            "blockers": ["unsupported_or_unverified_playwright_cli_version"],
            "playwright_cli_version": ".".join(map(str, cli_version)) if cli_version else None,
            "minimum_playwright_cli_version": ".".join(map(str, MIN_DAILY_CLI)),
        }
    lease = args.get("_lease")
    if lease:
        live = sessions._find_session(sessions._cli_list(), managed_session, browser, profile)
        if not live or live.get("conflict") or not live.get("attached") or not live.get("compatible"):
            return {"ok": False, "action_started": False, "reason": "continuation_session_lost", "steps": []}
        status = {"session_reusable": True}
    else:
        status = sessions._status(browser, profile, managed_session)
    if time.monotonic() >= deadline:
        return pre_action_timeout
    base = {"browser": browser, "profile": profile, "url": url}
    reusable = bool(status.get("session_reusable"))
    candidates = [item for item in status.get("open_browser_sessions", [])
                  if isinstance(item, dict) and item.get("profile") and str(item["profile"]).casefold() == profile.casefold()
                  and item.get("attached") and item.get("compatible")
                  and sessions.SESSION_RE.fullmatch(str(item.get("name", "")))]
    if not reusable and len(candidates) > 1:
        return {"ok": False, "available": False, "reason": "ambiguous_profile_session", "action_started": False}
    custom = candidates[0] if candidates else None
    if not reusable and not custom and not status.get("supports_native_background_flag"):
        return {
            **base,
            "ok": False,
            "available": False,
            "blockers": ["unsupported_browser_version_for_background_attach"],
            "profile_verified": False,
            "active_tab_verified": False,
            "reason": "unsupported_browser_version_for_background_attach",
            "action_started": False,
        }
    if not (reusable or custom or status.get("can_reconnect_in_background")):
        return {
            **base,
            "ok": False,
            "available": False,
            "blockers": status.get("blockers", []),
            "profile_verified": False,
            "active_tab_verified": False,
            "reason": "daily_browser_attach_unavailable",
            "action_started": False,
        }

    read_only = all(action["op"] in {"read", "read_list", "wait_for", "inspect"} for action in args["actions"])
    open_site_fast = bool(args["open_site"] and read_only)
    allow_new_blank = bool(args["open_site"] and not reusable and not custom)
    code = _task_code(url, args["actions"], args["read_summary"], open_site=open_site_fast and allow_new_blank,
                      page_key=args.get("_page_key") if not custom or reusable else None, resume_page=bool(lease))
    navigate_code = _task_code(url, [], False, open_site=allow_new_blank) if args["open_site"] and not open_site_fast else None
    if (not reusable and not custom) or (lease and lease.get("owned_page")):
        import browser_pages
        chain = args.get("_page_key", request_id)
        start = None if lease else int(time.time()*1000)
        if navigate_code:
            navigate_code = browser_pages.wrap(navigate_code, chain=chain, start_ms=start,
                                               keep=False, finish=False, write=False, navigation=True)
        code = browser_pages.wrap(code, chain=chain, start_ms=None if navigate_code else start,
                                  keep=args.get("keep_session", False), finish=args.get("finish_page", False),
                                  write=not read_only)
    if len(subprocess.list2cmdline([str(sessions.CLI), code])) > 30_000:
        raise ValueError("Browser action batch exceeds the Windows command line limit. Use a smaller batch.")
    if navigate_code and len(subprocess.list2cmdline([str(sessions.CLI), navigate_code])) > 30_000:
        raise ValueError("Browser navigation command exceeds the Windows command line limit")

    attached = False
    result: dict[str, Any] | None = None
    phase = "navigation" if navigate_code else "actions"
    window_checks: list[str] = []

    def take_window_snapshot() -> dict[str, Any] | None:
        try:
            return sessions._window_snapshot(sessions._browser_exe(browser))
        except Exception:
            return None

    def check_window_boundary() -> dict[str, Any] | None:
        after = take_window_snapshot()
        window_checks.append(sessions._background_window_status(before_attach, after))
        if events(before_attach, after):
            window_checks.append("changed")
        return after

    def combined_window_status() -> str:
        if "changed" in window_checks:
            return "changed"
        if "unavailable" in window_checks:
            return "unavailable"
        if "preserved" in window_checks:
            return "preserved"
        return "unavailable"

    try:
        before_attach = take_window_snapshot()
        if lease and lease.get("windows"):
            window_checks.append(sessions._background_window_status({"browser_windows": lease["windows"]}, before_attach))
            if not lease.get("browser_foreground") and (before_attach or {}).get("foreground_is_browser"):
                window_checks.append("changed")
        if reusable:
            session = managed_session
            sessions._write_owner(browser, profile, request_id, session, detachable=True)
            attach = {"ok": True, "session_reusable": True}
            attached = True
        elif custom:
            session = str(custom["name"])
            attach = {"ok": True, "session_reusable": True, "session_verified": True}
        else:
            session = managed_session
            # Record the scoped target before attach: the CLI can time out after
            # attaching but before returning, so cancellation cleanup must know
            # which managed session it may safely inspect.
            sessions._write_owner(browser, profile, request_id, session, detachable=True)
            attach = sessions._reconnect(browser, profile, session, strict_foreground=True, status=status)
            attached = bool(attach.get("session_verified"))
        if attach.get("background_window_status"):
            window_checks.append(str(attach["background_window_status"]))
        if attach.get("foreground_check") == "changed":
            window_checks.append("changed")
        check_window_boundary()
        if not attach.get("ok"):
            result = {
                **base,
                "ok": False,
                "available": False,
                "blockers": attach.get("blockers", [attach.get("error", "daily browser attach was not verified")]),
                "profile_verified": bool(attach.get("session_verified")),
                "background_window_status": combined_window_status(),
                "active_tab_verified": False,
                "reason": "daily_browser_attach_unavailable",
                "action_started": False,
            }
            return result

        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                result = pre_action_timeout
                return result
            if "changed" in window_checks:
                result = {**base, "ok": False, "available": False,
                          "reason": "background_window_state_changed_before_actions",
                          "action_started": False, "background_window_status": "changed"}
                return result
            if open_site_fast:
                phase = "navigation"
            if navigate_code:
                nav_output = _command(session, "--raw", "run-code", navigate_code, timeout=min(15, remaining))
                nav_result = _run_code_result(nav_output)
                check_window_boundary()
                if not nav_result.get("ok"):
                    result = {
                        **nav_result,
                        **base,
                        "profile_verified": bool(attach.get("session_verified") or attach.get("session_reusable")),
                        "action_started": False,
                        "background_window_status": combined_window_status(),
                    }
                    return result
            if not open_site_fast:
                phase = "actions"
            if not navigate_code:
                check_window_boundary()
            if "changed" in window_checks:
                result = {
                    **base,
                    "ok": False,
                    "available": False,
                    "reason": "background_window_state_changed_before_actions",
                    "action_started": False,
                    "needs_readback": False,
                    "profile_verified": bool(attach.get("session_verified") or attach.get("session_reusable")),
                    "background_window_status": "changed",
                }
                return result
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                result = pre_action_timeout
                return result
            output = _command(session, "--raw", "run-code", code, timeout=min(40, remaining))
            run_result = _run_code_result(output)
            check_window_boundary()
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            check_window_boundary()
            result = {"ok": False, "available": False,
                      "reason": "open_site_result_unknown" if phase == "navigation" else "task_result_unknown",
                      "needs_readback": True, "steps": [], "result_unknown": True}
            if phase == "navigation":
                result["action_started"] = False
            return result
        result = {
            **run_result,
            "profile_verified": bool(attach.get("session_verified") or attach.get("session_reusable")),
            "target_tab_verified": bool(run_result.get("target_tab_verified")),
            "active_tab_verified": bool(run_result.get("active_tab_verified")),
            "session_reused": bool(attach.get("session_reusable")),
            "background_window_status": combined_window_status(),
        }
        args["_owned_page"] = bool(result.pop("owned_page", False))
        return result
    finally:
        if result and result.get("ok") and result.get("target_tab_verified") and not result.get("page_changed"):
            view = continuation.project_inspect(args, result) if lease or args.get("keep_session") else None
            if attached and args.get("keep_session") and "changed" not in window_checks and not result.get("needs_readback"):
                try:
                    ticket = continuation.retain(args, request_id, before_attach, view)
                except OSError:
                    result["continuation_unavailable"] = True
                else:
                    result.update(continuation=ticket, idle_seconds=continuation.IDLE_SECONDS, detached=False)
                    if view:
                        result["steps"][-1]["view_id"] = view["id"]
                    attached = False
        if attached:
            try:
                try:
                    detach_result = sessions._detach(browser, profile, session, close_blank_tabs=False, owner_request_id=request_id)
                finally:
                    check_window_boundary()
                if result is not None:
                    result["detached"] = bool(detach_result.get("ok"))
                    result["background_window_status"] = combined_window_status()
                    if not detach_result.get("ok"):
                        result["detach_error"] = detach_result.get("error", "detach was not verified")
            except Exception as exc:
                if result is not None:
                    result["detached"] = False
                    result["background_window_status"] = combined_window_status()
                    result["detach_error"] = str(exc)[:300]


def main() -> None:
    configure_utf8_stdio()
    try:
        args = json.load(sys.stdin)
        emit_json(run_task(args), 0)
    except Exception as exc:
        emit_json({"ok": False, "available": False, "error": str(exc)[:500]}, 1)


if __name__ == "__main__":
    main()
