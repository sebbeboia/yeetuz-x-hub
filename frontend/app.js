/* YEETUZ-X Hub — dashboard logic.
 *
 * Two halves:
 *   1. applyEvent(state, event) -> state : a PURE reducer. Given the current
 *      immutable state and one backend message (snapshot / events / status),
 *      it returns a brand-new state. No DOM, no I/O, no mutation — so it is
 *      trivially testable and the single source of truth for what the UI shows.
 *   2. Everything else: open the WebSocket, feed each frame through the reducer,
 *      render the resulting state to the DOM, and wire the ARMED toggle + the
 *      category drill-down placeholders.
 *
 * Vanilla JS, no build step, no external CDN. Fully offline (kiosk-safe).
 */

"use strict";

/* -------------------------------------------------------------------------- */
/* Pure state                                                                 */
/* -------------------------------------------------------------------------- */

var MAX_EVENTS = 200; // live-monitor ring: keep the newest N lines only

function initialState() {
  return {
    armed: false,
    power: { source: "WALL", throttled: false, undervolt: false, flags: 0 },
    summary: { aps: 0, clients: 0, rf_hits_60s: 0 },
    devices: [],
    events: [],
    connected: false,
    crackable: 0, // # of hashcat-ready captures under loot/ (gates LAB crack)
  };
}

/**
 * Pure reducer: (state, event) -> new state. Never mutates `state`.
 * Handles the three backend frame types plus a synthetic "link" event the
 * socket layer injects for connect/disconnect UI.
 */
function applyEvent(state, event) {
  if (!event || !event.type) {
    return state;
  }
  switch (event.type) {
    case "snapshot":
      return Object.assign({}, state, {
        armed: !!event.armed,
        power: event.power || state.power,
        summary: event.summary || state.summary,
        devices: event.devices || [],
        events: [],
        connected: true,
        crackable: typeof event.crackable === "number" ? event.crackable : 0,
      });
    case "status":
      return Object.assign({}, state, {
        armed: typeof event.armed === "boolean" ? event.armed : state.armed,
        devices: event.devices || state.devices,
      });
    case "summary":
      // Per-tick counters (APs / clients / RF in the last 60 s).
      return event.summary ? Object.assign({}, state, { summary: event.summary }) : state;
    case "wifi":
      // Live WiFi/Marauder side-channel frames. Only the crackable count feeds
      // state (loot/action frames are advisory and handled by the fetch layer).
      if (typeof event.crackable === "number") {
        return Object.assign({}, state, { crackable: event.crackable });
      }
      return state;
    case "events": {
      var incoming = Array.isArray(event.events) ? event.events : [];
      if (incoming.length === 0) {
        return state;
      }
      var merged = state.events.concat(incoming);
      if (merged.length > MAX_EVENTS) {
        merged = merged.slice(merged.length - MAX_EVENTS);
      }
      return Object.assign({}, state, { events: merged });
    }
    case "link":
      // Socket-layer synthetic frame: {type:"link", connected:bool}
      return Object.assign({}, state, { connected: !!event.connected });
    default:
      return state;
  }
}

// Expose for tests / console without assuming a module system.
if (typeof window !== "undefined") {
  window.applyEvent = applyEvent;
  window.initialState = initialState;
}
if (typeof module !== "undefined" && module.exports) {
  module.exports = { applyEvent: applyEvent, initialState: initialState };
}

/* -------------------------------------------------------------------------- */
/* Category / drill-down model (placeholders for Plans 2-5)                   */
/* -------------------------------------------------------------------------- */

// Each action is tagged recon | attack. "attack" (and transmit) actions are
// gated by the ARMED state; recon stays available while DISARMED.
var CATEGORIES = {
  flipper: {
    title: "Flipper",
    groups: [], // bespoke console (buildFlipperPanel), not the generic action list
  },
  wifi: {
    title: "WiFi",
    groups: [
      {
        title: "Recon",
        actions: [
          { label: "Scan APs", mode: "recon" },
          { label: "Probe sniff", mode: "recon" },
          { label: "Client list", mode: "recon" },
          { label: "Handshake watch", mode: "recon" },
        ],
      },
      {
        title: "Attack",
        actions: [
          { label: "Deauth", mode: "attack" },
          { label: "Beacon flood", mode: "attack" },
          { label: "Evil twin", mode: "attack" },
          { label: "Captive portal", mode: "attack" },
        ],
      },
    ],
  },
  subghz: {
    title: "Sub-GHz",
    groups: [
      {
        title: "Recon",
        actions: [
          { label: "RSSI scan", mode: "recon" },
          { label: "Frequency analyzer", mode: "recon" },
          { label: "Read raw", mode: "recon" },
        ],
      },
      {
        title: "Transmit",
        actions: [
          { label: "Replay capture", mode: "attack" },
          { label: "Send saved", mode: "attack" },
          { label: "Brute (de Bruijn)", mode: "attack" },
        ],
      },
    ],
  },
  nfc: {
    title: "NFC/RFID",
    groups: [
      {
        title: "Recon",
        actions: [
          { label: "Read tag", mode: "recon" },
          { label: "Detect type", mode: "recon" },
          { label: "Dump keys", mode: "recon" },
        ],
      },
      {
        title: "Write / Emulate",
        actions: [
          { label: "Emulate UID", mode: "attack" },
          { label: "Write tag", mode: "attack" },
        ],
      },
    ],
  },
  hw: {
    title: "Hardware",
    groups: [
      {
        title: "Status",
        actions: [
          { label: "Device list", mode: "recon" },
          { label: "Firmware info", mode: "recon" },
          { label: "Self-test", mode: "recon" },
        ],
      },
      {
        title: "BadUSB / GPIO",
        actions: [
          { label: "Run payload", mode: "attack" },
          { label: "GPIO pulse", mode: "attack" },
        ],
      },
    ],
  },
  nett: {
    title: "Nett",
    groups: [
      {
        title: "Recon",
        actions: [
          { label: "Host discovery", mode: "recon" },
          { label: "Port scan", mode: "recon" },
          { label: "ARP map", mode: "recon" },
        ],
      },
      {
        title: "Active",
        actions: [
          { label: "ARP spoof", mode: "attack" },
          { label: "DNS spoof", mode: "attack" },
        ],
      },
    ],
  },
  lab: {
    title: "LAB",
    groups: [
      {
        title: "Workbench",
        actions: [
          { label: "Saved captures", mode: "recon" },
          { label: "Loot browser", mode: "recon" },
          { label: "Scripts", mode: "recon" },
        ],
      },
    ],
  },
};

/* -------------------------------------------------------------------------- */
/* kiosk-safe storage helpers                                                 */
/* -------------------------------------------------------------------------- */

function storeGet(key) {
  try {
    return window.localStorage.getItem(key);
  } catch (e) {
    return null; // localStorage may be unavailable/blocked in kiosk
  }
}

function storeSet(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch (e) {
    /* ignore — non-critical persistence */
  }
}

/* -------------------------------------------------------------------------- */
/* Rendering                                                                  */
/* -------------------------------------------------------------------------- */

var STATE = initialState();
var openCategory = null;

function $(id) {
  return document.getElementById(id);
}

