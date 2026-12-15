const field = id => document.getElementById(id);
const say = text => { field("status").textContent = text; };
(async () => {
  const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
  if (!tab || tab.incognito || !/^https?:\/\//.test(tab.url || "")) return say("请从普通网页打开此面板。");
  const url = new URL(tab.url);
  field("site").textContent = url.origin;
  const permission = {origins:[url.protocol+"//"+url.hostname+"/*"]};
  const state = async () => {
    const allowed = await chrome.permissions.contains(permission);
    field("revoke").disabled = !allowed;
    field("allow").textContent = allowed ? "重新连接" : "允许本站";
    field("allow").disabled = false;
    return allowed;
  };
  const status = async () => {
    const r = await chrome.runtime.sendMessage({type:"status"});
    say(r.ready ? "此浏览器已连接。" : "尚未连接。请先运行本机授权脚本，再点允许或重新连接。");
  };
  field("allow").onclick = async () => {
    try {
      if (!await chrome.permissions.request(permission)) return say("未授予访问权限。");
      const r = await chrome.runtime.sendMessage({type:"pair"});
      await state();
      say(r.ready ? "本站已授权，后台连接就绪。" : "连接未成功。检查本机授权脚本和所选浏览器配置。");
    } catch { say("授权未完成，请核对浏览器的扩展权限。"); }
  };
  field("revoke").onclick = async () => {
    await chrome.permissions.remove(permission);
    say(await state() ? "请在浏览器的扩展设置中收回访问权限。" : "已撤销本站权限。");
  };
  await state();
  await status();
})().catch(() => say("请重新打开授权面板。"));
