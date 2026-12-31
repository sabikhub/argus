// The PC code stays in extension storage that pages and content scripts cannot read.
const API = "https://argus.nexityservices.com/api/pilot/";
chrome.storage.local.setAccessLevel({accessLevel:"TRUSTED_CONTEXTS"});

const post = async (route, body, code) => {
  const res = await fetch(API + route, {
    method:"POST", credentials:"omit", redirect:"error", cache:"no-store",
    headers:{"Content-Type":"application/json", ...(code && {Authorization:"Bearer " + code})},
    body:JSON.stringify(body), signal:AbortSignal.timeout(7000)
  });
  return res.ok ? res.json() : {error:res.status};
};

async function relay(body) {
  const {desktop} = await chrome.storage.local.get("desktop");
  if (!desktop) return {error:403};
  // The last policy keeps protection on while the server is unreachable.
  const cached = () => {
    const seconds = Math.floor((desktop.expires - Date.now()) / 1000);
    return body.action === "policy" && desktop.policy && seconds > 0 ? {...desktop.policy, seconds} : null;
  };
  let reply;
  try { reply = await post("protection", body, desktop.code); }
  catch { return cached() || {error:"offline"}; }
  if (reply.error === 403) await chrome.storage.local.remove("desktop");
  else if (reply.error >= 500) return cached() || reply;
  else if (!reply.error && body.action === "policy")
    await chrome.storage.local.set({desktop:{...desktop, policy:reply, expires:Date.now() + reply.seconds*1000}});
  return reply;
}

async function connect(ticket) {
  const {code, error} = await post("redeem", {ticket});
  if (error) throw Error();
  const policy = await post("protection", {action:"policy"}, code);
  if (policy.error) throw Error();
  await chrome.storage.local.set({desktop:{code, policy, expires:Date.now() + policy.seconds*1000}});
  for (const tab of await chrome.tabs.query({url:"https://docs.google.com/spreadsheets/*"}))
    chrome.tabs.sendMessage(tab.id, "argus-connected").catch(() => {});
  return {ok:true, company:policy.company, label:policy.label};
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || sender.frameId !== 0 || sender.tab?.incognito) return;
  if (message.body && /^https:\/\/docs\.google\.com\/spreadsheets\//.test(sender.url)) {
    relay(message.body).then(reply, () => reply({error:"offline"}));
  } else if (sender.url?.split("#")[0] === "https://argus.nexityservices.com/connect-sheets" &&
             /^[\w-]{43}$/.test(message.ticket)) {
    connect(message.ticket).then(reply, () => reply({ok:false}));
  } else return;
  return true;
});