function renderPower(power) {
  var box = $("power");
  var src = $("power-src");
  var health = $("power-health");
  if (!box) return;
  src.textContent = power.source || "WALL";
  box.classList.remove("power--warn", "power--bad");
  if (power.throttled) {
    health.textContent = "throttled";
    box.classList.add("power--bad");
  } else if (power.undervolt) {
    health.textContent = "undervolt";
    box.classList.add("power--warn");
  } else {
    health.textContent = "OK";
  }
}

function renderArmed(armed) {
  var btn = $("arm-toggle");
  if (btn) {
    btn.setAttribute("aria-pressed", armed ? "true" : "false");
    btn.textContent = armed ? "ARMED" : "DISARMED";
  }
  // Gate every attack/transmit control currently in the DOM. Fail CLOSED:
  // attacks are enabled only when the backend link is up AND armed. A dropped
  // link disables them even though STATE.armed keeps its value for when the
  // link returns.
  var enabled = STATE.connected && armed;
  var attacks = document.querySelectorAll(".action--attack");
  for (var i = 0; i < attacks.length; i++) {
    attacks[i].disabled = !enabled;
  }
}

function renderSummary(summary) {
  if ($("stat-aps")) $("stat-aps").textContent = summary.aps || 0;
  if ($("stat-clients")) $("stat-clients").textContent = summary.clients || 0;
  if ($("stat-rf")) $("stat-rf").textContent = summary.rf_hits_60s || 0;
}

function renderLink(connected) {
  var el = $("link-state");
  if (el) el.textContent = connected ? "live" : "disconnected";
}

/* Which satellite backs each rail category. ESP->WiFi, Flipper->Sub-GHz and
 * NFC/RFID, Pico->HW. Nett and LAB are Pi-side and are always available. */
var CATEGORY_DEVICE = {
  wifi: ["ESP", "MARAUDER"], // two radios under one tile: online if EITHER is up
  subghz: "FLIPPER",
  nfc: "FLIPPER",
  flipper: "FLIPPER",
  hw: "PICO",
};

// Current device state for one kind from the latest snapshot ("READY"/"BUSY"/
// "UNAVAILABLE"/"DISCONNECTED"), or null when it is not in the snapshot.
function deviceState(kind) {
  var list = STATE.devices || [];
  for (var i = 0; i < list.length; i++) {
    if (list[i] && list[i].kind === kind) return list[i].state;
  }
  return null;
}

function deviceOnline(kind) {
  var s = deviceState(kind);
  return s === "READY" || s === "BUSY";
}

// Surface per-device connection state on the rail: a category whose satellite
// is DISCONNECTED/UNAVAILABLE (or absent from the snapshot) is dimmed and its
// status dot goes dark; READY/BUSY show a live dot. Pi-side tiles stay lit.
function renderDevices(devices) {
  var states = {};
  var list = Array.isArray(devices) ? devices : [];
  for (var i = 0; i < list.length; i++) {
    if (list[i] && list[i].kind) states[list[i].kind] = list[i].state;
  }
  var items = document.querySelectorAll(".rail__item");
  for (var j = 0; j < items.length; j++) {
    var item = items[j];
    var cat = item.getAttribute("data-category");
    var dot = item.querySelector(".rail__status");
    var kind = CATEGORY_DEVICE[cat];
    if (!kind) {
      // Pi-side category (Nett/LAB): always available.
      item.classList.remove("rail__item--offline");
      if (dot) {
        dot.className = "rail__status rail__status--on";
        dot.removeAttribute("title");
      }
      continue;
    }
    // A tile may be backed by one kind or several (WiFi: ESP + Marauder). It is
    // online when ANY backing device is READY/BUSY.
    var kinds = Array.isArray(kind) ? kind : [kind];
    var online = false;
    var titles = [];
    for (var kk = 0; kk < kinds.length; kk++) {
      var st = states[kinds[kk]]; // undefined => not registered / not present
      if (st === "READY" || st === "BUSY") online = true;
      titles.push(kinds[kk] + ": " + (st || "DISCONNECTED"));
    }
    var offline = !online;
    if (offline) item.classList.add("rail__item--offline");
    else item.classList.remove("rail__item--offline");
    if (dot) {
      dot.className = "rail__status rail__status--" + (offline ? "off" : "on");
      dot.setAttribute("title", titles.join("  "));
    }
  }
}

/* -------------------------------------------------------------------------- */
/* Live monitor: event filters, RF sparkline                                  */
/* -------------------------------------------------------------------------- */

var FILTERS = [
  { key: "all", label: "ALL", match: function () { return true; } },
  { key: "ap", label: "AP", match: function (e) { return e.kind === "ap"; } },
  { key: "link", label: "LINK", match: function (e) { return e.kind === "link"; } },
  { key: "paused", label: "PAUSE", match: function (e) { return e.kind === "paused"; } },
  { key: "error", label: "ERR", match: function (e) { return e.kind === "error"; } },
];

function filterDef(key) {
  for (var i = 0; i < FILTERS.length; i++) {
    if (FILTERS[i].key === key) return FILTERS[i];
  }
  return FILTERS[0];
}

var activeFilter = filterDef(storeGet("yx.filter")).key;

function renderChips(events) {
  var box = $("filter-chips");
  if (!box) return;
  box.textContent = "";
  for (var i = 0; i < FILTERS.length; i++) {
    (function (f) {
      var n = 0;
      for (var k = 0; k < events.length; k++) {
        if (f.match(events[k])) n++;
      }
      var b = document.createElement("button");
      b.type = "button";
      b.className = "chip" + (activeFilter === f.key ? " chip--on" : "");
      b.setAttribute("aria-pressed", activeFilter === f.key ? "true" : "false");
      b.appendChild(document.createTextNode(f.label));
      var count = document.createElement("span");
      count.className = "chip__n";
      count.textContent = String(n);
      b.appendChild(count);
      b.addEventListener("click", function () {
        activeFilter = f.key;
        storeSet("yx.filter", f.key);
        renderChips(STATE.events);
        renderEvents(STATE.events);
      });
      box.appendChild(b);
    })(FILTERS[i]);
  }
}

// Rolling RF history (one sample per monitor tick, newest last). Only the
// last RF_SAMPLES are kept; the sparkline pads the left with empty bars.
var RF_SAMPLES = 60;
var RF_HISTORY = [];

function pushRf(value) {
  RF_HISTORY.push(Number(value) || 0);
  if (RF_HISTORY.length > RF_SAMPLES) {
    RF_HISTORY.splice(0, RF_HISTORY.length - RF_SAMPLES);
  }
}

function renderSpark() {
  var box = $("spark");
  if (!box) return;
  var max = 1;
  for (var i = 0; i < RF_HISTORY.length; i++) {
    if (RF_HISTORY[i] > max) max = RF_HISTORY[i];
  }
  var pad = RF_SAMPLES - RF_HISTORY.length;
  box.textContent = "";
  for (var s = 0; s < RF_SAMPLES; s++) {
    var v = s < pad ? 0 : RF_HISTORY[s - pad];
    var bar = document.createElement("div");
    bar.className = "spark__bar";
    bar.style.height = Math.max(v > 0 ? 8 : 2, Math.round((v / max) * 100)) + "%";
    box.appendChild(bar);
  }
}

