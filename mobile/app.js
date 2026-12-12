/* YEETUZ-X Hub — phone PWA.
 *
 * Talks to the same FastAPI hub as the kiosk dashboard, over the same
 * /api and /ws surface. Remote access is token-gated (Authorization: Bearer,
 * or Sec-WebSocket-Protocol "yzx-auth, <token>" on the WebSocket). Every gated action is still enforced on the
 * server (ARMED + device lease); the UI only makes it easy to get it right.
 */
(() => {
  "use strict";

  const TOKEN_KEY = "yzx.token";
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const state = {
    token: localStorage.getItem(TOKEN_KEY) || "",
    armed: false,
    selWifi: new Set(),
    selMar: new Set(),
    ws: null,
    wsTimer: null,
    wsBackoff: 1000,
  };

  // ---------- helpers ----------------------------------------------------
  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function toast(message, kind = "info") {
    const el = $("#toast");
    el.textContent = message;
    el.className = `toast ${kind}`;
    el.hidden = false;
    clearTimeout(toast._t);
    toast._t = setTimeout(() => { el.hidden = true; }, 2800);
  }

  const ERROR_TEXT = {
    not_armed: "Ikke ARMED — arm hubben først",
    busy: "Enheten er opptatt",
    not_ready: "Enheten er ikke klar",
    no_selection: "Velg mål først",
    unplugged: "Enheten er koblet fra",
    not_allowed: "Kommandoen er ikke tillatt",
    unauthorized: "Ugyldig token",
    busy: "Enheten er opptatt, prøv igjen",
    no_loot: "Ingen fangster å knekke",
  };

  // The hub answers 409 "busy" BEFORE touching the device when the liveness
  // sweep holds its port, so retrying is safe for every route.
  const BUSY_RETRIES = 4;
  const BUSY_WAIT_MS = 350;

  async function api(path, { method = "GET", body } = {}) {
    for (let attempt = 0; ; attempt += 1) {
      const result = await apiOnce(path, method, body);
      if (result.busy && attempt < BUSY_RETRIES) {
        await new Promise((r) => setTimeout(r, BUSY_WAIT_MS));
        continue;
      }
      if (result.busy) throw { code: "busy", message: ERROR_TEXT.busy };
      return result.data;
    }
  }

  async function apiOnce(path, method, body) {
    const headers = { Accept: "application/json" };
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let res;
    try {
      res = await fetch(path, {
        method,
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined,
        cache: "no-store",
      });
    } catch (err) {
      throw { code: "offline", message: "Ingen kontakt med hub" };
    }
    let data = null;
    try { data = await res.json(); } catch (_) { /* empty body */ }
    if (res.status === 409 && data && data.detail === "busy") {
      return { busy: true };
    }
    if (res.status === 401) {
      showAuth("Ugyldig eller manglende token");
      throw { code: "unauthorized", message: ERROR_TEXT.unauthorized };
    }
    if (!res.ok) {
      const code = (data && (data.error || data.detail)) || `http_${res.status}`;
      throw { code, message: ERROR_TEXT[code] || code };
    }
    return { data };
  }

  function reportError(err) {
    toast(err.message || "Feil", "err");
  }

  // ---------- auth -------------------------------------------------------
  function showAuth(message) {
    $("#app").hidden = true;
    $("#tabs").hidden = true;
    $("#auth").hidden = false;
    const errEl = $("#authErr");
    errEl.textContent = message || "";
    errEl.hidden = !message;
    closeSocket();
  }

  function showApp() {
    $("#auth").hidden = true;
    $("#app").hidden = false;
    $("#tabs").hidden = false;
  }

  $("#authForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const token = $("#tokenInput").value.trim();
    if (!token) return;
    state.token = token;
    localStorage.setItem(TOKEN_KEY, token);
    try {
      await refreshStatus();
      showApp();
      openSocket();
      loadFlipperInfo();
    } catch (err) {
      if (err.code !== "unauthorized") reportError(err);
    }
  });

  // ---------- tabs -------------------------------------------------------
  function selectTab(name) {
    $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    $$(".view").forEach((v) => { v.hidden = v.id !== `v-${name}`; });
    if (name === "flipper") loadFlipperInfo();
  }
  $("#tabs").addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-tab]");
    if (btn) selectTab(btn.dataset.tab);
  });

  // ---------- status / devices ------------------------------------------
  function renderArm() {
    const btn = $("#armBtn");
    btn.textContent = state.armed ? "ARMED" : "SAFE";
    btn.classList.toggle("safe", !state.armed);
    btn.classList.toggle("armed", state.armed);
  }

  function renderDevices(devices) {
    const list = $("#devices");
    list.innerHTML = (devices || []).map((d) => {
      const cls = d.state === "READY" ? "ok" : d.state === "BUSY" ? "busy" : d.state === "UNAVAILABLE" ? "warn" : "off";
      return `<li><span class="dot ${cls}"></span>
        <strong>${esc(d.kind)}</strong>
        <span class="muted">${esc(d.state)}${d.port ? " · " + esc(d.port) : ""}${d.firmware ? " · " + esc(d.firmware) : ""}</span></li>`;
    }).join("") || `<li class="muted">Ingen enheter registrert</li>`;
    const anyReady = (devices || []).some((d) => d.state === "READY" || d.state === "BUSY");
    $("#conn").className = `dot ${anyReady ? "ok" : "warn"}`;
    $("#conn").title = "tilkoblet";
  }

  function renderPower(power) {
    if (!power) return;
    const flags = [];
    if (power.throttled) flags.push("throttled");
    if (power.undervolt) flags.push("undervolt");
    $("#power").textContent = `${power.source}${flags.length ? " · " + flags.join(", ") : ""}`;
  }

  function applyStatus(s) {
    state.armed = !!s.armed;
    renderArm();
    renderDevices(s.devices);
    renderPower(s.power);
    if (typeof s.crackable === "number") $("#crackable").textContent = s.crackable;
  }

  async function refreshStatus() {
    const s = await api("/api/status");
    applyStatus(s);
    return s;
  }

  $("#armBtn").addEventListener("click", async () => {
    const want = !state.armed;
    if (want && !window.confirm("ARM hubben? Angrep blir da mulig.")) return;
    try {
      const r = await api(want ? "/api/arm" : "/api/disarm", { method: "POST" });
      state.armed = !!r.armed;
      renderArm();
      toast(state.armed ? "ARMED" : "SAFE");
    } catch (err) { reportError(err); }
  });

  // ---------- live feed --------------------------------------------------
  function addEvent(text) {
    const list = $("#events");
    const li = document.createElement("li");
    const time = new Date().toLocaleTimeString("nb-NO");
    li.innerHTML = `<span class="muted">${time}</span> ${esc(text)}`;
    list.prepend(li);
    while (list.children.length > 60) list.lastElementChild.remove();
  }

  function openSocket() {
    closeSocket();
    if (!state.token) return;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    // The token travels as a subprotocol, never in the URL (URLs end up in logs).
    const ws = new WebSocket(`${proto}://${location.host}/ws`, ["yzx-auth", state.token]);
    state.ws = ws;
    ws.onopen = () => { state.wsBackoff = 1000; $("#conn").className = "dot ok"; };
    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch (_) { return; }
      handleWs(msg);
    };
    ws.onclose = () => {
      $("#conn").className = "dot off";
      state.ws = null;
      // Stay quiet after logout / auth failure (login screen is showing).
      if (!state.token || $("#app").hidden) return;
      clearTimeout(state.wsTimer);
      state.wsTimer = setTimeout(openSocket, state.wsBackoff);
      state.wsBackoff = Math.min(state.wsBackoff * 2, 15000);
    };
  }

  function closeSocket() {
    clearTimeout(state.wsTimer);
    if (state.ws) {
      state.ws.onclose = null;
      state.ws.close();
      state.ws = null;
    }
  }

  function handleWs(msg) {
    switch (msg.type) {
      case "snapshot":
        applyStatus(msg);
        break;
      case "status":
        renderDevices(msg.devices);
        state.armed = !!msg.armed;
        renderArm();
        break;
      case "summary":
        break;
      case "events":
        (msg.events || []).forEach((e) => addEvent(`${e.label}${e.detail ? " — " + e.detail : ""}`));
        break;
      case "wifi":
        if (msg.action) addEvent(`${msg.action} ${msg.ok ? "ok" : "fail"}`);
        if (typeof msg.crackable === "number") $("#crackable").textContent = msg.crackable;
        break;
      default:
        break;
    }
  }

  // ---------- AP lists (WiFi + Marauder) ---------------------------------
  function renderAps(listEl, aps, selected) {
    if (!aps || !aps.length) {
      listEl.innerHTML = `<li class="muted">Ingen nettverk funnet</li>`;
      return;
    }
    listEl.innerHTML = aps.map((ap, i) => `
      <li class="ap ${selected.has(i) ? "sel" : ""}" data-idx="${i}">
        <div><strong>${esc(ap.ssid || "<skjult>")}</strong>
          <span class="muted">ch ${esc(ap.channel)} · ${esc(ap.rssi)} dBm · ${esc(ap.enc)}</span></div>
        <div class="muted small">${esc(ap.bssid)} · klienter ${esc(ap.clients)}</div>
      </li>`).join("");
  }

  function bindApList(listEl, selected) {
    listEl.addEventListener("click", (ev) => {
      const li = ev.target.closest("li.ap");
      if (!li) return;
      const idx = Number(li.dataset.idx);
      if (selected.has(idx)) selected.delete(idx); else selected.add(idx);
      li.classList.toggle("sel", selected.has(idx));
    });
  }

  // ---------- action router ---------------------------------------------
  const ACTIONS = {
    "wifi:scan": () => post("/api/wifi/scan", null, (r) => {
      state.selWifi.clear();
      renderAps($("#wifiAps"), r.aps, state.selWifi);
      showOut("#wifiOut", `${r.aps.length} nettverk`);
    }),
    "wifi:select": () => post("/api/wifi/select", { indices: [...state.selWifi] }, () => {
      showOut("#wifiOut", `Valgt ${state.selWifi.size} mål`);
    }),
    "wifi:status": () => post("/api/wifi/status", null, (r) => showOut("#wifiOut", JSON.stringify(r.status, null, 2))),
    "wifi:stop": () => post("/api/wifi/stop", null, () => showOut("#wifiOut", "stoppet")),
    "wifi:deauth": () => post("/api/wifi/deauth", null, (r) => showOut("#wifiOut", JSON.stringify(r.result ?? r))),
    "wifi:evil": () => post("/api/wifi/evil", null, (r) => showOut("#wifiOut", JSON.stringify(r.result ?? r))),
    "wifi:beacon": () => post("/api/wifi/beacon", null, (r) => showOut("#wifiOut", JSON.stringify(r.result ?? r))),
    "wifi:pnl": () => post("/api/wifi/pnl", null, (r) => showOut("#wifiOut", JSON.stringify(r.result ?? r))),

    "mar:scan": () => post("/api/marauder/scan", null, (r) => {
      state.selMar.clear();
      renderAps($("#marAps"), r.aps, state.selMar);
      showOut("#marOut", `${r.aps.length} nettverk`);
    }),
    "mar:select": () => post("/api/marauder/select", { indices: [...state.selMar] }, () => {
      showOut("#marOut", `Valgt ${state.selMar.size} mål`);
    }),
    "mar:stop": () => post("/api/marauder/stop", null, () => showOut("#marOut", "stoppet")),
    "mar:wardrive": () => post("/api/marauder/wardrive", null, () => showOut("#marOut", "wardrive startet")),
    "mar:monitor": () => post("/api/marauder/monitor", null, () => showOut("#marOut", "monitor startet")),
    "mar:deauth": () => post("/api/marauder/deauth", null, (r) => showOut("#marOut", JSON.stringify(r.result ?? r))),
    "mar:handshake": () => post("/api/marauder/handshake", { targeted: true }, (r) => showOut("#marOut", JSON.stringify(r.result ?? r))),
    "mar:probe": () => post("/api/marauder/probe", null, (r) => showOut("#marOut", JSON.stringify(r.result ?? r))),
    "mar:beacon": () => post("/api/marauder/beacon", { mode: "r" }, (r) => showOut("#marOut", JSON.stringify(r.result ?? r))),
    "mar:rickroll": () => post("/api/marauder/rickroll", null, (r) => showOut("#marOut", JSON.stringify(r.result ?? r))),
  };

  async function post(path, body, onOk) {
    try {
      const r = await api(path, { method: "POST", body });
      if (onOk) onOk(r);
      if (r && r.ok !== false) toast("OK");
    } catch (err) { reportError(err); }
  }

  function showOut(sel, text) {
    $(sel).textContent = text;
  }

  document.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-act]");
    if (!btn) return;
    const confirmText = btn.dataset.confirm;
    if (confirmText && !window.confirm(confirmText)) return;
    const handler = ACTIONS[btn.dataset.act];
    if (handler) handler();
  });

  bindApList($("#wifiAps"), state.selWifi);
  bindApList($("#marAps"), state.selMar);

  // ---------- flipper ----------------------------------------------------
  async function loadFlipperInfo() {
    if (!state.token) return;
    try {
      const r = await api("/api/flipper/info");
      const info = r.info || {};
      const keys = ["hardware.model", "hardware.name", "hardware.uid", "firmware.origin.fork",
        "firmware.version", "firmware.api.major", "firmware.api.minor", "radio.ble.mac"];
      const summary = keys.filter((k) => info[k] !== undefined).map((k) => `${k}: ${info[k]}`);
      $("#flipperInfo").textContent = summary.length
        ? summary.join("\n")
        : "Ingen svar fra Flipper (koblet fra eller opptatt)";
    } catch (err) {
      $("#flipperInfo").textContent = err.message || "–";
    }
  }
  $("#flipperRefresh").addEventListener("click", loadFlipperInfo);

  $("#flipperCmdForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const line = $("#flipperCmd").value.trim();
    if (!line) return;
    try {
      const r = await api("/api/flipper/cmd", { method: "POST", body: { line } });
      $("#flipperOut").textContent = (r.lines || []).join("\n") + (r.truncated ? "\n… (avkortet)" : "");
    } catch (err) { reportError(err); }
  });

  $("#flipperLaunchForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const app = $("#flipperApp").value.trim();
    if (!app) return;
    if (!window.confirm(`Åpne «${app}» på Flipper?`)) return;
    try {
      await api("/api/flipper/launch", { method: "POST", body: { app } });
      toast(`Startet ${app}`);
    } catch (err) { reportError(err); }
  });

  // ---------- boot -------------------------------------------------------
  async function boot() {
    if ("serviceWorker" in navigator && window.isSecureContext) {
      navigator.serviceWorker.register("sw.js", { scope: "./" }).catch(() => {});
    }
    if (!state.token) { showAuth(""); return; }
    try {
      await refreshStatus();
      showApp();
      openSocket();
      loadFlipperInfo();
    } catch (err) {
      if (err.code === "unauthorized") return; // showAuth already ran
      showApp();
      toast(err.message || "Ingen kontakt med hub", "err");
      openSocket();
    }
  }

  boot();
})();
