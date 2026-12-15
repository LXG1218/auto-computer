const field = id => document.getElementById(id);
const say = text => { field("status").textContent = text; };
const allSites = {origins:["http://*/*", "https://*/*"]};
let globalAllowed = false;
let sitePermission = null;
let siteAllowed = false;

async function getSitePermission() {
  const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
  if (!tab || tab.incognito || !/^https?:\/\//.test(tab.url || "")) return null;
  const url = new URL(tab.url);
  field("site").textContent = `当前网页 ${url.origin}`;
  return {origins:[`${url.protocol}//${url.hostname}/*`]};
}

async function refresh() {
  globalAllowed = await chrome.permissions.contains(allSites);
  field("allowAll").disabled = false;
  field("revokeAll").disabled = !globalAllowed;
  field("allowAll").textContent = globalAllowed ? "重新连接" : "允许所有网站";
  field("siteAccess").hidden = globalAllowed;

  if (!globalAllowed) {
    siteAllowed = false;
    sitePermission = await getSitePermission();
    if (sitePermission) {
      siteAllowed = await chrome.permissions.contains(sitePermission);
      field("revoke").disabled = !siteAllowed;
      field("allow").textContent = siteAllowed ? "重新连接" : "允许本站";
      field("allow").disabled = false;
    } else {
      field("site").textContent = "当前页面不支持单站授权。";
      field("allow").disabled = true;
      field("revoke").disabled = true;
    }
  }

  const connection = await chrome.runtime.sendMessage({type:"status"});
  if (globalAllowed && connection?.ready) say("所有网站已授权，后台连接就绪。");
  else if (globalAllowed) say("所有网站已授权，后台尚未就绪。运行本机脚本后点“重新连接”。");
  else if (siteAllowed && connection?.ready) say("当前网站已授权，后台连接就绪。");
  else if (siteAllowed) say("当前网站已授权，后台尚未就绪。运行本机脚本后点“重新连接”。");
  else say(connection?.ready ? "本机已连接，请选择访问范围。" : "首次授权时请确认浏览器账号。");
}

field("allowAll").onclick = () => {
  if (globalAllowed) {
    chrome.runtime.sendMessage({type:"pair"}).then(async result => {
      await refresh();
      if (!result?.ready) say("所有网站已授权，后台连接未就绪。运行本机脚本后点“重新连接”。");
    }).catch(() => say("所有网站已授权，后台连接未就绪。运行本机脚本后点“重新连接”。"));
    return;
  }
  // Keep the permission request in the click handler so Chrome can show its native prompt.
  chrome.runtime.sendMessage({type:"allSitesIntent"}).catch(() => {});
  const request = chrome.permissions.request(allSites);
  request.then(async granted => {
    if (!granted) return say("未授予所有网站权限。");
    const confirmed = await chrome.permissions.contains(allSites);
    if (!confirmed) return say("浏览器未确认所有网站权限。");
    try {
      const result = await chrome.runtime.sendMessage({type:"pair"});
      await refresh();
      if (!result?.ready) say("所有网站已授权，后台连接未就绪。运行本机脚本后点“重新连接”。");
    } catch {
      say("所有网站已授权，后台连接未就绪。运行本机脚本后点“重新连接”。");
    }
  }).catch(() => say("授权失败，请检查浏览器扩展权限设置后重试。"));
};

field("revokeAll").onclick = async () => {
  try {
    await chrome.permissions.remove(allSites);
    await refresh();
    say(globalAllowed ? "全站授权仍有效，请检查扩展设置。" : "已撤销全站授权。单独授予的网站权限可能仍保留。");
  } catch {
    say("撤销失败，请在浏览器扩展设置中检查网站权限。");
  }
};

field("allow").onclick = async () => {
  try {
    const permission = sitePermission;
    if (!permission) return say("当前页面不支持单站授权。");
    if (siteAllowed) {
      const result = await chrome.runtime.sendMessage({type:"pair"});
      say(result?.ready ? "当前网站已授权，后台连接就绪。" : "当前网站已授权，后台未就绪。运行本机脚本后点“重新连接”。");
      return;
    }
    const request = chrome.permissions.request(permission);
    const granted = await request;
    if (!granted) return say("未授予当前网站权限。");
    const confirmed = await chrome.permissions.contains(permission);
    if (!confirmed) return say("浏览器未确认当前网站权限。");
    const result = await chrome.runtime.sendMessage({type:"pair"});
    field("revoke").disabled = false;
    field("allow").textContent = "重新连接";
    siteAllowed = true;
    say(result?.ready ? "当前网站已授权，后台连接就绪。" : "当前网站已授权，后台未就绪。运行本机脚本后点“重新连接”。");
  } catch {
    say("授权失败，请检查浏览器扩展权限设置后重试。");
  }
};

field("revoke").onclick = async () => {
  try {
    const permission = sitePermission;
    if (!permission) return say("当前页面不支持单站授权。");
    await chrome.permissions.remove(permission);
    const stillAllowed = await chrome.permissions.contains(permission);
    siteAllowed = stillAllowed;
    field("allow").textContent = stillAllowed ? "重新连接" : "允许本站";
    field("revoke").disabled = !stillAllowed;
    say(stillAllowed ? "当前网站权限仍保留。" : "已撤销当前网站权限。");
  } catch {
    say("撤销失败，请在浏览器扩展设置中检查网站权限。");
  }
};

refresh().catch(() => say("无法读取授权状态，请重新打开授权面板。"));