function renderEvents(events) {
  var box = $("live-monitor");
  if (!box) return;
  var frag = document.createDocumentFragment();
  var keep = filterDef(activeFilter).match;
  for (var i = 0; i < events.length; i++) {
    if (keep(events[i])) frag.appendChild(eventRow(events[i]));
  }
  box.textContent = "";
  box.appendChild(frag);
  box.scrollTop = box.scrollHeight; // keep newest in view
}

function eventRow(evt) {
  var row = document.createElement("div");
  var kind = evt.kind || "link";
  row.className = "evt evt--" + kind;

  var src = document.createElement("span");
  src.className = "evt__src";
  src.textContent = evt.source || "";

  var k = document.createElement("span");
  k.className = "evt__kind";
  k.textContent = kind;

  var label = document.createElement("span");
  label.className = "evt__label";
  label.textContent = evt.label || "";

  var detail = document.createElement("span");
  detail.className = "evt__detail";
  detail.textContent = evt.detail || "";

  row.appendChild(src);
  row.appendChild(k);
  row.appendChild(label);
  row.appendChild(detail);
  return row;
}

// Enable the LAB "Crack WPA" control iff there is real hashcat-ready loot. This
// is deliberately NOT tied to the Marauder being connected — only to captured
// .hc22000 evidence (STATE.crackable), so the button can't imply a crack is
// possible when nothing has been captured.
function renderCrack() {
  var btn = document.querySelector(".lab-crack");
  if (btn) btn.disabled = !(STATE.crackable > 0);
}

// Render everything driven by state. Idempotent.
function render(state) {
  renderArmed(state.armed);
  renderPower(state.power);
  renderSummary(state.summary);
  renderEvents(state.events);
  renderChips(state.events);
  renderSpark();
  renderLink(state.connected);
  renderDevices(state.devices);
  renderCrack();
}

/* -------------------------------------------------------------------------- */
/* Drill-down panel                                                           */
/* -------------------------------------------------------------------------- */

// On the 7" build (>=960px) the category controls render into the persistent
// right-hand aside so the live monitor is never covered; below 960px they fall
// back to the overlay drill-down. isWide() picks which; panelTarget() returns
// the container the panel renderers (incl. the WiFi drill-down) build into.
function isWide() {
  try {
    return window.matchMedia("(min-width: 960px)").matches;
  } catch (e) {
    return false; // no matchMedia (old kiosk): assume narrow/overlay.
  }
}

function panelTarget() {
  return isWide() ? $("aside-body") : $("drill-body");
}

function setPanelHeader(title) {
  if (isWide()) {
    if ($("aside-title")) $("aside-title").textContent = title;
  } else if ($("drill-title")) {
    $("drill-title").textContent = title;
  }
}

function openDrilldown(categoryKey) {
  var cat = CATEGORIES[categoryKey];
  if (!cat) return;
  openCategory = categoryKey;

  var wide = isWide();
  setPanelHeader(cat.title);
  var body = panelTarget();
  if (!body) return;
  body.textContent = "";

  if (categoryKey === "wifi") {
    // WiFi has a live, backend-wired drill-down (scan / select / attack / loot),
    // with an ESP8266 <-> ESP32-Marauder source toggle.
    buildWifiPanel(body);
  } else if (categoryKey === "flipper") {
    buildFlipperPanel(body);
  } else if (categoryKey === "lab") {
    // LAB adds the loot-gated WPA crack control below the generic workbench.
    buildLabPanel(body, cat);
  } else {
    buildGenericPanel(body, cat);
  }

  // Apply the current armed gate to the freshly-built buttons.
  renderArmed(STATE.armed);

  // Narrow build: raise the overlay. Wide build: the aside is always visible,
  // so there is no overlay to open (the monitor stays on screen beside it).
  if (!wide) {
    var dd = $("drilldown");
    dd.classList.add("open");
    dd.setAttribute("aria-hidden", "false");
  }

  // Reflect selection on the rail.
  var items = document.querySelectorAll(".rail__item");
  for (var i = 0; i < items.length; i++) {
    items[i].setAttribute(
      "aria-selected",
      items[i].getAttribute("data-category") === categoryKey ? "true" : "false"
    );
  }
  storeSet("yx.lastCategory", categoryKey);
}

// Build the placeholder action groups for a category (recon/attack buttons).
function buildGenericPanel(body, cat) {
  for (var g = 0; g < cat.groups.length; g++) {
    var group = cat.groups[g];
    var wrap = document.createElement("div");
    wrap.className = "action-group";

    var title = document.createElement("div");
    title.className = "action-group__title";
    title.textContent = group.title;
    wrap.appendChild(title);

    var list = document.createElement("div");
    list.className = "action-list";
    for (var a = 0; a < group.actions.length; a++) {
      list.appendChild(actionButton(group.actions[a]));
    }
    wrap.appendChild(list);
    body.appendChild(wrap);
  }
}

// LAB panel: the generic workbench groups plus the real, loot-gated WPA crack
// control. The crack button is NOT an attack (it transmits nothing and is not
// armed-gated) — it is enabled solely when STATE.crackable > 0 (real .hc22000
// loot exists), driven by renderCrack().
/* FLIPPER: operator console over the hub's allowlisted CLI (backend
 * /api/flipper/*). Device-supplied text (file names, CLI output) is only ever
 * written with textContent, never innerHTML. Nothing here transmits RF, so no
 * ARMED gate applies; the backend refuses destructive verbs regardless. */
var FLIPPER_ALLOWED_HINT =
  "allowed: help, info, power info, storage info|list|stat|read, loader list|info|open|close";

function flipperGet(path) {
  return fetch(path, { cache: "no-store" }).then(function (r) {
    return r
      .json()
      .catch(function () {
        return {};
      })
      .then(function (data) {
        return { ok: r.ok, status: r.status, data: data || {} };
      });
  });
}

function flipperLog(out, text) {
  var line = document.createElement("div");
  line.className = "flip-log__line";
  line.textContent = text;
  out.appendChild(line);
  out.scrollTop = out.scrollHeight;
}

// Log a failed call as one line; returns true when the call succeeded.
function flipperFailed(out, label, r) {
  if (r.ok) return false;
  var reason = (r.data && (r.data.detail || r.data.error)) || "HTTP " + r.status;
  flipperLog(out, "! " + label + " failed: " + reason);
  return true;
}

function flipperButton(text, cls, onClick) {
  var btn = document.createElement("button");
  btn.type = "button";
  btn.className = "action " + cls;
  btn.textContent = text;
  btn.addEventListener("click", onClick);
  return btn;
}

