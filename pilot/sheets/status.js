const {desktop} = await chrome.storage.local.get("desktop");
document.getElementById("feedback").textContent = desktop && desktop.expires > Date.now()
  ? "Protected. " + desktop.policy.company + " · " + desktop.policy.label + ". Google Sheets are monitored automatically."
  : "Not connected. Administrator: open Argus Pilot on this PC and choose Connect Sheets.";
