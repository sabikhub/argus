/* Argus recordings player: speed buttons (1-16x), the event strip under the video (click to seek; the current
   event is highlighted and kept in view inside the strip), the ?t= start time, monitor switching at the same
   moment, auto-advance to the next segment of the same monitor, and recovery from an expired media URL.
   App names and window titles are typed on the monitored PC: the DOM is built with createElement,
   textContent and setAttribute only, never from HTML strings. */
(function () {
  "use strict";

  var RATE_KEY = "argus.playbackRate";
  var RATES = ["1", "2", "4", "8", "16"];
  var PX_PER_SECOND = 4;
  var MAX_RETRIES = 2;

  function storedRate() {
    try {
      var rate = window.sessionStorage.getItem(RATE_KEY);
      return RATES.indexOf(rate) >= 0 ? rate : "1";
    } catch (e) {
      return "1";
    }
  }

  function storeRate(rate) {
    try {
      window.sessionStorage.setItem(RATE_KEY, rate);
    } catch (e) {
      /* Storage blocked (private mode): the speed resets on the next segment. */
    }
  }

  function clock(seconds) {
    var s = Math.max(0, Math.floor(seconds));
    var m = Math.floor(s / 60);
    s = s % 60;
    return m + ":" + (s < 10 ? "0" : "") + s;
  }

  function safeCategory(value) {
    return /^[a-z]+$/.test(value || "") ? value : "neutral";
  }

  function describe(ev) {
    var text = clock(ev.offset_s) + " · " + (ev.app || "?");
    if (ev.title) text += " — " + ev.title;
    else if (ev.domain) text += " — " + ev.domain;
    return text;
  }

  function setup(root) {
    var video = root.querySelector("video");
    var strip = root.querySelector("[data-event-strip]");
    var track = root.querySelector("[data-event-track]");
    var playhead = root.querySelector("[data-playhead]");
    var caption = root.querySelector("[data-now-event]");
    if (!video || !strip || !track) return;

    var total = parseFloat(root.getAttribute("data-duration")) || 0;
    var segmentStart = parseFloat(root.getAttribute("data-segment-start")) || 0;
    var resumeAt = parseFloat(root.getAttribute("data-t")) || 0;
    var nextUrl = root.getAttribute("data-next-url");
    var events = [];
    var nodes = [];
    var current = -1;
    var retries = 0;

    // preload="none": until the first play there is no metadata, so the position comes from the server-side
    // start time (data-t) or a pre-play click, never from video.duration or a loaded file.
    function position() {
      return video.readyState >= 1 ? video.currentTime : resumeAt || video.currentTime;
    }

    function applyRate(rate) {
      video.defaultPlaybackRate = parseFloat(rate);
      video.playbackRate = parseFloat(rate);
      storeRate(rate);
      Array.prototype.forEach.call(root.querySelectorAll("[data-speed]"), function (button) {
        button.setAttribute("aria-pressed", button.getAttribute("data-speed") === rate ? "true" : "false");
      });
    }

    function render(list) {
      events = list;
      nodes = [];
      if (!total) return;
      track.style.width = Math.max(total * PX_PER_SECOND, strip.clientWidth) + "px";
      list.forEach(function (ev, i) {
        var button = document.createElement("button");
        var label = describe(ev);
        button.type = "button";
        button.className = "ev cat-" + safeCategory(ev.category);
        button.style.left = (ev.offset_s * 100) / total + "%";
        button.style.width = (ev.duration_s * 100) / total + "%";
        button.title = label;
        button.setAttribute("aria-label", label);
        button.setAttribute("data-index", String(i));
        track.appendChild(button);
        nodes.push(button);
      });
    }

    function show(index) {
      if (index === current) return;
      if (current >= 0 && nodes[current]) {
        nodes[current].classList.remove("is-current");
        nodes[current].removeAttribute("aria-current");
      }
      current = index;
      if (index < 0 || !nodes[index]) {
        if (caption) caption.textContent = "";
        return;
      }
      var node = nodes[index];
      node.classList.add("is-current");
      node.setAttribute("aria-current", "true");
      if (caption) caption.textContent = describe(events[index]);
      // Scroll the strip itself; scrollIntoView could also scroll the page.
      var left = node.offsetLeft;
      var right = left + node.offsetWidth;
      if (left < strip.scrollLeft || right > strip.scrollLeft + strip.clientWidth) {
        strip.scrollLeft = Math.max(0, left - strip.clientWidth / 3);
      }
    }

    function sync() {
      var t = position();
      if (playhead && total) playhead.style.left = Math.min(100, (t * 100) / total) + "%";
      var found = -1;
      for (var i = 0; i < events.length; i++) {
        if (t >= events[i].offset_s && t < events[i].offset_s + events[i].duration_s) found = i;
      }
      show(found);
    }

    function seekTo(seconds) {
      var end = isFinite(video.duration) && video.duration > 0 ? video.duration : total;
      var target = Math.max(0, Math.min(seconds, end));
      if (video.readyState < 1) resumeAt = target; // applied on loadedmetadata, after Play
      video.currentTime = target;
      sync();
    }

    function play() {
      // With preload="none" nothing is fetched until play(), so autoplay and the retry must call it.
      var played = video.play();
      if (played && played.catch) played.catch(function () {});
    }

    function onMetadata() {
      applyRate(storedRate());
      // A start point past the end of the file (the server's length can differ slightly) opens near the end
      // instead of being dropped.
      if (resumeAt > 0) {
        video.currentTime = isFinite(video.duration) ? Math.min(resumeAt, Math.max(0, video.duration - 0.1)) : resumeAt;
      }
      resumeAt = 0;
    }

    track.addEventListener("click", function (event) {
      var button = event.target.closest("[data-index]");
      if (button) {
        seekTo(events[parseInt(button.getAttribute("data-index"), 10)].offset_s);
        return;
      }
      var rect = track.getBoundingClientRect();
      if (rect.width > 0 && total) seekTo(((event.clientX - rect.left) / rect.width) * total);
    });

    Array.prototype.forEach.call(root.querySelectorAll("[data-speed]"), function (button) {
      button.addEventListener("click", function () {
        applyRate(button.getAttribute("data-speed"));
      });
    });

    // Switching monitor keeps the moment: t there = this segment's start + position here - that segment's start.
    Array.prototype.forEach.call(root.querySelectorAll("[data-switch-start]"), function (link) {
      link.addEventListener("click", function () {
        var other = parseFloat(link.getAttribute("data-switch-start"));
        if (!isFinite(other)) return;
        var url = new URL(link.getAttribute("href"), window.location.href);
        url.searchParams.set("t", String(Math.max(0, Math.floor(segmentStart + position() - other))));
        link.setAttribute("href", url.pathname + url.search);
      });
    });

    video.addEventListener("loadedmetadata", onMetadata);
    video.addEventListener("timeupdate", sync);
    video.addEventListener("seeked", sync);
    video.addEventListener("ended", function () {
      if (!nextUrl) return;
      window.location.assign(nextUrl + (nextUrl.indexOf("?") >= 0 ? "&" : "?") + "autoplay=1");
    });
    // The presigned URL lives 5 minutes. If it expires mid-playback, ask the audited redirect for a fresh one
    // and carry on from the same moment.
    // Playback is back: a later expiry gets the full retry budget again.
    video.addEventListener("playing", function () {
      retries = 0;
    });
    video.addEventListener("error", function () {
      if (retries >= MAX_RETRIES) return;
      retries += 1;
      resumeAt = video.currentTime || resumeAt;
      video.setAttribute("src", video.getAttribute("src"));
      video.load();
      play();
    });

    applyRate(storedRate());
    if (video.readyState >= 1) onMetadata();
    if (resumeAt > 0 && video.readyState < 1) {
      try {
        video.currentTime = resumeAt; // default start position; onMetadata sets it again for browsers that ignore this
      } catch (e) {
        /* Not allowed before metadata: onMetadata does it. */
      }
    }
    if (root.hasAttribute("data-autoplay")) play();

    fetch(root.getAttribute("data-events-url"), { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(function (data) {
        if (data.duration_s) total = data.duration_s;
        render(Array.isArray(data.events) ? data.events : []);
        sync();
      })
      .catch(function () {
        strip.hidden = true;
      });
  }

  document.addEventListener("DOMContentLoaded", function () {
    Array.prototype.forEach.call(document.querySelectorAll("[data-player]"), setup);
  });
})();
