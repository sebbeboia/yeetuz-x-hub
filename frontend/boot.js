/* YEETUZ-X Hub — boot intro.
 *
 * Plays a short, self-contained startup sequence (progress bar + a few scripted
 * log lines), then fades the boot overlay out and reveals the dashboard,
 * handing off to app.js's initDashboard(). Pure timers + DOM — no I/O, no CDN.
 * If anything goes wrong it fails open: the dashboard is revealed regardless so
 * the kiosk never gets stuck on a splash screen.
 */

"use strict";

(function () {
  var BOOT_LINES = [
    "[ok] power rail .............. WALL",
    "[ok] satellites ............. probing",
    "[ok] esp8266 ................ link up",
    "[ok] flipper ................ link up",
    "[ok] live monitor ........... armed-safe",
    "[ok] operator console ....... ready",
  ];

  var STEP_MS = 230; // per log line
  var HOLD_MS = 350; // pause after the bar fills before reveal

  function reveal() {
    var boot = document.getElementById("boot");
    var app = document.getElementById("app");
    if (boot) boot.classList.add("boot--done");
    if (app) {
      app.classList.add("app--ready");
      app.setAttribute("aria-hidden", "false");
    }
    if (typeof window.__yxInitDashboard === "function") {
      try {
        window.__yxInitDashboard();
      } catch (e) {
        /* dashboard wiring failure must not strand the splash */
      }
    }
  }

  function play() {
    var fill = document.getElementById("boot-fill");
    var log = document.getElementById("boot-log");
    var i = 0;

    function step() {
      if (i < BOOT_LINES.length) {
        if (log) {
          var line = document.createElement("div");
          line.textContent = BOOT_LINES[i];
          log.appendChild(line);
          while (log.childNodes.length > 4) {
            log.removeChild(log.firstChild);
          }
        }
        if (fill) {
          fill.style.width = Math.round(((i + 1) / BOOT_LINES.length) * 100) + "%";
        }
        i++;
        setTimeout(step, STEP_MS);
      } else {
        setTimeout(reveal, HOLD_MS);
      }
    }
    step();
  }

  function start() {
    try {
      play();
    } catch (e) {
      reveal(); // fail open
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
