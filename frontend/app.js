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
      });
    case "status":
      return Object.assign({}, state, {
        armed: typeof event.armed === "boolean" ? event.armed : state.armed,
        devices: event.devices || state.devices,
      });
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
  wifi: "ESP",
  subghz: "FLIPPER",
  nfc: "FLIPPER",
  hw: "PICO",
};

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
    var state = states[kind]; // undefined => not registered / not present
    var offline = state !== "READY" && state !== "BUSY";
    if (offline) item.classList.add("rail__item--offline");
    else item.classList.remove("rail__item--offline");
    if (dot) {
      dot.className = "rail__status rail__status--" + (offline ? "off" : "on");
      dot.setAttribute("title", kind + ": " + (state || "DISCONNECTED"));
    }
  }
}

function renderEvents(events) {
  var box = $("live-monitor");
  if (!box) return;
  var frag = document.createDocumentFragment();
  for (var i = 0; i < events.length; i++) {
    frag.appendChild(eventRow(events[i]));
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

// Render everything driven by state. Idempotent.
function render(state) {
  renderArmed(state.armed);
  renderPower(state.power);
  renderSummary(state.summary);
  renderEvents(state.events);
  renderLink(state.connected);
  renderDevices(state.devices);
}

/* -------------------------------------------------------------------------- */
/* Drill-down panel                                                           */
/* -------------------------------------------------------------------------- */

function openDrilldown(categoryKey) {
  var cat = CATEGORIES[categoryKey];
  if (!cat) return;
  openCategory = categoryKey;

  $("drill-title").textContent = cat.title;
  var body = $("drill-body");
  body.textContent = "";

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

  // Apply the current armed gate to the freshly-built buttons.
  renderArmed(STATE.armed);

  var dd = $("drilldown");
  dd.classList.add("open");
  dd.setAttribute("aria-hidden", "false");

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

function tickClock() {
  var el = $("clock");
  if (!el) return;
  var d = new Date();
  function p(n) {
    return (n < 10 ? "0" : "") + n;
  }
  el.textContent = p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds());
}

function initDashboard() {
  // Rail taps open drill-downs.
  var items = document.querySelectorAll(".rail__item");
  for (var i = 0; i < items.length; i++) {
    items[i].addEventListener("click", function () {
      openDrilldown(this.getAttribute("data-category"));
    });
  }
  var close = $("drill-close");
  if (close) close.addEventListener("click", closeDrilldown);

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
