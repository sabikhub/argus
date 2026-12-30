import {isSheet, inspectShare} from "./local.mjs";
const result = document.querySelector("#result");
const start = document.querySelector("#start");
try {
  const [tab] = await chrome.tabs.query({active:true, currentWindow:true});
  if (!tab || tab.incognito || !isSheet(tab.url)) {
    result.textContent = "Open a Google Sheet in a regular browser tab first.";
  } else {
    const run = async command => {
      const [frame] = await chrome.scripting.executeScript({
        target:{tabId:tab.id}, func:inspectShare, args:[command]
      });
      return frame.result;
    };
    const status = await run("status");
    result.textContent = status || "Ready. Listening starts only when you press Start.";
    const command = status === "Waiting for Share" ? "cancel" : "start";
    if (command === "cancel") start.textContent = "Cancel check";
    start.disabled = false;
    start.onclick = async () => {
      start.disabled = true;
      try {
        const state = await run(command);
        if (state === "Waiting for Share" || state === "Cancelled") return window.close();
        result.textContent = state;
      } catch {
        result.textContent = "The tab changed. Reopen this check on the Sheet.";
      }
    };
  }
} catch {
  result.textContent = "Cannot access this tab. Open the Sheet and try again.";
}

import {guard} from "./guard.mjs";
const byId = id => document.getElementById(id);
const feedback = byId("feedback");
async function setupProtection() {
  const [tab] = await chrome.tabs.query({active:true, currentWindow:true});
  if (!tab || tab.incognito || !isSheet(tab.url)) return;
  async function run(command, options = {}) {
    const [frame] = await chrome.scripting.executeScript({
      target:{tabId:tab.id}, func:guard, args:[{command, ...options}]
    });
    return frame.result;
  }
  const active = await run("status");
  byId("setup").hidden = active;
  byId("running").hidden = !active;
  byId("protect").disabled = false;
  feedback.textContent = active ? "Protection active in this tab." : "Get a code from Protection in the admin dashboard.";
  const {desktop} = await chrome.storage.session.get("desktop");
  if (!active && desktop && desktop.expires > Date.now()) {
    byId("code").value = desktop.code;
    byId("code").parentElement.hidden = true;
    feedback.textContent = "Connected to " + desktop.company + " / " + desktop.label +
      ". Check this matches the Windows app before starting.";
  } else if (desktop && desktop.expires <= Date.now()) {
    await chrome.storage.session.remove("desktop");
  }
  byId("protect").onclick = async () => {
    const code = byId("code").value.trim();
    if (!/^[\w-]{43}$/.test(code)) return feedback.textContent = "Check the PC code.";
    byId("protect").disabled = true;
    try {
      const policy = await chrome.runtime.sendMessage({code,body:{action:"policy"}});
      if (!policy || policy.error) {
        byId("code").parentElement.hidden = false;
        return feedback.textContent = "Reconnect Sheets from the Windows app or check your PC code.";
      }
      if (policy.seconds > 1800 && !window.confirm("Protect this Sheet for up to " +
          Math.ceil(Math.min(policy.seconds, 28800) / 60) + " minutes? You can stop at any time.")) return;
      const state = await run("start",{policy,code});
      if (state === "Started") window.close();
      else feedback.textContent = state;
    } catch { feedback.textContent = "Unable to start. Reopen this tab."; }
    finally { byId("protect").disabled = false; }
  };
  byId("review").onclick = async () => {
    feedback.textContent = await run("check",{input:byId("emails").value});
  };
  byId("stop").onclick = async () => { await run("stop"); window.close(); };
}
setupProtection().catch(() => { feedback.textContent = "Cannot access this tab."; });