function buildFlipperPanel(body) {
  var wrap = document.createElement("div");
  wrap.className = "flip";

  var out = document.createElement("div");
  out.className = "flip-log";
  out.setAttribute("aria-live", "polite");

  var cwd = "/ext";
  var pathLabel = document.createElement("div");
  pathLabel.className = "flip-path";
  pathLabel.textContent = cwd;

  var listBox = document.createElement("div");
  listBox.className = "flip-ls";

  function join(dir, name) {
    return dir.replace(/\/$/, "") + "/" + name;
  }

  function browse(path) {
    cwd = path;
    pathLabel.textContent = cwd;
    wifiFetch("/api/flipper/ls", { path: cwd }).then(function (r) {
      listBox.textContent = "";
      if (flipperFailed(out, "ls " + cwd, r)) return;
      if (cwd !== "/") {
        var up = flipperButton("..", "action--recon", function () {
          var idx = cwd.lastIndexOf("/");
          browse(idx > 0 ? cwd.substring(0, idx) : "/");
        });
        listBox.appendChild(up);
      }
      var entries = Array.isArray(r.data.entries) ? r.data.entries : [];
      entries.forEach(function (name) {
        var row = document.createElement("div");
        row.className = "flip-ls__row";
        var label = document.createElement("span");
        label.className = "flip-ls__name";
        label.textContent = name;
        row.appendChild(label);
        if (name.slice(-1) === "/") {
          var dir = name.slice(0, -1);
          row.appendChild(
            flipperButton("OPEN", "action--recon", function () {
              browse(join(cwd, dir));
            })
          );
        } else {
          row.appendChild(
            flipperButton("PULL", "action--recon", function () {
              var file = join(cwd, name);
              wifiFetch("/api/flipper/pull", { path: file }).then(function (p) {
                if (flipperFailed(out, "pull " + name, p)) return;
                flipperLog(out, "saved " + p.data.saved + " (" + p.data.lines + " lines)");
              });
            })
          );
        }
        listBox.appendChild(row);
      });
      if (!entries.length) flipperLog(out, "(empty) " + cwd);
    });
  }

  // Device info: read-only, one line per key.
  var infoBtn = flipperButton("INFO", "action--recon", function () {
    flipperGet("/api/flipper/info").then(function (r) {
      if (flipperFailed(out, "info", r)) return;
      var info = r.data.info || {};
      Object.keys(info).forEach(function (k) {
        flipperLog(out, k + ": " + info[k]);
      });
      if (!Object.keys(info).length) flipperLog(out, "no info (device silent?)");
    });
  });

  var browseBtn = flipperButton("BROWSE SD", "action--recon", function () {
    browse(cwd);
  });

  // Allowlisted raw CLI line.
  var cmdInput = document.createElement("input");
  cmdInput.type = "text";
  cmdInput.className = "flip-input";
  cmdInput.placeholder = "power info";
  cmdInput.setAttribute("aria-label", "Flipper CLI command");
  cmdInput.maxLength = 200;

  function sendCmd() {
    var line = cmdInput.value.trim();
    if (!line) return;
    flipperLog(out, "> " + line);
    wifiFetch("/api/flipper/cmd", { line: line }).then(function (r) {
      if (flipperFailed(out, "cmd", r)) return;
      (r.data.lines || []).forEach(function (l) {
        flipperLog(out, l);
      });
      if (r.data.truncated) flipperLog(out, "(output truncated)");
    });
    cmdInput.value = "";
  }
  var sendBtn = flipperButton("SEND", "action--recon", sendCmd);
  cmdInput.addEventListener("keydown", function (e) {
    if (e.key === "Enter") sendCmd();
  });

  // Launch an installed FAP by name.
  var appInput = document.createElement("input");
  appInput.type = "text";
  appInput.className = "flip-input";
  appInput.placeholder = "app name";
  appInput.setAttribute("aria-label", "Flipper app name to launch");
  appInput.maxLength = 64;
  var launchBtn = flipperButton("LAUNCH", "action--recon", function () {
    var app = appInput.value.trim();
    if (!app) return;
    wifiFetch("/api/flipper/launch", { app: app }).then(function (r) {
      if (flipperFailed(out, "launch " + app, r)) return;
      flipperLog(out, "launched " + app);
    });
  });

  var hint = document.createElement("div");
  hint.className = "flip-hint";
  hint.textContent = FLIPPER_ALLOWED_HINT;

  var bar = document.createElement("div");
  bar.className = "flip-bar";
  bar.appendChild(infoBtn);
  bar.appendChild(browseBtn);

  var cmdRow = document.createElement("div");
  cmdRow.className = "flip-row";
  cmdRow.appendChild(cmdInput);
  cmdRow.appendChild(sendBtn);

  var appRow = document.createElement("div");
  appRow.className = "flip-row";
  appRow.appendChild(appInput);
  appRow.appendChild(launchBtn);

  wrap.appendChild(bar);
  wrap.appendChild(pathLabel);
  wrap.appendChild(listBox);
  wrap.appendChild(cmdRow);
  wrap.appendChild(appRow);
  wrap.appendChild(hint);
  wrap.appendChild(out);
  body.appendChild(wrap);
}

function buildLabPanel(body, cat) {
  buildGenericPanel(body, cat);

  var sec = wifiSectionTitle("WPA crack");
  var list = document.createElement("div");
  list.className = "action-list";
  var crack = wifiBtn("Crack WPA (hashcat)", "action action--recon lab-crack", function () {
    wifiAction("/api/lab/crack", undefined, "crack started");
  });
  list.appendChild(crack);
  sec.appendChild(list);

  var note = document.createElement("div");
  note.className = "wifi-empty";
  note.textContent = "enabled when a .hc22000 capture exists under loot/";
  sec.appendChild(note);

  body.appendChild(sec);
  renderCrack(); // reflect the current crackable count immediately
}

function actionButton(action) {
  var btn = document.createElement("button");
  btn.type = "button";
  btn.className = "action action--" + action.mode;
  var tag = document.createElement("span");
  tag.className = "tag";
  tag.textContent = action.mode === "attack" ? "ATTACK / TX" : "RECON";
  btn.appendChild(tag);
  btn.appendChild(document.createTextNode(action.label));
  // Placeholder: actions are wired to the backend in later plans.
  btn.addEventListener("click", function () {
    if (btn.disabled) return;
    /* no-op placeholder */
  });
  return btn;
}

/* -------------------------------------------------------------------------- */
/* WiFi drill-down (backend-wired: scan / select / attack / loot)             */
/* -------------------------------------------------------------------------- */

// Short, human inline messages for the backend's structured refusals. Anything
// unmapped (e.g. a transient network error) is shown verbatim.
var WIFI_ERR = {
  not_armed: "⛔ not armed",
  busy: "device busy",
  no_selection: "no target selected",
  not_ready: "device not ready",
};

// Module state for the open WiFi panel: the last scanned APs and which row
// indices are currently selected (an index map so toggles are O(1)).
var wifiAps = [];
var wifiSelected = {};
// Which radio the WiFi panel currently drives, and the scan/select endpoints
// that follow from it ("/api/wifi/*" for the ESP8266, "/api/marauder/*" for the
// ESP32 Marauder). The attack buttons set their own paths per source.
var wifiSource = "esp";
var wifiScanPath = "/api/wifi/scan";
var wifiSelectPath = "/api/wifi/select";

// Set the inline status line via textContent. Never throws.
function wifiSay(msg) {
  var el = $("wifi-status");
  if (!el) return;
  el.textContent = WIFI_ERR[msg] || msg || "";
}

// Same-origin POST returning {ok, status, data}. The served page's Origin
// matches, so require_origin passes. JSON parse failures degrade to an empty
// object rather than rejecting, so a refusal body always reaches the caller.
function wifiFetch(path, body) {
  var opts = { method: "POST", headers: { "Content-Type": "application/json" } };
  if (body !== undefined) opts.body = JSON.stringify(body);
  return fetch(path, opts).then(function (r) {
    return r
      .json()
      .catch(function () {
        return {};
      })
      .then(function (data) {
        return { ok: r.ok, status: r.status, data: data || {} };
      });
  });
}

