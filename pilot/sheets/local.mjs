export function isSheet(url) {
  return /^https:\/\/docs\.google\.com\/spreadsheets\/(?:u\/\d+\/)?d\/[\w-]{1,160}(?:[/?#]|$)/.test(url);
}

// Chrome serializes this function and runs it in the extension's isolated world.
// No messaging, storage, file content, text inputs, or document identifiers.
export function inspectShare(command) {
  if (location.origin !== "https://docs.google.com" ||
      !/^\/spreadsheets\/(?:u\/\d+\/)?d\/[\w-]{1,160}(?:[/?#]|$)/.test(location.pathname))
    return "Open a Google Sheet first.";
  const old = globalThis.argusLocalCheck;
  if (command === "status") return old?.status || "";
  if (command === "cancel") { old?.clear(); return "Cancelled"; }
  if (command !== "start" || document.hidden) return "Keep the Sheet in view.";
  old?.clear();
  const box = document.createElement("button");
  box.type = "button";
  box.style.cssText = "position:fixed;bottom:22px;right:24px;z-index:2147483647;background:#006b5e;color:white;padding:14px 18px;border:2px solid white;border-radius:10px;font:600 14px system-ui;cursor:pointer;box-shadow:0 4px 20px #152b4344";
  const end = Date.now() + 60000;
  let interval, expiry;
  function clear() {
    clearInterval(interval);
    clearTimeout(expiry);
    document.removeEventListener("click", click, true);
    document.removeEventListener("visibilitychange", visibility);
    window.removeEventListener("pagehide", clear);
    box.remove();
    if (globalThis.argusLocalCheck === state) delete globalThis.argusLocalCheck;
  }
  const state = {status:"Waiting for Share", clear};
  globalThis.argusLocalCheck = state;
  function visibility() { if (document.hidden) clear(); }
  function finish(status) {
    clearInterval(interval);
    document.removeEventListener("click", click, true);
    state.status = status;
    box.textContent = "Argus · " + status + " · Dismiss";
    expiry = setTimeout(clear, 60000);
  }
  function tick() {
    if (!box.isConnected || document.hidden) return clear();
    const left = Math.ceil((end - Date.now()) / 1000);
    if (left <= 0) return finish("No Share click detected");
    box.textContent = "Argus · Click Share · " + left + "s · Cancel";
  }
  function click(e) {
    if (!e.isTrusted || e.target === box) return;
    if (Date.now() >= end || document.hidden || !box.isConnected) return tick();
    const el = e.target.closest?.('#docs-share-button,button,[role="button"]');
    if (!el || el.closest('[role="dialog"],[aria-modal="true"],dialog')) return;
    const share = el.closest("#docs-share-button") || el.querySelector("#docs-share-button");
    const label = el.getAttribute("aria-label") || el.getAttribute("data-tooltip") || "";
    if (share || /^Share(?:$|[.,:])/i.test(label.trim()) ||
        (!label && el.textContent.trim() === "Share")) finish("Share click detected");
  }
  box.onclick = clear;
  document.documentElement.append(box);
  interval = setInterval(tick, 500);
  tick();
  document.addEventListener("click", click, true);
  document.addEventListener("visibilitychange", visibility);
  window.addEventListener("pagehide", clear);
  return state.status;
}
