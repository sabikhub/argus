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