// Did the request fail? A failure is ANY non-2xx response (res.ok is false),
// not just the backend's structured {"error":reason}. The origin guard's 403
// ({"detail":...}), a 500, or a non-JSON body must all count as failures.
function wifiFailed(res) {
  return !res || !res.ok;
}

// Pick the inline message for a failed response: the structured reason (mapped
// by wifiSay through WIFI_ERR) when present, else a generic status message.
function wifiErr(res) {
  if (res && res.data && res.data.error) return res.data.error;
  return "request failed (" + (res ? res.status : "?") + ")";
}

// Run an action POST; render failures inline instead of claiming success.
function wifiAction(path, body, okMsg) {
  wifiFetch(path, body)
    .then(function (res) {
      if (wifiFailed(res)) {
        wifiSay(wifiErr(res));
        return;
      }
      wifiSay(okMsg || "");
    })
    .catch(function () {
      wifiSay("network error");
    });
}

function wifiScan() {
  wifiSay("scanning…");
  wifiFetch(wifiScanPath)
    .then(function (res) {
      if (wifiFailed(res)) {
        // Keep the prior AP list on a failed scan — don't wipe it.
        wifiSay(wifiErr(res));
        return;
      }
      wifiSelected = {}; // a fresh scan invalidates old row indices
      renderApList(res.data.aps || []);
      wifiSay("");
    })
    .catch(function () {
      wifiSay("network error");
    });
}

function wifiStatusShow() {
  wifiFetch("/api/wifi/status")
    .then(function (res) {
      if (wifiFailed(res)) {
        wifiSay(wifiErr(res));
        return;
      }
      // textContent-only: safe even if a field carried markup.
      wifiSay(JSON.stringify(res.data.status || {}));
    })
    .catch(function () {
      wifiSay("network error");
    });
}

function wifiLoot() {
  wifiFetch("/api/wifi/loot")
    .then(function (res) {
      if (wifiFailed(res)) {
        wifiSay(wifiErr(res));
        return;
      }
      renderLoot(res.data.lines || []);
      wifiSay("");
    })
    .catch(function () {
      wifiSay("network error");
    });
}

// The ONLY clearer. Distinct from viewing loot above.
function wifiLootClear() {
  wifiFetch("/api/wifi/loot/clear")
    .then(function (res) {
      if (wifiFailed(res)) {
        wifiSay(wifiErr(res));
        return;
      }
      renderLoot([]);
      wifiSay("loot cleared");
    })
    .catch(function () {
      wifiSay("network error");
    });
}

function wifiSniff() {
  var input = $("wifi-secs");
  var secs = 30;
  if (input) {
    var v = parseInt(input.value, 10);
    if (!isNaN(v) && v > 0) secs = v;
  }
  wifiAction("/api/wifi/sniff", { secs: secs });
}

// Toggle one AP row's selection and POST the full index set to the backend.
function wifiToggleAp(idx, row) {
  if (wifiSelected[idx]) delete wifiSelected[idx];
  else wifiSelected[idx] = true;
  var on = !!wifiSelected[idx];
  row.setAttribute("aria-pressed", on ? "true" : "false");
  if (on) row.classList.add("wifi-ap--sel");
  else row.classList.remove("wifi-ap--sel");

  var indices = [];
  for (var k in wifiSelected) {
    if (wifiSelected[k]) indices.push(Number(k));
  }
  indices.sort(function (a, b) {
    return a - b;
  });
  wifiFetch(wifiSelectPath, { indices: indices })
    .then(function (res) {
      if (wifiFailed(res)) wifiSay(wifiErr(res));
    })
    .catch(function () {
      wifiSay("network error");
    });
}

// Build one AP row. ALL device-supplied fields go in via textContent.
function wifiApRow(ap, idx) {
  var row = document.createElement("button");
  row.type = "button";
  row.className = "wifi-ap";
  row.setAttribute("data-index", String(idx));
  var on = !!wifiSelected[idx];
  row.setAttribute("aria-pressed", on ? "true" : "false");
  if (on) row.classList.add("wifi-ap--sel");

  var ssid = document.createElement("span");
  ssid.className = "wifi-ap__ssid";
  ssid.textContent = ap.ssid ? ap.ssid : "<hidden>";

  var meta = document.createElement("span");
  meta.className = "wifi-ap__meta";
  meta.textContent =
    (ap.bssid || "??:??") +
    "  ch" + ap.channel +
    "  " + ap.rssi + "dBm  " +
    (ap.enc || "?") +
    "  " + (ap.clients || 0) + "cl";

  row.appendChild(ssid);
  row.appendChild(meta);
  row.addEventListener("click", function () {
    wifiToggleAp(idx, row);
  });
  return row;
}

function renderApList(aps) {
  wifiAps = Array.isArray(aps) ? aps : [];
  var box = $("wifi-aps");
  if (!box) return;
  box.textContent = "";
  if (wifiAps.length === 0) {
    var empty = document.createElement("div");
    empty.className = "wifi-empty";
    empty.textContent = "no APs — run Scan";
    box.appendChild(empty);
    return;
  }
  var frag = document.createDocumentFragment();
  for (var i = 0; i < wifiAps.length; i++) {
    frag.appendChild(wifiApRow(wifiAps[i], i));
  }
  box.appendChild(frag);
}

function renderLoot(lines) {
  var box = $("wifi-loot-lines");
  if (!box) return;
  box.textContent = "";
  var list = Array.isArray(lines) ? lines : [];
  if (list.length === 0) {
    var empty = document.createElement("div");
    empty.className = "wifi-empty";
    empty.textContent = "no loot captured";
    box.appendChild(empty);
    return;
  }
  var frag = document.createDocumentFragment();
  for (var i = 0; i < list.length; i++) {
    var line = document.createElement("div");
    line.className = "wifi-loot__line";
    line.textContent = list[i]; // credential text — textContent only
    frag.appendChild(line);
  }
  box.appendChild(frag);
}

function wifiSectionTitle(text) {
  var wrap = document.createElement("div");
  wrap.className = "action-group";
  var t = document.createElement("div");
  t.className = "action-group__title";
  t.textContent = text;
  wrap.appendChild(t);
  return wrap;
}

function wifiBtn(label, cls, handler) {
  var b = document.createElement("button");
  b.type = "button";
  b.className = cls;
  b.textContent = label;
  b.addEventListener("click", function () {
    if (b.disabled) return;
    handler();
  });
  return b;
}

// WiFi panel = a source toggle (ESP8266 / Marauder) over the selected radio's
// controls. Switching source rebuilds the panel into the same container.
function buildWifiPanel(body) {
  wifiSelected = {};
  wifiAps = [];

  buildSourceToggle(body);

  // Inline status/error line, shared by both source panels.
  var status = document.createElement("div");
  status.id = "wifi-status";
  status.className = "wifi-status";
  status.setAttribute("aria-live", "polite");
  body.appendChild(status);

  if (wifiSource === "marauder") {
    buildMarauderPanel(body);
  } else {
    buildEspPanel(body);
  }
}

