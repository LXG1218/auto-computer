"use strict";

function createTaskPageTracker(cdp, rootId, onOwnedTarget = () => {}) {
  const owned = new Set([rootId]);
  let closed = false;
  const addDescendants = (infos) => {
    // Target.getTargets is unordered. Walk the opener graph from known roots only.
    const children = new Map();
    for (const info of infos || []) {
      if (info.type !== "page" || !info.targetId || !info.openerId) continue;
      if (!children.has(info.openerId)) children.set(info.openerId, []);
      children.get(info.openerId).push(info.targetId);
    }
    for (const id of owned) for (const child of children.get(id) || []) {
      if (owned.has(child)) continue;
      owned.add(child);
      onOwnedTarget(child);
    }
  };
  const onCreated = (params) => addDescendants(params && params.targetInfo ? [params.targetInfo] : []);
  cdp.onEvent("Target.targetCreated", onCreated);

  return {
    owned,
    async close() {
      if (closed) return;
      closed = true;
      const sent = new Set();
      const closeOnce = async targetId => {
        const reply = await cdp.command("Target.closeTarget", {targetId}, undefined, 800).catch(() => null);
        if (reply && reply.success !== false) sent.add(targetId);
      };
      try {
        // An ordered protocol reply drains queued events without a timer per page.
        for (let pass = 0; pass < 3; pass++) {
          const result = await cdp.command("Target.getTargets", {}, undefined, 800).catch(() => null);
          addDescendants(result?.targetInfos);
          const children = [...owned].reverse().filter(id => id !== rootId && !sent.has(id));
          if (pass && !children.length && sent.has(rootId)) break;
          await Promise.all(children.map(closeOnce));
          if (!sent.has(rootId)) await closeOnce(rootId);
        }
      } finally {
        cdp.offEvent("Target.targetCreated", onCreated);
      }
    },
  };
}

module.exports = { createTaskPageTracker };
