// Only the popup and our isolated, top-level Sheet guard can submit a report.
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id ||
      !(sender.url === chrome.runtime.getURL("check.html") ||
        (sender.frameId === 0 && /^https:\/\/docs\.google\.com\/spreadsheets\//.test(sender.url)))) return;
  fetch("https://argus.nexityservices.com/api/pilot/protection", {
    method:"POST", credentials:"omit", redirect:"error", cache:"no-store",
    headers:{"Content-Type":"application/json", Authorization:"Bearer " + message.code},
    body:JSON.stringify(message.body), signal:AbortSignal.timeout(7000)
  }).then(async response => reply(response.ok ? await response.json() : {error:response.status}))
    .catch(() => reply({error:"offline"}));
  return true;
});