// The ESP8266 <-> ESP32-Marauder radio toggle. A source whose backing device is
// offline is disabled (you can't drive a radio that isn't there).
function buildSourceToggle(body) {
  var wrap = document.createElement("div");
  wrap.className = "src-toggle";
  var sources = [
    { key: "esp", label: "ESP8266", kind: "ESP" },
    { key: "marauder", label: "Marauder", kind: "MARAUDER" },
  ];
  for (var i = 0; i < sources.length; i++) {
    (function (src) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "src-btn" + (wifiSource === src.key ? " src-btn--on" : "");
      b.textContent = src.label;
      b.setAttribute("aria-pressed", wifiSource === src.key ? "true" : "false");
      if (!deviceOnline(src.kind)) {
        b.disabled = true;
        b.title = src.kind + " offline";
      }
      b.addEventListener("click", function () {
        if (b.disabled || wifiSource === src.key) return;
        wifiSource = src.key;
        body.textContent = "";
        buildWifiPanel(body);
        renderArmed(STATE.armed); // re-apply the attack gate to new buttons
      });
      wrap.appendChild(b);
    })(sources[i]);
  }
  body.appendChild(wrap);
}

// Shared AP-list section (scan fills it; rows toggle selection).
function buildApListSection(body) {
  var apsSec = wifiSectionTitle("Access points");
  var aps = document.createElement("div");
  aps.id = "wifi-aps";
  aps.className = "wifi-ap-list";
  apsSec.appendChild(aps);
  body.appendChild(apsSec);
  renderApList([]);
}

// --- ESP8266 pentool panel (Plan 2) ------------------------------------------

function buildEspPanel(body) {
  wifiScanPath = "/api/wifi/scan";
  wifiSelectPath = "/api/wifi/select";

  // RECON — always enabled (recon stays available while DISARMED).
  var recon = wifiSectionTitle("Recon");
  var reconList = document.createElement("div");
  reconList.className = "action-list";
  reconList.appendChild(wifiBtn("Scan", "action action--recon wifi-scan", wifiScan));
  reconList.appendChild(wifiBtn("Status", "action action--recon", wifiStatusShow));
  reconList.appendChild(wifiBtn("Loot", "action action--recon", wifiLoot));
  recon.appendChild(reconList);
  body.appendChild(recon);

  buildApListSection(body);

  // ATTACK — every button carries action--attack so the Plan-1 gate disables
  // them whenever !(connected && armed). Stop is the exception (safety release).
  var atk = wifiSectionTitle("Attack / TX");
  var atkList = document.createElement("div");
  atkList.className = "action-list";
  atkList.appendChild(
    wifiBtn("Deauth selected", "action action--attack", function () {
      wifiAction("/api/wifi/deauth");
    })
  );
  atkList.appendChild(
    wifiBtn("Beacon", "action action--attack", function () {
      wifiAction("/api/wifi/beacon");
    })
  );
  atkList.appendChild(
    wifiBtn("Evil-twin", "action action--attack", function () {
      wifiAction("/api/wifi/evil");
    })
  );
  atkList.appendChild(wifiBtn("Probe-sniff", "action action--attack", wifiSniff));

  // secs input for Probe-sniff (default 30).
  var secsWrap = document.createElement("label");
  secsWrap.className = "wifi-secs-wrap";
  secsWrap.appendChild(document.createTextNode("sniff secs"));
  var secs = document.createElement("input");
  secs.id = "wifi-secs";
  secs.className = "wifi-secs";
  secs.type = "number";
  secs.min = "1";
  secs.value = "30";
  secsWrap.appendChild(secs);
  atkList.appendChild(secsWrap);

  // Stop: ungated safety release — NOT action--attack, stays reachable.
  atkList.appendChild(
    wifiBtn("Stop", "action action--stop wifi-stop", function () {
      wifiAction("/api/wifi/stop", undefined, "stopped");
    })
  );
  atk.appendChild(atkList);
  body.appendChild(atk);

  // LOOT view + explicit Clear (the only clearer).
  var lootSec = wifiSectionTitle("Loot");
  var lootLines = document.createElement("div");
  lootLines.id = "wifi-loot-lines";
  lootLines.className = "wifi-loot";
  lootSec.appendChild(lootLines);
  lootSec.appendChild(
    wifiBtn("Clear loot", "action action--stop wifi-loot-clear", wifiLootClear)
  );
  body.appendChild(lootSec);
  renderLoot([]);
}

// --- ESP32 Marauder panel (Plan 3) -------------------------------------------
// Adds a Capture -> LAB group: clientless PMKID (recon, runs disarmed) and
// deauth Handshake (attack, armed-gated). A successful capture lights the LAB
// "Crack WPA" button via the crackable count.

function buildMarauderPanel(body) {
  wifiScanPath = "/api/marauder/scan";
  wifiSelectPath = "/api/marauder/select";

  // RECON.
  var recon = wifiSectionTitle("Recon");
  var reconList = document.createElement("div");
  reconList.className = "action-list";
  reconList.appendChild(wifiBtn("Scan APs", "action action--recon wifi-scan", wifiScan));
  reconList.appendChild(
    wifiBtn("Wardrive", "action action--recon", function () {
      wifiAction("/api/marauder/wardrive", undefined, "wardrive running");
    })
  );
  reconList.appendChild(
    wifiBtn("Packet monitor", "action action--recon", function () {
      wifiAction("/api/marauder/monitor", undefined, "monitoring");
    })
  );
  recon.appendChild(reconList);
  body.appendChild(recon);

  buildApListSection(body);

  // CAPTURE -> LAB: PMKID (recon, clientless) + Handshake (attack, deauth).
  var cap = wifiSectionTitle("Capture → LAB");
  var capList = document.createElement("div");
  capList.className = "action-list";
  capList.appendChild(
    wifiBtn("PMKID (clientless)", "action action--recon", function () {
      wifiAction("/api/marauder/pmkid", {}, "capturing PMKID");
    })
  );
  capList.appendChild(
    wifiBtn("Handshake (deauth)", "action action--attack", function () {
      wifiAction("/api/marauder/handshake", {}, "capturing handshake");
    })
  );
  cap.appendChild(capList);
  body.appendChild(cap);

  // ATTACK / TX — all gated via action--attack.
  var atk = wifiSectionTitle("Attack / TX");
  var atkList = document.createElement("div");
  atkList.className = "action-list";
  atkList.appendChild(
    wifiBtn("Deauth selected", "action action--attack", function () {
      wifiAction("/api/marauder/deauth");
    })
  );
  atkList.appendChild(
    wifiBtn("Beacon spam", "action action--attack", function () {
      wifiAction("/api/marauder/beacon", { mode: "r" });
    })
  );
  atkList.appendChild(
    wifiBtn("Probe flood", "action action--attack", function () {
      wifiAction("/api/marauder/probe");
    })
  );
  atkList.appendChild(
    wifiBtn("Rickroll beacon", "action action--attack", function () {
      wifiAction("/api/marauder/rickroll");
    })
  );
  atkList.appendChild(
    wifiBtn("Evil portal", "action action--attack", function () {
      wifiAction("/api/marauder/evil", { html: "" });
    })
  );
  atkList.appendChild(
    wifiBtn("Stop", "action action--stop", function () {
      wifiAction("/api/marauder/stop", undefined, "stopped");
    })
  );
  atk.appendChild(atkList);
  body.appendChild(atk);
}

