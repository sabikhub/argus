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

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || sender.frameId !== 0 ||
      sender.tab?.incognito || sender.url?.split("#")[0] !== "https://argus.nexityservices.com/connect-sheets" ||
      !/^[\w-]{43}$/.test(message.ticket)) return;
  const post = async (route, body, headers = {}) => {
    const res = await fetch("https://argus.nexityservices.com/api/pilot/" + route, {
      method:"POST", credentials:"omit", redirect:"error", cache:"no-store",
      headers:{"Content-Type":"application/json", ...headers},
      body:JSON.stringify(body), signal:AbortSignal.timeout(7000)
    });
    if (!res.ok) throw Error();
    return res.json();
  };
  (async () => {
    const {code} = await post("redeem", {ticket:message.ticket});
    const {company,label,seconds} = await post("protection", {action:"policy"}, {Authorization:"Bearer " + code});
    await chrome.storage.session.set({desktop:{company,label,code,expires:Date.now()+seconds*1000}});
    reply({ok:true,company,label});
  })().catch(() => reply({ok:false}));
  return true;
});
