// Executed by chrome.scripting in the isolated world of the exact, granted site.
function quietAction(expected, action, until, owner) {
  const fail = reason => ({ok:false,reason});
  if (location.href !== expected || Date.now() >= until) return fail("page_changed_or_expired");
  if (owner) {
    const key = Symbol.for("auto-computer.quiet");
    if (action.op === "_claim" || action.op === "_observe") {
      const created = action.op === "_claim";
      if (created && (globalThis[key] || !document.hidden)) return fail("already_claimed");
      if (!globalThis[key]) {
        for (const type of ["pointerdown","keydown","input","paste","drop","visibilitychange"]) {
          addEventListener(type, event => {
            if (event.isTrusted && (type !== "visibilitychange" || !document.hidden)) globalThis[key].touched = true;
          }, true);
        }
      }
      globalThis[key] = {owner, created, touched:false};
      return {ok:true};
    }
    const state = globalThis[key];
    if (state?.owner !== owner || state.touched || (state.created && !document.hidden)) return fail("page_taken_over");
    if (action.op === "_release") return {ok:state.created};
  }
  if (action.op === "_summary") return {ok:true,title:document.title.slice(0,200),summary:(document.body?.innerText || "").slice(0,1200)};
  let doc = document;
  if (action.frame) {
    const frames = document.querySelectorAll(action.frame);
    if (frames.length !== 1) return fail(frames.length ? "ambiguous_frame" : "frame_unavailable");
    const child = frames[0].contentDocument;
    if (!child || child.location.origin !== location.origin) return fail("frame_origin_unverified");
    doc = child;
  }
  const controls = "input,textarea,button,select,a[href],[role],[contenteditable=true]";
  const role = el => el.getAttribute("role") || ({BUTTON:"button",A:"link",TEXTAREA:"textbox",
    SELECT:el.multiple?"listbox":"combobox",INPUT:({checkbox:"checkbox",radio:"radio",button:"button",
    submit:"button",search:"searchbox"})[el.type] || "textbox"})[el.tagName] || "";
  const clean = text => String(text || "").replace(/\s+/g," ").trim();
  const name = el => clean(el.getAttribute("aria-label") || (el.getAttribute("aria-labelledby") || "")
    .split(/\s+/).map(id=>doc.getElementById(id)?.textContent || "").join(" ").trim()
    || Array.from(el.labels || [], l=>l.textContent).join(" ") || el.title || el.innerText);
  const sensitive = el => el.hidden || ["password","hidden"].includes(el.type) ||
    /password|one-time-code|cc-number|cc-csc/i.test(el.autocomplete || "");
  const shown = el => el.getClientRects().length && getComputedStyle(el).visibility !== "hidden";
  let root = doc;
  const scope = action.scope || (action.op === "inspect" && action.selector);
  if (scope) {
    const nodes = doc.querySelectorAll(scope);
    if (nodes.length !== 1) return fail(nodes.length ? "ambiguous_scope" : "scope_unavailable");
    root = nodes[0];
  }
  const op = action.op;
  if (op === "inspect") {
    const items = [];
    for (const el of root.querySelectorAll(controls)) {
      if (sensitive(el) || !shown(el)) continue;
      const item = {name:name(el).slice(0,160),role:role(el),enabled:!el.matches(":disabled,[aria-disabled=true]")};
      if (!(item.role+" "+item.name).toLowerCase().includes((action.filter || "").toLowerCase())) continue;
      if (items.length >= action.limit) return {ok:true,op,items,count:items.length,truncated:true};
      items.push(item);
    }
    return {ok:true,op,items,count:items.length,truncated:false};
  }
  const nodes = action.selector ? root.querySelectorAll(action.selector) :
    [...root.querySelectorAll(controls)].filter(el => {
      if (action.role && role(el) !== action.role) return false;
      const key = action.label || action.name;
      if (action.label && !el.labels?.length && !el.hasAttribute("aria-label") && !el.hasAttribute("aria-labelledby")) return false;
      return action.exact === false ? name(el).includes(key) : name(el) === key;
    });
  if (op === "wait_for") return nodes.length >= action.min_count ? {ok:true,op,count:nodes.length} : fail("not_ready");
  if (op === "read" && action.as === "count") return {ok:true,op,count:nodes.length};
  const text = el => sensitive(el) ? "[redacted]" : String(el.matches("input,textarea") ? el.value :
    (el.innerText || el.textContent || "").trim()).slice(0,action.text_limit);
  if (op === "read_list") {
    const items = Array.from(nodes).slice(0,action.limit).map(el => {
      const row = {text:text(el)}, link = el.matches("a[href]") ? el : el.querySelector("a[href]");
      if (link && !sensitive(el)) row.href = link.href.slice(0,1024);
      return row;
    });
    return {ok:true,op,items,count:items.length,...(items.length<nodes.length?{truncated:true,total:nodes.length}:{})};
  }
  if (nodes.length !== 1) return fail(nodes.length ? "ambiguous_target" : "target_unavailable");
  const el = nodes[0];
  if (op === "read") {
    if (action.as === "attribute") return {ok:true,op,attribute:action.attribute,
      value:sensitive(el)?"[redacted]":el.getAttribute(action.attribute)?.slice(0,2000) ?? null};
    return {ok:true,op,text:text(el)};
  }
  if (sensitive(el) || !shown(el) || el.matches(":disabled,[aria-disabled=true],[readonly]") ||
      el.closest("[inert]") || el.ownerDocument !== doc) return fail("target_not_actionable");
  if (location.href !== expected || Date.now() >= until) return fail("page_changed_or_expired");
  if (op === "check" || op === "uncheck") {
    if (el.type !== "checkbox" && el.type !== "radio") return fail("not_checkable");
    if (el.checked !== (op === "check")) el.click();
    if (el.checked !== (op === "check")) return {...fail("check_unverified"),attempted:true};
  } else if (op === "fill" || op === "select") {
    if (op === "fill" ? !el.matches("textarea,input:not([type=file]):not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=button])")
                      : !el.matches("select:not([multiple])")) return fail("unsupported_field");
    if (op === "select" && !Array.from(el.options).some(o=>!o.disabled && o.value === action.value)) return fail("option_unavailable");
    const view = doc.defaultView;
    const proto = el.matches("textarea") ? view.HTMLTextAreaElement.prototype :
      el.matches("select") ? view.HTMLSelectElement.prototype : view.HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, action.value);
    el.dispatchEvent(new Event("input",{bubbles:true}));
    el.dispatchEvent(new Event("change",{bubbles:true}));
    if (!el.isConnected || el.value !== action.value) return {...fail("value_unverified"),attempted:true};
  } else if (op === "click") {
    const link = el.closest("a[href],area[href]");
    const destination = link?.target || el.formTarget || el.form?.target ||
      ((link || el.form) && doc.querySelector("base[target]")?.target);
    if ((destination && destination.toLowerCase() !== "_self") || el.type === "file")
      return fail("would_open_window");
    el.click();
  } else return fail("unsupported_action");
  return {ok:true,op};
}
