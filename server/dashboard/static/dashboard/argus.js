/* Argus dashboard behaviour: off-canvas menu, screenshot lightbox, auto-submitting date picker.
   Every feature degrades to plain links and forms without JavaScript. */
(function () {
  "use strict";

  function setNav(open) {
    var button = document.querySelector("[data-nav-toggle]");
    if (!button) return;
    document.body.classList.toggle("nav-open", open);
    button.setAttribute("aria-expanded", open ? "true" : "false");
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