function closeDrilldown() {
  openCategory = null;
  var dd = $("drilldown");
  dd.classList.remove("open");
  dd.setAttribute("aria-hidden", "true");
  var items = document.querySelectorAll(".rail__item");
  for (var i = 0; i < items.length; i++) {
    items[i].setAttribute("aria-selected", "false");
  }
}

/* -------------------------------------------------------------------------- */
/* ARMED toggle                                                               */
/* -------------------------------------------------------------------------- */

function toggleArmed() {
  var next = !STATE.armed;
  var endpoint = next ? "/api/arm" : "/api/disarm";
  // Same-origin POST; the page is served from the backend so Origin matches.
  fetch(endpoint, { method: "POST", headers: { "Content-Type": "application/json" } })
    .then(function (r) {
      if (!r.ok) {
        throw new Error("arm request failed: " + r.status);
      }
      return r.json();
    })
    .then(function (data) {
      // Only trust an explicit boolean armed field. A missing/garbled field
      // (e.g. an error body) must NOT flip the display — the WS status frame
      // is the source of truth and will correct us.
      if (data && typeof data.armed === "boolean") {
        STATE = applyEvent(STATE, { type: "status", armed: data.armed });
        renderArmed(STATE.armed);
      }
    })
    .catch(function () {
      // Request failed: leave the armed display untouched; rely on the next WS
      // status frame rather than guessing.
    });
}

/* -------------------------------------------------------------------------- */
/* WebSocket                                                                  */
/* -------------------------------------------------------------------------- */

function connect() {
  var proto = window.location.protocol === "https:" ? "wss" : "ws";
  var url = proto + "://" + window.location.host + "/ws";
  var ws;
  try {
    ws = new WebSocket(url);
  } catch (e) {
    return;
  }

  ws.onmessage = function (ev) {
    var msg;
    try {
      msg = JSON.parse(ev.data);
    } catch (e) {
      return;
    }
    if (msg && msg.type === "summary" && msg.summary) {
      pushRf(msg.summary.rf_hits_60s);
    }
    STATE = applyEvent(STATE, msg);
    render(STATE);
  };

  ws.onclose = function () {
    STATE = applyEvent(STATE, { type: "link", connected: false });
    // Re-render so attack controls visibly fail CLOSED while the link is down
    // (renderArmed gates on STATE.connected && STATE.armed).
    renderArmed(STATE.armed);
    renderLink(STATE.connected);
    // Reconnect after a short delay so a backend restart self-heals.
    setTimeout(connect, 1500);
  };

  ws.onerror = function () {
    try {
      ws.close();
    } catch (e) {
      /* ignore */
    }
  };
}

/* -------------------------------------------------------------------------- */
/* Clock + wiring                                                             */
/* -------------------------------------------------------------------------- */

/* -------------------------------------------------------------------------- */
/* CFG: display and behaviour choices (saved per device)                      */
/* -------------------------------------------------------------------------- */

var PREF_DEFS = {
  theme: {
    key: "yx.theme",
    def: "phosphor",
    title: "Colour theme",
    hint: "Applies to the whole console",
    options: [
      ["phosphor", "PHOSPHOR"],
      ["amber", "AMBER"],
      ["red", "NIGHT RED"],
    ],
  },
  scan: {
    key: "yx.scan",
    def: "on",
    title: "Scanlines",
    hint: "CRT overlay. Off reads better in bright light",
    options: [
      ["on", "ON"],
      ["off", "OFF"],
    ],
  },
  motion: {
    key: "yx.motion",
    def: "on",
    title: "Motion",
    hint: "Ticker, boot flicker and animations",
    options: [
      ["on", "ON"],
      ["off", "OFF"],
    ],
  },
  termFont: {
    key: "yx.termFont",
    def: "15",
    title: "Terminal text size",
    hint: "Applies the next time a terminal is opened",
    options: [
      ["13", "S"],
      ["15", "M"],
      ["18", "L"],
    ],
  },
};

var PREFS = {};

function loadPrefs() {
  var names = Object.keys(PREF_DEFS);
  for (var i = 0; i < names.length; i++) {
    var def = PREF_DEFS[names[i]];
    var saved = storeGet(def.key);
    var valid = false;
    for (var j = 0; j < def.options.length; j++) {
      if (def.options[j][0] === saved) valid = true;
    }
    PREFS[names[i]] = valid ? saved : def.def;
  }
}

function applyPrefs() {
  var root = document.documentElement;
  if (PREFS.theme === "phosphor") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", PREFS.theme);
  if (PREFS.scan === "off") root.setAttribute("data-scan", "off");
  else root.removeAttribute("data-scan");
  if (PREFS.motion === "off") root.setAttribute("data-motion", "off");
  else root.removeAttribute("data-motion");
}

function setPref(name, value) {
  PREFS[name] = value;
  storeSet(PREF_DEFS[name].key, value);
  applyPrefs();
  buildCfg();
}

function buildCfg() {
  var body = $("cfg-body");
  if (!body) return;
  body.textContent = "";
  var names = Object.keys(PREF_DEFS);
  for (var i = 0; i < names.length; i++) {
    (function (name) {
      var def = PREF_DEFS[name];
      var group = document.createElement("div");
      group.className = "opt-group";

      var title = document.createElement("div");
      title.className = "opt-group__title";
      title.textContent = def.title;
      group.appendChild(title);

      var row = document.createElement("div");
      row.className = "opt-row";
      for (var j = 0; j < def.options.length; j++) {
        (function (opt) {
          var b = document.createElement("button");
          b.type = "button";
          var on = PREFS[name] === opt[0];
          b.className = "opt" + (on ? " opt--on" : "");
          b.setAttribute("aria-pressed", on ? "true" : "false");
          b.textContent = opt[1];
          b.addEventListener("click", function () {
            setPref(name, opt[0]);
          });
          row.appendChild(b);
        })(def.options[j]);
      }
      group.appendChild(row);

      var hint = document.createElement("div");
      hint.className = "opt-group__hint";
      hint.textContent = def.hint;
      group.appendChild(hint);
      body.appendChild(group);
    })(names[i]);
  }
}

function openCfg() {
  buildCfg();
  var ov = $("cfg-overlay");
  if (!ov) return;
  ov.hidden = false;
  ov.setAttribute("aria-hidden", "false");
  var close = $("cfg-close");
  if (close) close.focus();
}

function closeCfg() {
  var ov = $("cfg-overlay");
  if (!ov) return;
  ov.hidden = true;
  ov.setAttribute("aria-hidden", "true");
}

/* -------------------------------------------------------------------------- */
/* TERM: interactive shell (xterm.js over WS /ws/term)                        */
/* -------------------------------------------------------------------------- */

// The overlay hides without ending the shell: reopening TERM returns to the
// same session. NEW SHELL starts a fresh one. The server ends the shell when
// its socket closes.
var termInst = null;
var termFit = null;
var termWs = null;

