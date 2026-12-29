// Only loaded on the dedicated, top-level Argus connection page.
// The URL contains a single-use 60-second ticket, never the PC key.
(async () => {
  const ticket = location.hash.slice(1);
  if (window !== top || !/^[\w-]{43}$/.test(ticket)) return;
  history.replaceState(null, "", location.pathname);
  const result = document.querySelector("#result");
  try {
    const response = await chrome.runtime.sendMessage({ticket});
    if (!response?.ok) throw Error();
    result.textContent = "Connected to " + response.company + " / " + response.label +
      ". Open your approved Sheet, select the Argus extension and agree to start protection.";
  } catch {
    result.textContent = "Connection expired or unavailable. Click Connect Sheets in the Windows app again.";
  }
})();
