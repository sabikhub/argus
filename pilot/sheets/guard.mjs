// Serialized by executeScript. Session state stays in this isolated world.
export function guard({command, policy, code, input}) {
  const current = () => location.origin === "https://docs.google.com" &&
    location.pathname.match(/^\/spreadsheets\/(?:u\/\d+\/)?d\/([\w-]{1,160})(?:\/|$)/)?.[1];
  const source = current();
  if (!source) return "Open a Sheet first.";
  const old = globalThis.argusProtection;
  if (command === "status") return !!old;
  if (command === "stop") { old?.stop(); return "Stopped"; }
  if (command === "check") return old?.check(input) || "Start protection first.";
  if (command !== "start" || !policy?.sheets.includes(source) || policy.seconds < 1)
    return "This Sheet is outside the policy or the code expired.";
  old?.stop();
  const end = Date.now() + Math.min(policy.seconds, 28800) * 1000;
  const box = document.createElement("div");
  box.style.cssText = "position:fixed;bottom:12px;left:12px;max-width:390px;background:#143650;color:white;padding:12px;border-radius:8px;z-index:2147483647;font:14px/1.45 system-ui";
  const status = document.createElement("div");
  const stopButton = document.createElement("button");
  stopButton.textContent = "Stop protection";
  stopButton.onclick = stop;
  box.append(status, stopButton);
  document.documentElement.append(box);
  let timer, message = "Review sharing recipients before sending.", offline = false;
  const queue = [];
  let nextCheck = Date.now() + 30000;
  let busy = false, stopped = false, shareUntil = 0, lost = false;
  function stop() {
    if (stopped) return;
    stopped = true;
    clearInterval(timer);
    for (const type of ["copy","cut","keydown","click"]) window.removeEventListener(type, handle, true);
    window.removeEventListener("pagehide", stop);
    box.remove();
    delete globalThis.argusProtection;
  }
  function refresh() {
    if (stopped) return;
    if (Date.now() >= end || current() !== source || !box.isConnected) return stop();
    status.textContent = "Argus · " + policy.label + " · " + Math.ceil((end-Date.now())/60000) +
      " min · Copy " + (policy.block ? "blocked" : "warnings") + " · " + message +
      (offline ? " Reporting interrupted." : "") + (queue.length ? " Pending: " + queue.length : "") +
      (lost ? " Some reports failed." : "");
  }
  async function flush() {
    if (busy || stopped || (!queue.length && Date.now() < nextCheck)) return;
    busy = true;
    try {
      do {
        const event = queue[0];
        const response = await chrome.runtime.sendMessage({code, body:event || {action:"sheets_status"}});
        if (!response || response.error === "offline" || response.error >= 500) throw Error();
        if (response.error === 403) return stop();
        if (response.error) lost = true;
        if (event) queue.shift();
        nextCheck = Date.now() + 30000;
        offline = false;
      } while (queue.length && !stopped);
    } catch { offline = true; }
    finally { busy = false; refresh(); }
  }
  function record(action, recipients = []) {
    if (queue.length < 100) queue.push({id:crypto.randomUUID(), source, action, recipients});
    else lost = true;
    refresh();
    void flush();
  }
  function review(action, recipients) {
    const unknown = recipients.filter(email => !policy.approved.includes(email));
    message = !recipients.length ? "Recipients unverified. Check manually." :
      unknown.length ? "Warning · " + unknown.length + " unlisted recipient(s)." :
      "All " + recipients.length + " observed addresses are listed.";
    record(action, recipients);
    return message;
  }
  function check(value) {
    const list = [...new Set(value.trim().toLowerCase().split(/[,;\s]+/))];
    if (list.length > 50 || list.some(v => v.length > 254 ||
        !/^[a-z0-9_+%-]+(?:\.[a-z0-9_+%-]+)*@[a-z0-9-]+(?:\.[a-z0-9-]+)+$/.test(v)))
      return "Enter 1–50 email addresses only.";
    return review("recipient_check", list);
  }
  function handle(e) {
    if (!e.isTrusted || stopped) return;
    if (Date.now() >= end || current() !== source || !box.isConnected) return stop();
    if (e.type !== "click") {
      let action = e.type;
      if (action === "keydown") {
        if (!(e.ctrlKey || e.metaKey) || e.altKey || !["KeyC","KeyX"].includes(e.code) || !policy.block) return;
        action = e.code === "KeyC" ? "copy" : "cut";
      }
      if (policy.block) {
        e.preventDefault();
        e.stopImmediatePropagation();
        if (e.repeat) return;
      }
      message = policy.block ? "Copy or cut prevented here." : "Confidential Sheet. Do not share copied data.";
      record(action);
      return;
    }
    const el = e.target.closest?.('#docs-share-button,button,[role="button"],[role="menuitem"],[role="option"]');
    if (!el || box.contains(el)) return;
    const dialog = el.closest('[role="dialog"],[aria-modal="true"],dialog');
    const label = (el.getAttribute("aria-label") || el.getAttribute("data-tooltip") || el.textContent).trim();
    if (!dialog && (el.closest("#docs-share-button") || /^Share(?:$|[.,:])/i.test(label))) {
      shareUntil = Date.now() + 120000;
      message = "Share opened. If recipients are hidden, check them in the extension.";
      record("share_open");
      return;
    }
    if (!dialog || Date.now() > shareUntil) return;
    if (/^Anyone with the link$/i.test(label)) return record("public_link");
    if (/^Remove access$/i.test(label)) return record("remove_attempt");
    if (!/^(Send|Share|Save changes)$/i.test(label)) return;
    // Only marked recipient chips. Never inspect input fields, notes or cell contents.
    const recipients = new Set();
    let incomplete = false;
    for (const chip of dialog.querySelectorAll("[data-email],[email],[data-hovercard-id]")) {
      if (!chip.getClientRects().length || chip.closest('[aria-hidden="true"],[role="listbox"],[role="option"]')) continue;
      const address = (chip.dataset.email || chip.getAttribute("email") || chip.dataset.hovercardId || "").trim().toLowerCase();
      if (address.length <= 254 && /^[a-z0-9_+%-]+(?:\.[a-z0-9_+%-]+)*@[a-z0-9-]+(?:\.[a-z0-9-]+)+$/.test(address))
        recipients.add(address);
      else incomplete = true;
    }
    review("send_attempt", incomplete || recipients.size > 50 ? [] : [...recipients]);
    shareUntil = 0;
  }
  globalThis.argusProtection = {stop, check};
  for (const type of ["copy","cut","keydown","click"]) window.addEventListener(type, handle, true);
  window.addEventListener("pagehide", stop);
  timer = setInterval(() => { refresh(); void flush(); }, 5000);
  record("guard_started");
  return "Started";
}
