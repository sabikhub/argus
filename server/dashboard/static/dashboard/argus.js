/* Argus dashboard behaviour: off-canvas menu, screenshot lightbox, auto-submitting date picker.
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
    }
  });
})();
