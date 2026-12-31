// Only loaded on the dedicated, top-level Argus connection page.
// The URL contains a single-use 60-second ticket, never the PC key.
(async () => {
  const ticket = location.hash.slice(1);
  if (window !== top || !/^[\w-]{43}$/.test(ticket)) return;
  history.replaceState(null, "", location.pathname);
  const result = document.querySelector("#result");
  result.textContent = "Connecting this browser to Argus Pilot…";
  try {
    const response = await chrome.runtime.sendMessage({ticket});
    if (!response?.ok) throw Error();
    result.textContent = "Connected to " + response.company + " / " + response.label +
      ". Google Sheets are now protected automatically. You can close this tab.";
  } catch {
    result.textContent = "Connection expired or unavailable. Click Connect Sheets in the Windows app again.";
  }
})();
