// Runs in the extension's isolated world on every Sheet. The PC code never reaches this file.
function guard({command, policy}) {
  const current = () => location.origin === "https://docs.google.com" &&
    location.pathname.match(/^\/spreadsheets\/(?:u\/\d+\/)?d\/([\w-]{1,160})(?:\/|$)/)?.[1];
  const source = current();
  if (!source) return "Open a Sheet first.";
  const old = globalThis.argusProtection;
  if (command === "status") return !!old;
  if (command === "stop") { old?.stop(); return "Stopped"; }
  if (command !== "start") return "Unknown command.";
  if (!(policy?.all || policy?.sheets.includes(source)) || policy.seconds < 1) {
    old?.stop(); // An unassigned Sheet stops being blocked without a reload.
    return "This Sheet is outside the policy or the connection ended.";
  }
  // Rule changes apply in place, so queued reports are not lost.
  if (old?.source === source) { Object.assign(old.policy, policy); return "Started"; }
  old?.stop();
  const end = Date.now() + Math.min(policy.seconds, 604800) * 1000;
  const box = document.createElement("div");
  box.style.cssText = "position:fixed;bottom:12px;left:12px;max-width:min(320px,calc(100vw - 24px));box-sizing:border-box;background:white;color:#172438;padding:6px 10px;border:1px solid #dfe5ee;border-radius:10px;box-shadow:0 3px 16px #17243826;z-index:2147483647;font:13px/1.4 system-ui";
  const header = document.createElement("div");
  header.style.cssText = "font-weight:600";
  header.textContent = "Argus · Monitoring active";
  const status = document.createElement("div");
  status.setAttribute("role", "status");
  status.style.cssText = "color:#485970;margin-top:4px";
  box.append(header, status);
  document.documentElement.append(box);
  let timer, message = "", messageUntil = 0, offline = false;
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
    const text = [Date.now() < messageUntil ? message : "", offline ? "Reporting interrupted." : "",
      lost ? "Some reports failed." : ""].filter(Boolean).join(" ");
    status.hidden = !text;
    if (status.textContent !== text) status.textContent = text;
  }
  async function flush() {
    if (busy || stopped || (!queue.length && Date.now() < nextCheck)) return;
    busy = true;
    try {
      do {
        const event = queue[0];
        const response = await chrome.runtime.sendMessage({body:event || {action:"sheets_status"}});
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
    messageUntil = Date.now() + 15000;
    message = !recipients.length ? "Recipients unverified. Check manually." :
      unknown.length ? "Warning · " + unknown.length + " unlisted recipient(s)." :
      "All " + recipients.length + " observed addresses are listed.";
    record(action, recipients);
    return message;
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
      messageUntil = Date.now() + 8000;
      message = policy.block ? "Copy or cut is blocked." : "Copy reported to your administrator.";
      record(action);
      return;
    }
    const el = e.target.closest?.('#docs-share-button,button,[role="button"],[role="menuitem"],[role="option"]');
    if (!el || box.contains(el)) return;
    const dialog = el.closest('[role="dialog"],[aria-modal="true"],dialog');
    const label = (el.getAttribute("aria-label") || el.getAttribute("data-tooltip") || el.textContent).trim();
    if (!dialog && (el.closest("#docs-share-button") || /^Share(?:$|[.,:])/i.test(label))) {
      shareUntil = Date.now() + 120000;
      messageUntil = Date.now() + 8000;
      message = "Sharing is reported to your administrator.";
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
  globalThis.argusProtection = {stop, source, policy};
  for (const type of ["copy","cut","keydown","click"]) window.addEventListener(type, handle, true);
  window.addEventListener("pagehide", stop);
  timer = setInterval(() => { refresh(); void flush(); }, 5000);
  record("guard_started");
  return "Started";
}