function termTheme() {
  var css = window.getComputedStyle(document.documentElement);
  function v(name, fallback) {
    return (css.getPropertyValue(name) || "").trim() || fallback;
  }
  return {
    background: "#000000",
    foreground: v("--text", "#c8ffb0"),
    cursor: v("--lime", "#b6ff3c"),
    selectionBackground: v("--border-hot", "#2f5a33"),
  };
}

function termFontSize() {
  return parseInt(PREFS.termFont, 10) || 15;
}

function ensureTerm() {
  if (termInst) return true;
  var mount = $("term-mount");
  if (!mount || typeof window.Terminal !== "function" || !window.FitAddon) {
    return false; // vendored xterm missing: fail closed, show nothing
  }
  termInst = new window.Terminal({
    cursorBlink: true,
    scrollback: 2000,
    fontFamily: "ui-monospace, 'DejaVu Sans Mono', monospace",
    fontSize: termFontSize(),
    theme: termTheme(),
  });
  termFit = new window.FitAddon.FitAddon();
  termInst.loadAddon(termFit);
  termInst.open(mount);
  termInst.onData(function (d) {
    termSend({ t: "in", d: d });
  });
  termInst.onResize(function (size) {
    termSend({ t: "resize", cols: size.cols, rows: size.rows });
  });
  return true;
}

function termSend(obj) {
  if (termWs && termWs.readyState === 1) {
    termWs.send(JSON.stringify(obj));
  }
}

function fitTerm() {
  var ov = $("term-overlay");
  if (!termFit || !ov || ov.hidden) return;
  try {
    termFit.fit();
  } catch (e) {
    /* not laid out yet */
  }
}

function connectTerm() {
  if (termWs && (termWs.readyState === 0 || termWs.readyState === 1)) return;
  var proto = window.location.protocol === "https:" ? "wss" : "ws";
  var ws;
  try {
    ws = new WebSocket(proto + "://" + window.location.host + "/ws/term");
  } catch (e) {
    return;
  }
  termWs = ws;
  ws.onopen = function () {
    fitTerm();
    termSend({ t: "resize", cols: termInst.cols, rows: termInst.rows });
  };
  ws.onmessage = function (ev) {
    if (termInst && typeof ev.data === "string") termInst.write(ev.data);
  };
  ws.onclose = function (ev) {
    // A socket replaced by NEW SHELL closes silently; only the current one
    // reports. 1006 = never connected (hub refused it or is not running TERM).
    if (termWs !== ws) return;
    termWs = null;
    if (termInst) {
      var why = ev.code === 1006
        ? "hub refused the shell or TERM is not running"
        : "press NEW SHELL";
      termInst.write(
        "\r\n\x1b[33m[session closed - code " + ev.code + ": " + why + "]\x1b[0m\r\n"
      );
    }
  };
}

function openTerminal() {
  var ov = $("term-overlay");
  if (!ov) return;
  if (!ensureTerm()) return;
  ov.hidden = false;
  ov.setAttribute("aria-hidden", "false");
  termInst.options.fontSize = termFontSize();
  termInst.options.theme = termTheme();
  connectTerm();
  setTimeout(function () {
    fitTerm();
    termInst.focus();
  }, 0);
}

function closeTerminal() {
  var ov = $("term-overlay");
  if (!ov) return;
  ov.hidden = true;
  ov.setAttribute("aria-hidden", "true");
}

function newShell() {
  if (!ensureTerm()) return;
  if (termWs) {
    var old = termWs;
    termWs = null;
    try {
      old.close();
    } catch (e) {
      /* already closing */
    }
  }
  termInst.clear();
  connectTerm();
  termInst.focus();
}

function runClaude() {
  if (!ensureTerm()) return;
  connectTerm();
  // Send once the socket is open; a short retry covers the handshake.
  var tries = 0;
  (function go() {
    if (termWs && termWs.readyState === 1) {
      termSend({ t: "in", d: "claude\r" });
      termInst.focus();
    } else if (tries++ < 40) {
      setTimeout(go, 50);
    }
  })();
}

function tickClock() {
  var el = $("clock");
  if (!el) return;
  var d = new Date();
  function p(n) {
    return (n < 10 ? "0" : "") + n;
  }
  el.textContent = p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds());
}

// Plan 4a: the GLOBE tile opens the baked orbital-recon page full-screen. The
// iframe src is set only on open (and cleared on close) so it loads on demand.
function globeMessage(text) {
  var msg = $("globe-msg");
  if (!msg) return;
  msg.textContent = text || "";
  msg.hidden = !text;
}

function openGlobe() {
  var ov = $("globe-overlay");
  var fr = $("globe-frame");
  if (!ov || !fr) return;
  ov.hidden = false;
  ov.setAttribute("aria-hidden", "false");
  var close = $("globe-close");
  if (close) close.focus();
  if (fr.getAttribute("src") !== "about:blank") return;
  // Check the baked page exists before loading it: a missing orbital/ folder
  // (never baked or not deployed) otherwise shows a blank 404 frame.
  globeMessage("loading ORBITAL...");
  fetch("/orbital/", { method: "HEAD", cache: "no-store" })
    .then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      globeMessage("");
      fr.setAttribute("src", "/orbital/");
    })
    .catch(function () {
      globeMessage(
        "ORBITAL is not on this hub. Bake it on the dev host with " +
          "provision/bake-orbital.sh, then redeploy the hub."
      );
    });
}

function closeGlobe() {
  var ov = $("globe-overlay");
  var fr = $("globe-frame");
  if (!ov) return;
  ov.hidden = true;
  ov.setAttribute("aria-hidden", "true");
  globeMessage("");
  if (fr) fr.setAttribute("src", "about:blank");
}

function initDashboard() {
  loadPrefs();
  applyPrefs();

  // Rail taps open drill-downs; GLOBE and TERM open their full-screen overlays.
  var items = document.querySelectorAll(".rail__item");
  for (var i = 0; i < items.length; i++) {
    items[i].addEventListener("click", function () {
      var cat = this.getAttribute("data-category");
      if (cat === "globe") openGlobe();
      else if (cat === "term") openTerminal();
      else openDrilldown(cat);
    });
  }
  var close = $("drill-close");
  if (close) close.addEventListener("click", closeDrilldown);
  var gclose = $("globe-close");
  if (gclose) gclose.addEventListener("click", closeGlobe);

  var cfgOpenBtn = $("cfg-open");
  if (cfgOpenBtn) cfgOpenBtn.addEventListener("click", openCfg);
  var cfgCloseBtn = $("cfg-close");
  if (cfgCloseBtn) cfgCloseBtn.addEventListener("click", closeCfg);
  var termClose = $("term-close");
  if (termClose) termClose.addEventListener("click", closeTerminal);
  var termReset = $("term-reset");
  if (termReset) termReset.addEventListener("click", newShell);
  var termClaude = $("term-claude");
  if (termClaude) termClaude.addEventListener("click", runClaude);
  window.addEventListener("resize", fitTerm);

  var arm = $("arm-toggle");
  if (arm) arm.addEventListener("click", toggleArmed);

  tickClock();
  setInterval(tickClock, 1000);

  render(STATE);
  connect();
}

// boot.js calls this once the intro finishes; expose it for that hand-off.
if (typeof window !== "undefined") {
  window.__yxInitDashboard = initDashboard;
}
