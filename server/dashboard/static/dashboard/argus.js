/* Argus dashboard behaviour: off-canvas menu, screenshot lightbox, auto-submitting date picker, timeline seek.
   Every feature degrades to plain links and forms without JavaScript. */
(function () {
  "use strict";

  /* While the off-canvas menu is open, the page behind it (main content and the top bar, except the
     menu button) is inert: no focus, clicks or screen-reader browsing reach it. */
  function behindNav(button) {
    var nodes = [];
    var main = document.querySelector("#main");
    if (main) nodes.push(main);
    var bar = document.querySelector(".topbar");
    if (bar) {
      Array.prototype.forEach.call(bar.children, function (child) {
        if (child !== button && !child.contains(button)) nodes.push(child);
      });
    }
    return nodes;
  }

  function setNav(open) {
    var button = document.querySelector("[data-nav-toggle]");
    if (!button) return;
    document.body.classList.toggle("nav-open", open);
    button.setAttribute("aria-expanded", open ? "true" : "false");
    behindNav(button).forEach(function (node) {
      if (open) node.setAttribute("inert", "");
      else node.removeAttribute("inert");
    });
    if (open) {
      var first = document.querySelector("#sidebar a");
      if (first) first.focus();
    } else {
      button.focus();
    }
  }

  function openLightbox(link) {
    var dialog = document.getElementById("lightbox");
    if (!dialog || typeof dialog.showModal !== "function") return false;
    var caption = link.getAttribute("data-caption") || "";
    var img = dialog.querySelector("img");
    img.src = link.getAttribute("href");
    img.alt = caption;
    dialog.querySelector("[data-lightbox-caption]").textContent = caption;
    dialog.showModal();
    return true;
  }

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (target.closest("[data-nav-toggle]")) {
      setNav(!document.body.classList.contains("nav-open"));
      return;
    }
    if (target.closest("[data-nav-close]")) {
      setNav(false);
      return;
    }
    // Copy buttons (the one-time enrolment token). Without the clipboard API (plain http) the text is
    // selected instead, so it can be copied by hand.
    var copy = target.closest("[data-copy]");
    if (copy) {
      var source = document.querySelector(copy.getAttribute("data-copy"));
      if (!source) return;
      var select = function () { window.getSelection().selectAllChildren(source); };
      var done = function () { copy.textContent = copy.getAttribute("data-copied") || copy.textContent; };
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(source.textContent.trim()).then(done, select);
      } else {
        select();
      }
      return;
    }
    // Day timeline: a pointer click opens the recording at the exact moment clicked. Keyboard and no-JS
    // users follow the segment link (its start) or the "Watch" links in the events table.
    var seekBar = target.closest("[data-seek-url]");
    if (seekBar && event.detail > 0) {
      var rect = seekBar.getBoundingClientRect();
      var dayStart = parseFloat(seekBar.getAttribute("data-day-start"));
      var dayEnd = parseFloat(seekBar.getAttribute("data-day-end"));
      if (rect.width > 0 && dayEnd > dayStart) {
        var share = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
        event.preventDefault();
        window.location.assign(seekBar.getAttribute("data-seek-url") + "?at=" + Math.floor(dayStart + share * (dayEnd - dayStart)));
        return;
      }
    }
    var shot = target.closest("[data-lightbox]");
    if (shot && openLightbox(shot)) {
      event.preventDefault();
      return;
    }
    var dialog = target.closest("dialog.lightbox");
    if (dialog && (target === dialog || target.closest("[data-lightbox-close]"))) {
      dialog.close();
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && document.body.classList.contains("nav-open")) {
      setNav(false);
    }
  });

  document.addEventListener("change", function (event) {
    var input = event.target;
    if (input.matches("[data-autosubmit]") && input.form && input.value) {
      input.form.requestSubmit();
      return;
    }
    // Alerts list: "select all on this page" ticks every alert checkbox in the same form.
    if (input.matches("[data-check-all]") && input.form) {
      Array.prototype.forEach.call(input.form.querySelectorAll('input[type="checkbox"][name="ids"]'), function (box) {
        box.checked = input.checked;
      });
    }
  });
  // Keep the roster in place when the overview refreshes.
  var overview = document.getElementById("overview-live");
  if (overview) {
    var rosterScroll = 0;
    overview.addEventListener("htmx:beforeSwap", function () {
      var roster = overview.querySelector(".roster");
      rosterScroll = roster ? roster.scrollTop : 0;
    });
    overview.addEventListener("htmx:afterSwap", function () {
      var roster = overview.querySelector(".roster");
      if (roster) roster.scrollTop = rosterScroll;
    });
  }

  // Forms with data-confirm (deleting an alert rule) ask first. Without JS they submit directly.
  document.addEventListener("submit", function (event) {
    var question = event.target.getAttribute && event.target.getAttribute("data-confirm");
    if (question && !window.confirm(question)) {
      event.preventDefault();
    }
  });
})();
