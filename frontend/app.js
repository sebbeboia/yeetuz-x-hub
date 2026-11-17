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
    // WiFi has a live, backend-wired drill-down (scan / select / attack / loot).
    buildWifiPanel(body);
  } else {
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
  wifiFetch("/api/wifi/scan")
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
  wifiFetch("/api/wifi/select", { indices: indices })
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

function buildWifiPanel(body) {
  wifiSelected = {};
  wifiAps = [];

  // Inline status/error line (device busy / not armed / no target / ...).
  var status = document.createElement("div");
  status.id = "wifi-status";
  status.className = "wifi-status";
  status.setAttribute("aria-live", "polite");
  body.appendChild(status);

  // RECON — always enabled (recon stays available while DISARMED).
  var recon = wifiSectionTitle("Recon");
  var reconList = document.createElement("div");
  reconList.className = "action-list";
  reconList.appendChild(wifiBtn("Scan", "action action--recon wifi-scan", wifiScan));
  reconList.appendChild(wifiBtn("Status", "action action--recon", wifiStatusShow));
  reconList.appendChild(wifiBtn("Loot", "action action--recon", wifiLoot));
  recon.appendChild(reconList);
  body.appendChild(recon);

  // AP list container (filled by Scan).
  var apsSec = wifiSectionTitle("Access points");
  var aps = document.createElement("div");
  aps.id = "wifi-aps";
  aps.className = "wifi-ap-list";
  apsSec.appendChild(aps);
  body.appendChild(apsSec);
  renderApList([]);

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
