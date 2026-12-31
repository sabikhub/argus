// Starts and stops protection without any employee action.
(() => {
  async function sync() {
    let policy;
    try { policy = await chrome.runtime.sendMessage({body:{action:"policy"}}); }
    catch { return; } // The extension was reloaded or removed.
    if (policy?.error === 403) return guard({command:"stop"});
    if (!policy || policy.error) return;
    guard({command:"start", policy});
  }
  void sync();
  setInterval(sync, 30000);
  chrome.runtime.onMessage.addListener(message => { if (message === "argus-connected") void sync(); });
})();
