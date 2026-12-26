(() => {
  "use strict";

  const state = {
    route: "home", // home | new | match | handoff
    matches: [],
    match: null,
    isUmpire: false,
    session: null,
    revokedReason: null,
    activeDeviceCount: 0,
    publicUrl: "",
    activeTab: "live", // live | scorecard | overs | commentary
    sseStatus: "idle", // idle | live | reconnecting
    sse: null,
    handoffToken: null,
    handoffPreview: null,
    serverInfo: null,
    battery: null, // { level, charging }
    theme: localStorage.getItem("stryk_theme") || "dark",
    busy: false,
    modalCleanup: null,
    user: null,
    authChecked: false,
    newSquadA: [],
    newSquadB: [],
    newImpactA: [],
    newImpactB: [],
    newImpactEnabled: false,
  };

  document.documentElement.setAttribute("data-theme", state.theme);

  const $app = document.getElementById("app");
  const $modalRoot = document.getElementById("modal-root");
  const $toastRoot = document.getElementById("toast-root");

  // --- Utilities ---
  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toast(msg, kind = "info") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    $toastRoot.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 0.2s ease";
      setTimeout(() => el.remove(), 220);
    }, 3200);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        ...(opts.headers || {}),
      },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.error || `Request failed (${res.status})`);
      err.status = res.status;
      err.code = data.code;
      err.data = data;
      throw err;
    }
    return data;
  }

  function copyText(text, label = "Link copied!") {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(
        () => toast(label, "success"),
        () => fallbackCopy(text, label)
      );
    } else {
      fallbackCopy(text, label);
    }
  }

  function fallbackCopy(text, label) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
      toast(label, "success");
    } catch {
      toast("Could not copy — please select and copy manually.", "error");
    }
    ta.remove();
  }

  function toggleTheme() {
    state.theme = state.theme === "light" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", state.theme);
    localStorage.setItem("stryk_theme", state.theme);
    render();
  }

  function formatRelTime(iso) {
    if (!iso) return "";
    const diff = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
    if (diff < 60) return "just now";
    if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
    return new Date(iso).toLocaleDateString();
  }

  function formatExpiry(iso) {
    if (!iso) return "Never expires";
    const ms = new Date(iso).getTime() - Date.now();
    if (ms <= 0) return "Expired";
    const mins = Math.ceil(ms / 60000);
    if (mins < 60) return `Expires in ${mins}m`;
    const hrs = Math.ceil(mins / 60);
    return `Expires in ${hrs}h`;
  }

  function ballPillClass(b) {
    if (b.is_wicket) return "wicket";
    if (b.extra_type) return "extra";
    if (b.bat_runs === 6) return "six";
    if (b.bat_runs === 4) return "four";
    if (b.bat_runs === 0) return "dot";
    return "";
  }

  function statusBadgeHtml(status) {
    if (status === "live") {
      return `<span class="badge badge-live"><span class="pulse-dot"></span>Live</span>`;
    }
    if (status === "innings_break") {
      return `<span class="badge badge-break">Innings Break</span>`;
    }
    if (status === "completed") {
      return `<span class="badge badge-done">Completed</span>`;
    }
    return `<span class="badge badge-spectator">${esc(status)}</span>`;
  }

  // --- Icons ---
  const icons = {
    ball: `<svg width="20" height="20" viewBox="0 0 64 64" fill="none"><circle cx="32" cy="32" r="21" fill="#DC2626"/><path d="M19 16c10 13 16 19 26 32" stroke="#FEF2F2" stroke-width="4" stroke-dasharray="5 4" stroke-linecap="round"/></svg>`,
    share: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.59" y1="13.51" x2="15.42" y2="17.49"/><line x1="15.41" y1="6.51" x2="8.59" y2="10.49"/></svg>`,
    lock: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>`,
    shield: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/></svg>`,
    eye: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>`,
    qr: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><path d="M14 14h3v3h-3zM20 14v3M14 20h7"/></svg>`,
    undo: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13"/></svg>`,
    swap: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 3l4 4-4 4"/><path d="M20 7H4"/><path d="M8 21l-4-4 4-4"/><path d="M4 17h16"/></svg>`,
    sun: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></svg>`,
    moon: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>`,
    battery: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="1" y="6" width="18" height="12" rx="2"/><line x1="23" y1="13" x2="23" y2="11"/></svg>`,
    plus: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>`,
    copy: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>`,
    download: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>`,
    trophy: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9H4.5a2.5 2.5 0 0 1 0-5H6"/><path d="M18 9h1.5a2.5 2.5 0 0 0 0-5H18"/><path d="M4 22h16"/><path d="M10 14.66V17c0 .55-.47.98-.97 1.21C7.85 18.75 7 20.24 7 22"/><path d="M14 14.66V17c0 .55.47.98.97 1.21C16.15 18.75 17 20.24 17 22"/><path d="M18 2H6v7a6 6 0 0 0 12 0V2Z"/></svg>`,
    zap: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>`,
    camera: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>`,
    close: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>`,
  };

  // --- Battery Status API (Optional enhancement for umpires on phones) ---
  if (navigator.getBattery) {
    navigator.getBattery().then((bat) => {
      const update = () => {
        state.battery = { level: Math.round(bat.level * 100), charging: bat.charging };
        if (state.route === "match" && state.isUmpire) render();
      };
      update();
      bat.addEventListener("levelchange", update);
      bat.addEventListener("chargingchange", update);
    }).catch(() => {});
  }

  // --- SSE Real-Time Sync ---
  function closeSSE() {
    if (state.sse) {
      state.sse.close();
      state.sse = null;
    }
    state.sseStatus = "idle";
  }

  function connectSSE(matchId) {
    closeSSE();
    state.sseStatus = "reconnecting";
    const es = new EventSource(`/api/matches/${encodeURIComponent(matchId)}/stream`);
    state.sse = es;

    es.onopen = () => {
      state.sseStatus = "live";
      updateSseChip();
    };

    es.addEventListener("update", (ev) => {
      try {
        const data = JSON.parse(ev.data);
        if (state.match && state.match.id === matchId && data.state) {
          state.match = data.state;
          if (typeof data.active_device_count === "number") {
            state.activeDeviceCount = data.active_device_count;
          }
          state.sseStatus = "live";
          render();
        }
      } catch {}
    });

    es.addEventListener("control_transferred", () => {
      if (state.match && state.match.id === matchId) {
        // Re-fetch match to verify if THIS session is still the active umpire
        refreshMatch(matchId).then(() => {
          if (!state.isUmpire && state.revokedReason === "transferred") {
            toast("Scoring control was transferred to another device.", "error");
          }
        });
      }
    });

    es.addEventListener("session_revoked", () => {
      if (state.match && state.match.id === matchId) {
        refreshMatch(matchId);
      }
    });

    es.onerror = () => {
      state.sseStatus = "reconnecting";
      updateSseChip();
    };
  }

  function updateSseChip() {
    const el = document.getElementById("sse-chip");
    if (!el) return;
    if (state.sseStatus === "live") {
      el.innerHTML = `<span class="pulse-dot"></span>Synced`;
      el.style.color = "var(--emerald-text)";
    } else {
      el.innerHTML = `Reconnecting…`;
      el.style.color = "var(--amber-text)";
    }
  }

  // --- Routing ---
  async function navigate(path, push = true) {
    closeModal();
    if (push) window.history.pushState(null, "", path);

    if (path === "/" || path === "") {
      closeSSE();
      state.route = "home";
      state.match = null;
      render();
      await loadMatches();
      return;
    }

    if (path === "/new") {
      closeSSE();
      if (state.authChecked && !state.user) {
        state.route = "home";
        window.history.replaceState(null, "", "/");
        render();
        await loadMatches();
        openAuthModal("login", () => navigate("/new"));
        return;
      }
      state.route = "new";
      state.newSquadA = [];
      state.newSquadB = [];
      state.newImpactA = [];
      state.newImpactB = [];
      state.newImpactEnabled = false;
      render();
      return;
    }

    const mHandoff = path.match(/^\/handoff\/([^/]+)$/);
    if (mHandoff) {
      closeSSE();
      const token = decodeURIComponent(mHandoff[1]);
      // Immediately strip the secret token from the browser address bar!
      window.history.replaceState(null, "", "/handoff");
      state.route = "handoff";
      state.handoffToken = token;
      state.handoffPreview = null;
      render();
      await loadHandoffPreview(token);
      return;
    }

    if (path === "/handoff") {
      state.route = "handoff";
      render();
      return;
    }

    const mMatch = path.match(/^\/match\/([^/]+)$/);
    if (mMatch) {
      const matchId = decodeURIComponent(mMatch[1]);
      state.route = "match";
      state.activeTab = "live";
      state.match = null;
      render();
      await refreshMatch(matchId);
      if (state.match) connectSSE(matchId);
      return;
    }

    navigate("/", false);
  }

  window.addEventListener("popstate", () => navigate(window.location.pathname, false));

  // --- Data Loading ---
  async function loadServerInfo() {
    try {
      state.serverInfo = await api("/api/info");
    } catch {}
  }

  async function loadCurrentUser() {
    try {
      const data = await api("/api/auth/me");
      state.user = data.user || null;
    } catch {
      state.user = null;
    } finally {
      state.authChecked = true;
    }
  }

  async function loadMatches() {
    try {
      const data = await api("/api/matches");
      state.matches = data.matches || [];
      if ("user" in data) state.user = data.user || null;
      if (state.route === "home") render();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function openAuthModal(initialMode = "login", onSuccess = null) {
    let mode = initialMode === "signup" ? "signup" : "login";

    const renderBody = () => `
      <div class="segmented" style="width:100%;margin-bottom:14px;">
        <button type="button" class="seg-btn ${mode === "login" ? "active" : ""}" id="auth-tab-login">Sign In</button>
        <button type="button" class="seg-btn ${mode === "signup" ? "active" : ""}" id="auth-tab-signup">Create Account</button>
      </div>
      <form id="auth-form" class="form-grid" style="grid-template-columns:1fr;">
        ${mode === "signup" ? `
          <div class="field">
            <label for="auth-display">Display Name (optional)</label>
            <input id="auth-display" class="input" placeholder="e.g. Ashwin" autocomplete="name" />
          </div>
        ` : ""}
        <div class="field">
          <label for="auth-username">Username</label>
          <input id="auth-username" class="input" placeholder="e.g. ashwin_cric" required minlength="3" maxlength="32" autocomplete="username" />
          ${mode === "signup" ? `<span class="hint">3–32 characters (letters, numbers, ".", "_", "-").</span>` : ""}
        </div>
        <div class="field">
          <label for="auth-password">Password</label>
          <input id="auth-password" class="input" type="password" placeholder="${mode === "signup" ? "At least 6 characters" : "Enter password"}" required minlength="${mode === "signup" ? 6 : 1}" autocomplete="${mode === "signup" ? "new-password" : "current-password"}" />
        </div>
        <button type="submit" class="btn btn-primary btn-lg btn-block" id="auth-submit-btn">
          ${mode === "signup" ? "Create Account" : "Sign In"}
        </button>
      </form>
      <div class="info-note mt-2" style="font-size:0.78rem;">
        Your match history stays private to your account across devices. Live spectator links &amp; Match Code + PIN still work without signing in.
      </div>
    `;

    const bind = () => {
      const tLogin = document.getElementById("auth-tab-login");
      const tSignup = document.getElementById("auth-tab-signup");
      if (tLogin) tLogin.onclick = () => { mode = "login"; openAuthModal("login", onSuccess); };
      if (tSignup) tSignup.onclick = () => { mode = "signup"; openAuthModal("signup", onSuccess); };
      const form = document.getElementById("auth-form");
      if (form) {
        form.onsubmit = async (e) => {
          e.preventDefault();
          const btn = document.getElementById("auth-submit-btn");
          if (btn) btn.disabled = true;
          try {
            const payload = {
              username: document.getElementById("auth-username").value.trim(),
              password: document.getElementById("auth-password").value,
            };
            if (mode === "signup") {
              payload.display_name = document.getElementById("auth-display").value.trim();
            }
            const data = await api(mode === "signup" ? "/api/auth/signup" : "/api/auth/login", {
              method: "POST",
              body: JSON.stringify(payload),
            });
            state.user = data.user;
            closeModal();
            toast(mode === "signup" ? `Welcome, ${data.user.display_name}!` : `Signed in as ${data.user.display_name}`, "success");
            await loadMatches();
            if (typeof onSuccess === "function") {
              onSuccess(data.user);
            } else {
              render();
            }
          } catch (err) {
            if (btn) btn.disabled = false;
            toast(err.message, "error");
          }
        };
      }
    };

    openModal(mode === "signup" ? "Create Stryk! Account" : "Sign In to Stryk!", renderBody(), "", bind);
  }

  async function signOutUser() {
    try {
      await api("/api/auth/logout", { method: "POST", body: JSON.stringify({}) });
    } catch {}
    state.user = null;
    state.matches = [];
    toast("Signed out", "info");
    if (state.route === "new") {
      await navigate("/");
    } else {
      render();
    }
  }

  async function refreshMatch(matchId) {
    try {
      const data = await api(`/api/matches/${encodeURIComponent(matchId)}`);
      state.match = data.match;
      state.isUmpire = Boolean(data.is_umpire);
      state.session = data.session || null;
      state.revokedReason = data.revoked_reason || null;
      state.activeDeviceCount = data.active_device_count || 0;
      state.publicUrl = data.public_url || `${window.location.origin}/match/${matchId}`;
      if (state.route === "match") render();
    } catch (err) {
      toast(err.message, "error");
      if (err.status === 404) navigate("/");
    }
  }

  async function loadHandoffPreview(token) {
    try {
      state.handoffPreview = await api(`/api/handoff/preview?token=${encodeURIComponent(token)}`);
    } catch (err) {
      state.handoffPreview = { valid: false, reason: err.message };
    }
    render();
  }

  async function sendEvent(eventType, payload = {}) {
    if (!state.match || state.busy) return null;
    state.busy = true;
    try {
      const data = await api(`/api/matches/${encodeURIComponent(state.match.id)}/events`, {
        method: "POST",
        body: JSON.stringify({
          event_type: eventType,
          payload,
          expected_version: state.match.version,
        }),
      });
      state.match = data.match;
      state.activeDeviceCount = data.active_device_count;
      state.busy = false;
      render();
      return data.match;
    } catch (err) {
      state.busy = false;
      if (err.code === "CONTROL_TRANSFERRED") {
        state.isUmpire = false;
        state.revokedReason = "transferred";
        render();
      } else if (err.code === "VERSION_CONFLICT" && err.data && err.data.match) {
        state.match = err.data.match;
        render();
      }
      toast(err.message, "error");
      return null;
    }
  }

  async function undoLast() {
    if (!state.match || state.busy) return;
    state.busy = true;
    try {
      const data = await api(`/api/matches/${encodeURIComponent(state.match.id)}/undo`, {
        method: "POST",
        body: JSON.stringify({ expected_version: state.match.version }),
      });
      state.match = data.match;
      state.busy = false;
      toast("Last action undone", "success");
      render();
    } catch (err) {
      state.busy = false;
      if (err.code === "CONTROL_TRANSFERRED") {
        state.isUmpire = false;
        state.revokedReason = "transferred";
        render();
      }
      toast(err.message, "error");
    }
  }

  // --- Modals ---
  function openModal(title, bodyHtml, footerHtml = "", onBind = null) {
    closeModal();
    $modalRoot.innerHTML = `
      <div class="modal-backdrop" id="modal-backdrop">
        <div class="modal" role="dialog" aria-modal="true" aria-label="${esc(title)}">
          <div class="modal-header">
            <h3>${esc(title)}</h3>
            <button class="btn btn-ghost btn-icon" id="modal-close" aria-label="Close">${icons.close}</button>
          </div>
          <div class="modal-body">${bodyHtml}</div>
          ${footerHtml ? `<div class="modal-footer">${footerHtml}</div>` : ""}
        </div>
      </div>
    `;
    document.getElementById("modal-close").onclick = closeModal;
    document.getElementById("modal-backdrop").onclick = (e) => {
      if (e.target.id === "modal-backdrop") closeModal();
    };
    const onKey = (e) => {
      if (e.key === "Escape") closeModal();
    };
    document.addEventListener("keydown", onKey);
    state.modalCleanup = () => document.removeEventListener("keydown", onKey);
    if (onBind) onBind();
  }

  function closeModal() {
    if (state.modalCleanup) {
      state.modalCleanup();
      state.modalCleanup = null;
    }
    $modalRoot.innerHTML = "";
  }

  // --- PIN Unlock Modal ---
  function openPinModal(prefillCode = "") {
    const html = `
      <div class="info-note mb-2">
        Use your Match Code and Umpire PIN to unlock scoring on this device — helpful if your previous phone battery died before sharing a handoff link.
      </div>
      <form id="pin-login-form" class="form-grid" style="grid-template-columns:1fr;">
        <div class="field">
          <label for="pin-code">Match Code</label>
          <input id="pin-code" class="input mono" placeholder="STRYK-4829" value="${esc(prefillCode)}" required autocomplete="off" />
        </div>
        <div class="field">
          <label for="pin-val">Umpire PIN</label>
          <input id="pin-val" class="input mono" type="password" inputmode="numeric" pattern="[0-9]{4,8}" placeholder="4–8 digit PIN" required />
        </div>
        <div class="field">
          <label style="display:flex;align-items:center;gap:8px;cursor:pointer;">
            <input id="pin-takeover" type="checkbox" checked />
            <span>Revoke other active devices (Single-umpire takeover)</span>
          </label>
          <span class="hint">Recommended so an old device can't accidentally double-score.</span>
        </div>
        <button type="submit" class="btn btn-primary btn-lg btn-block mt-1">${icons.lock} Unlock Umpire Console</button>
      </form>
    `;
    openModal("Unlock as Umpire", html, "", () => {
      document.getElementById("pin-login-form").onsubmit = async (e) => {
        e.preventDefault();
        const match_code = document.getElementById("pin-code").value.trim();
        const pin = document.getElementById("pin-val").value.trim();
        const takeover = document.getElementById("pin-takeover").checked;
        try {
          const data = await api("/api/auth/pin-login", {
            method: "POST",
            body: JSON.stringify({ match_code, pin, takeover }),
          });
          closeModal();
          state.match = data.match;
          state.isUmpire = true;
          state.session = data.session;
          state.revokedReason = null;
          state.activeDeviceCount = data.active_device_count;
          state.publicUrl = data.public_url;
          toast("Unlocked! You can score this match.", "success");
          if (state.route !== "match" || !window.location.pathname.endsWith(data.match.id)) {
            window.history.pushState(null, "", `/match/${data.match.id}`);
            state.newSquadA = [];
            state.newSquadB = [];
            state.newImpactA = [];
            state.newImpactB = [];
            state.newImpactEnabled = false;
            state.route = "match";
            connectSSE(data.match.id);
          }
          render();
        } catch (err) {
          toast(err.message, "error");
        }
      };
    });
  }

  // --- Handoff & Access Control Modal (Star Feature!) ---
  function openHandoffModal(initialTab = "share") {
    if (!state.match || !state.isUmpire) return;
    const isLocalhost = ["localhost", "127.0.0.1"].includes(window.location.hostname);
    const lanUrl = state.serverInfo && state.serverInfo.lan_url;
    const defaultOrigin = isLocalhost && lanUrl ? lanUrl : window.location.origin;

    let currentTab = initialTab;
    let generated = null;

    const renderBody = async () => {
      const tabBar = `
        <div class="tabs" style="margin-bottom:14px;">
          <button class="tab-btn ${currentTab === "share" ? "active" : ""}" id="ho-tab-share">Transfer / Share Link</button>
          <button class="tab-btn ${currentTab === "access" ? "active" : ""}" id="ho-tab-access">Devices (${state.activeDeviceCount})</button>
        </div>
      `;

      if (currentTab === "share") {
        const lanWarning = isLocalhost && lanUrl
          ? `<div class="warn-note mb-2">
              <strong>On local Wi-Fi?</strong> We've set the link to <span class="mono">${esc(lanUrl)}</span> so another phone on the same Wi-Fi can open/scan it directly.
             </div>`
          : "";

        const content = `
          ${tabBar}
          <p class="small muted" style="margin:0 0 12px;">
            Battery running low? Generate a special continuation link or QR code to pick up scoring from ball <strong>${esc(activeInnings().overs_display)}</strong> on another device.
          </p>
          ${lanWarning}
          <div class="form-grid" style="grid-template-columns:1fr;gap:11px;">
            <div class="field">
              <label>Access Mode</label>
              <div class="segmented" id="ho-mode-seg">
                <button type="button" class="seg-btn active" data-mode="takeover">One-Time Takeover</button>
                <button type="button" class="seg-btn" data-mode="shared">Co-Umpire Shared</button>
              </div>
              <span class="hint" id="ho-mode-hint">Burns after first use & locks out this device so two phones can't double-score.</span>
            </div>
            <div class="form-grid">
              <div class="field">
                <label for="ho-exp">Link Expiry</label>
                <select id="ho-exp" class="select">
                  <option value="15">15 minutes</option>
                  <option value="60" selected>1 hour</option>
                  <option value="360">6 hours</option>
                  <option value="1440">24 hours</option>
                  <option value="0">Never (until revoked)</option>
                </select>
              </div>
              <div class="field">
                <label for="ho-label">Device Label (optional)</label>
                <input id="ho-label" class="input" placeholder="e.g. Backup phone" />
              </div>
            </div>
            <button class="btn btn-primary btn-block" id="ho-generate">${icons.qr} Generate Handoff Link & QR</button>
          </div>
          <div id="ho-result"></div>
          <div class="divider"></div>
          <div class="field">
            <label>Public Read-Only Spectator Link (safe for group chats)</label>
            <div class="link-copy-row">
              <input class="input" readonly value="${esc(defaultOrigin + "/match/" + state.match.id)}" id="pub-link-input" />
              <button class="btn" id="copy-pub-btn">${icons.copy} Copy</button>
            </div>
            <span class="hint">Spectators can watch live scores & scorecards only — zero edit access.</span>
          </div>
        `;
        openModal("Umpire Handoff & Sharing", content, "", () => bindShare(defaultOrigin));
      } else {
        openModal("Umpire Handoff & Sharing", `${tabBar}<div class="empty-state small">Loading active devices & links…</div>`, "", bindTabs);
        try {
          const info = await api(`/api/matches/${encodeURIComponent(state.match.id)}/sessions`);
          const sessHtml = info.sessions.map((s) => `
            <div class="list-item">
              <div>
                <strong>${esc(s.device_label)}</strong>
                ${s.is_current ? `<span class="badge badge-umpire" style="margin-left:6px;">This device</span>` : ""}
                <div class="small muted">Active ${formatRelTime(s.last_seen_at)}</div>
              </div>
              ${s.is_current ? "" : `<button class="btn btn-danger btn-sm" data-revoke-sess="${esc(s.id)}">Revoke</button>`}
            </div>
          `).join("") || `<div class="small muted">No active sessions.</div>`;

          const linksHtml = info.handoff_links.map((ln) => `
            <div class="list-item">
              <div>
                <strong>${ln.mode === "takeover" ? "One-Time Takeover" : "Co-Umpire Shared"}</strong>
                ${ln.label ? ` · ${esc(ln.label)}` : ""}
                <div class="small muted">
                  Status: <strong>${esc(ln.status)}</strong> · ${formatExpiry(ln.expires_at)}
                </div>
              </div>
              ${ln.status === "active" ? `<button class="btn btn-danger btn-sm" data-revoke-link="${esc(ln.id)}">Revoke</button>` : ""}
            </div>
          `).join("") || `<div class="small muted">No handoff links created yet.</div>`;

          const html = `
            ${tabBar}
            <div class="mb-2">
              <div class="small" style="font-weight:750;margin-bottom:8px;">Active Umpire Devices</div>
              ${sessHtml}
            </div>
            <div class="mb-2">
              <div class="small" style="font-weight:750;margin-bottom:8px;">Handoff Links History</div>
              ${linksHtml}
            </div>
            <div class="divider"></div>
            <div class="field mb-2">
              <label for="new-pin-input">Change Umpire PIN</label>
              <div class="link-copy-row">
                <input id="new-pin-input" class="input mono" type="password" inputmode="numeric" placeholder="New 4–8 digit PIN" />
                <button class="btn" id="update-pin-btn">Update PIN</button>
              </div>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <button class="btn btn-sm" id="logout-device-btn">Sign Out This Device</button>
              <button class="btn btn-danger btn-sm" id="delete-match-btn">Delete Match</button>
            </div>
          `;
          openModal("Umpire Handoff & Sharing", html, "", () => {
            bindTabs();
            document.querySelectorAll("[data-revoke-sess]").forEach((btn) => {
              btn.onclick = async () => {
                await api(`/api/matches/${state.match.id}/sessions/${btn.dataset.revokeSess}`, { method: "DELETE" });
                toast("Device revoked", "success");
                state.activeDeviceCount = Math.max(1, state.activeDeviceCount - 1);
                renderBody();
              };
            });
            document.querySelectorAll("[data-revoke-link]").forEach((btn) => {
              btn.onclick = async () => {
                await api(`/api/matches/${state.match.id}/handoff/${btn.dataset.revokeLink}`, { method: "DELETE" });
                toast("Handoff link revoked", "success");
                renderBody();
              };
            });
            document.getElementById("update-pin-btn").onclick = async () => {
              const pin = document.getElementById("new-pin-input").value.trim();
              try {
                await api(`/api/matches/${state.match.id}/pin`, {
                  method: "POST",
                  body: JSON.stringify({ pin }),
                });
                document.getElementById("new-pin-input").value = "";
                toast("Umpire PIN updated", "success");
              } catch (err) {
                toast(err.message, "error");
              }
            };
            document.getElementById("logout-device-btn").onclick = async () => {
              await api(`/api/matches/${state.match.id}/logout`, { method: "POST" });
              closeModal();
              state.isUmpire = false;
              state.session = null;
              toast("Signed out. Match is now read-only on this device.");
              render();
            };
            document.getElementById("delete-match-btn").onclick = async () => {
              if (!confirm("Delete this match and all ball-by-ball records permanently?")) return;
              await api(`/api/matches/${state.match.id}`, { method: "DELETE" });
              closeModal();
              toast("Match deleted");
              navigate("/");
            };
          });
        } catch (err) {
          toast(err.message, "error");
        }
      }
    };

    const bindTabs = () => {
      const s = document.getElementById("ho-tab-share");
      const a = document.getElementById("ho-tab-access");
      if (s) s.onclick = () => { currentTab = "share"; renderBody(); };
      if (a) a.onclick = () => { currentTab = "access"; renderBody(); };
    };

    const bindShare = (origin) => {
      bindTabs();
      let mode = "takeover";
      const hint = document.getElementById("ho-mode-hint");
      document.querySelectorAll("#ho-mode-seg .seg-btn").forEach((btn) => {
        btn.onclick = () => {
          mode = btn.dataset.mode;
          document.querySelectorAll("#ho-mode-seg .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
          hint.textContent = mode === "takeover"
            ? "Burns after first use & locks out this device so two phones can't double-score."
            : "Keeps both devices active as co-umpires until expired or manually revoked.";
        };
      });

      document.getElementById("copy-pub-btn").onclick = () => {
        copyText(document.getElementById("pub-link-input").value, "Spectator link copied!");
      };

      const renderGenerated = (res) => {
        const resultEl = document.getElementById("ho-result");
        if (!resultEl) return;
        const canNativeShare = !!navigator.share;
        resultEl.innerHTML = `
          <div class="qr-box">
            ${res.qr_svg}
            <div class="small muted">Scan with the backup device's camera</div>
          </div>
          <div class="field">
            <label>Secret Umpire Continuation Link (${res.mode === "takeover" ? "One-Time Takeover" : "Co-Umpire"})</label>
            <div class="link-copy-row">
              <input class="input" readonly value="${esc(res.url)}" id="ho-secret-url" />
              <button class="btn btn-primary" id="copy-ho-btn">${icons.copy} Copy</button>
            </div>
            <span class="hint">${formatExpiry(res.expires_at)} · Do NOT post this in spectator group chats!</span>
          </div>
          <div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap;">
            ${canNativeShare ? `<button class="btn btn-primary btn-block" id="native-share-btn">${icons.share} Share via WhatsApp / SMS / Apps</button>` : ""}
          </div>
        `;
        document.getElementById("copy-ho-btn").onclick = () => copyText(res.url, "Umpire handoff link copied!");
        const nativeBtn = document.getElementById("native-share-btn");
        if (nativeBtn) {
          nativeBtn.onclick = () => {
            navigator.share({
              title: `Stryk! Umpire Handoff — ${state.match.team_a} vs ${state.match.team_b}`,
              text: `Continue umpiring ${state.match.team_a} vs ${state.match.team_b} (${activeInnings().runs}/${activeInnings().wickets} in ${activeInnings().overs_display} ov):`,
              url: res.url,
            }).catch(() => {});
          };
        }
      };

      if (generated) renderGenerated(generated);

      document.getElementById("ho-generate").onclick = async () => {
        const exp = Number(document.getElementById("ho-exp").value);
        const label = document.getElementById("ho-label").value.trim();
        try {
          generated = await api(`/api/matches/${encodeURIComponent(state.match.id)}/handoff`, {
            method: "POST",
            body: JSON.stringify({
              mode,
              expires_minutes: exp || null,
              label,
              base_origin: origin,
            }),
          });
          renderGenerated(generated);
          toast("Special handoff link ready!", "success");
        } catch (err) {
          toast(err.message, "error");
        }
      };
    };

    renderBody();
  }

  // --- Scoring Helpers & Modals ---
  function activeInnings() {
    if (!state.match) return null;
    return state.match.innings[state.match.current_innings_index];
  }

  function squadForTeam(teamName) {
    if (!state.match) return [];
    return teamName === state.match.team_a ? state.match.squad_a : state.match.squad_b;
  }

  function availableBatters(inn) {
    const squad = squadForTeam(inn.batting_team);
    const out = new Set(inn.batters_list.filter((b) => b.is_out).map((b) => b.name.toLowerCase()));
    const onPitch = new Set([inn.striker, inn.non_striker].filter(Boolean).map((n) => n.toLowerCase()));
    return squad.filter((n) => !out.has(n.toLowerCase()) && !onPitch.has(n.toLowerCase()));
  }

  function availableBowlers(inn) {
    const squad = squadForTeam(inn.bowling_team);
    const prev = inn.last_bowler && inn.needs_new_bowler ? inn.last_bowler.toLowerCase() : null;
    return squad.filter((n) => !prev || n.toLowerCase() !== prev);
  }

  // --- Filterable Player Dropdown (Combobox) ---
  function renderComboInput(id, placeholder, value = "", required = false) {
    return `
      <div class="combo-wrap" data-combo-for="${esc(id)}">
        <input id="${esc(id)}" class="input combo-input" placeholder="${esc(placeholder)}" value="${esc(value)}" autocomplete="off" ${required ? "required" : ""} role="combobox" aria-autocomplete="list" aria-expanded="false" />
        <button type="button" class="combo-toggle" tabindex="-1" aria-label="Open player dropdown" title="Show players">&#9662;</button>
        <div class="combo-menu" role="listbox" hidden></div>
      </div>
    `;
  }

  function attachPlayerCombo(inputId, getOptions, opts = {}) {
    const input = document.getElementById(inputId);
    if (!input) return null;
    const wrap = input.closest(".combo-wrap");
    if (!wrap) return null;
    const toggleBtn = wrap.querySelector(".combo-toggle");
    const menu = wrap.querySelector(".combo-menu");
    let activeIdx = -1;
    let isOpen = false;
    let currentList = [];

    const getFiltered = (forceAll = false) => {
      const raw = (getOptions() || []).filter(Boolean);
      const exclude = opts.excludeFn ? (opts.excludeFn() || "").trim().toLowerCase() : "";
      const seen = new Set();
      const base = [];
      for (const name of raw) {
        const key = name.toLowerCase();
        if (seen.has(key)) continue;
        if (exclude && key === exclude) continue;
        seen.add(key);
        base.push(name);
      }
      if (forceAll) return { base, filtered: base };
      const q = input.value.trim().toLowerCase();
      if (!q) return { base, filtered: base };
      // If current input exactly matches an existing option, show all on open so switching is easy
      const filtered = base.filter((p) => p.toLowerCase().includes(q));
      return { base, filtered };
    };

    const positionMenu = () => {
      const rect = input.getBoundingClientRect();
      const spaceBelow = window.innerHeight - rect.bottom;
      const spaceAbove = rect.top;
      if (spaceBelow < 215 && spaceAbove > spaceBelow) {
        menu.classList.add("up");
      } else {
        menu.classList.remove("up");
      }
    };

    const renderMenu = (forceAll = false) => {
      const { base, filtered } = getFiltered(forceAll);
      const curVal = input.value.trim().toLowerCase();
      currentList = filtered;
      activeIdx = filtered.length ? Math.min(Math.max(activeIdx, 0), filtered.length - 1) : -1;

      if (!filtered.length) {
        const msg = !base.length
          ? (opts.emptyText || "No players in list — type a name directly.")
          : `No match for "${input.value.trim()}" — custom name allowed.`;
        menu.innerHTML = `<div class="combo-empty">${esc(msg)}</div>`;
        return;
      }

      menu.innerHTML = filtered
        .map((name, idx) => {
          const isSel = curVal && name.toLowerCase() === curVal;
          const isAct = idx === activeIdx;
          return `
            <button type="button" role="option" aria-selected="${isSel ? "true" : "false"}" class="combo-item${isSel ? " selected" : ""}${isAct ? " active" : ""}" data-combo-val="${esc(name)}">
              <span>${esc(name)}</span>
              ${isSel ? `<span class="combo-item-meta">&#10003; Selected</span>` : ""}
            </button>
          `;
        })
        .join("");

      menu.querySelectorAll(".combo-item").forEach((btn) => {
        btn.addEventListener("mousedown", (e) => {
          e.preventDefault();
          selectValue(btn.dataset.comboVal);
        });
      });
    };

    const open = (forceAll = false) => {
      isOpen = true;
      activeIdx = -1;
      renderMenu(forceAll);
      positionMenu();
      menu.hidden = false;
      input.setAttribute("aria-expanded", "true");
    };

    const close = () => {
      isOpen = false;
      activeIdx = -1;
      menu.hidden = true;
      input.setAttribute("aria-expanded", "false");
    };

    const selectValue = (val) => {
      input.value = val;
      close();
      if (opts.onSelect) opts.onSelect(val);
      input.dispatchEvent(new Event("change", { bubbles: true }));
    };

    input.addEventListener("focus", () => {
      const exactMatch = (getOptions() || []).some((p) => p.toLowerCase() === input.value.trim().toLowerCase());
      open(exactMatch);
    });
    input.addEventListener("click", () => {
      if (!isOpen) {
        const exactMatch = (getOptions() || []).some((p) => p.toLowerCase() === input.value.trim().toLowerCase());
        open(exactMatch);
      }
    });
    input.addEventListener("input", () => {
      activeIdx = 0;
      if (!isOpen) open(false);
      else {
        renderMenu(false);
        positionMenu();
      }
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (!isOpen) {
          open(true);
        } else if (currentList.length) {
          activeIdx = (activeIdx + 1) % currentList.length;
          renderMenu(false);
          const act = menu.querySelector(".combo-item.active");
          if (act) act.scrollIntoView({ block: "nearest" });
        }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (isOpen && currentList.length) {
          activeIdx = (activeIdx - 1 + currentList.length) % currentList.length;
          renderMenu(false);
          const act = menu.querySelector(".combo-item.active");
          if (act) act.scrollIntoView({ block: "nearest" });
        }
      } else if (e.key === "Enter" && isOpen && currentList.length && activeIdx >= 0) {
        e.preventDefault();
        selectValue(currentList[activeIdx]);
      } else if (e.key === "Escape" && isOpen) {
        e.preventDefault();
        e.stopPropagation();
        close();
      }
    });
    input.addEventListener("blur", () => {
      setTimeout(() => {
        if (document.activeElement !== input) close();
      }, 120);
    });

    if (toggleBtn) {
      toggleBtn.addEventListener("mousedown", (e) => {
        e.preventDefault();
        if (isOpen) {
          close();
        } else {
          input.focus();
          open(true);
        }
      });
    }

    return { refresh: () => { if (isOpen) renderMenu(false); }, close };
  }

  function openSetOpenersModal(mode = false) {
    const isSuperOverStart = mode === "super_over";
    const isSecondInnings = mode === true || mode === "second";
    const inn = activeInnings();
    const isSuperOverChase = isSecondInnings && Boolean(inn.is_super_over);

    // Super Over rule: team that batted second bats first in the Super Over
    const battingTeam = isSuperOverStart
      ? inn.batting_team
      : (isSecondInnings ? inn.bowling_team : inn.batting_team);
    const bowlingTeam = isSuperOverStart
      ? inn.bowling_team
      : (isSecondInnings ? inn.batting_team : inn.bowling_team);
    const batSquad = squadForTeam(battingTeam);
    const bowlSquad = squadForTeam(bowlingTeam);
    const nextSoNum = (state.match.innings.filter((x) => x.is_super_over).length / 2) + 1;
    const soLabel = nextSoNum === 1 ? "Super Over" : `Super Over ${nextSoNum}`;

    const title = isSuperOverStart
      ? `Start ${soLabel} — ${battingTeam}`
      : isSuperOverChase
      ? `Start Super Over Chase — ${battingTeam}`
      : isSecondInnings
      ? `Start 2nd Innings — ${battingTeam}`
      : `Set Opening Players — ${battingTeam}`;

    const banner = isSuperOverStart
      ? `<div class="info-note mb-2"><strong>${esc(soLabel)}: 1 over · 2 wickets max.</strong> ${esc(battingTeam)} (who batted second) bats first.</div>`
      : isSuperOverChase
      ? `<div class="info-note mb-2"><strong>Target: ${inn.runs + 1} runs</strong> in 1 over (2 wickets max)</div>`
      : isSecondInnings
      ? `<div class="info-note mb-2"><strong>Target: ${inn.runs + 1} runs</strong> in ${state.match.overs} overs</div>`
      : "";

    const submitLabel = isSuperOverStart
      ? `Start ${soLabel}`
      : isSuperOverChase
      ? "Start Super Over Chase"
      : isSecondInnings
      ? "Start 2nd Innings"
      : "Save Players & Start";

    const prefill = !isSecondInnings && !isSuperOverStart;

    const html = `
      ${banner}
      <form id="openers-form" class="form-grid" style="grid-template-columns:1fr;">
        <div class="field">
          <label for="op-s">Striker (${esc(battingTeam)})</label>
          ${renderComboInput("op-s", "Search or select striker", prefill && inn.striker ? inn.striker : "", true)}
        </div>
        <div class="field">
          <label for="op-ns">Non-Striker (${esc(battingTeam)})</label>
          ${renderComboInput("op-ns", "Search or select non-striker", prefill && inn.non_striker ? inn.non_striker : "", true)}
        </div>
        <div class="field">
          <label for="op-bw">Opening Bowler (${esc(bowlingTeam)})</label>
          ${renderComboInput("op-bw", "Search or select opening bowler", prefill && inn.current_bowler ? inn.current_bowler : "", true)}
        </div>
        <button type="submit" class="btn btn-primary btn-lg btn-block mt-1">${esc(submitLabel)}</button>
      </form>
    `;
    openModal(title, html, "", () => {
      const sEl = document.getElementById("op-s");
      const nsEl = document.getElementById("op-ns");
      const sCombo = attachPlayerCombo("op-s", () => batSquad, {
        excludeFn: () => (nsEl ? nsEl.value : ""),
        emptyText: `No players in ${battingTeam}'s Playing XI yet — type a name.`,
        onSelect: () => { if (nsCombo) nsCombo.refresh(); },
      });
      const nsCombo = attachPlayerCombo("op-ns", () => batSquad, {
        excludeFn: () => (sEl ? sEl.value : ""),
        emptyText: `No players in ${battingTeam}'s Playing XI yet — type a name.`,
        onSelect: () => { if (sCombo) sCombo.refresh(); },
      });
      attachPlayerCombo("op-bw", () => bowlSquad, {
        emptyText: `No players in ${bowlingTeam}'s Playing XI yet — type a name.`,
      });

      document.getElementById("openers-form").onsubmit = async (e) => {
        e.preventDefault();
        const striker = document.getElementById("op-s").value.trim();
        const non_striker = document.getElementById("op-ns").value.trim();
        const bowler = document.getElementById("op-bw").value.trim();
        if (striker && non_striker && striker.toLowerCase() === non_striker.toLowerCase()) {
          toast("Striker and non-striker must be different players.", "error");
          return;
        }
        const evType = isSuperOverStart
          ? "start_super_over"
          : (isSecondInnings ? "start_innings" : "update_openers");
        const res = await sendEvent(evType, {
          striker,
          non_striker,
          bowler,
        });
        if (res) closeModal();
      };
    });
  }

  function openBowlerModal() {
    const inn = activeInnings();
    const candidates = availableBowlers(inn);
    const html = `
      ${inn.needs_new_bowler ? `<div class="info-note mb-2">Over complete! Pick the next bowler${inn.last_bowler ? ` (cannot be ${esc(inn.last_bowler)})` : ""}.</div>` : ""}
      <form id="bowler-form">
        <div class="field">
          <label for="bw-name">Bowler Name (${esc(inn.bowling_team)})</label>
          <input id="bw-name" class="input" placeholder="Type or tap below" required autocomplete="off" />
          ${candidates.length ? `<div class="quick-chips">${candidates.map((n) => `<button type="button" class="chip" data-pick="${esc(n)}">${esc(n)}</button>`).join("")}</div>` : ""}
        </div>
        <button type="submit" class="btn btn-primary btn-lg btn-block mt-3">Confirm Bowler</button>
      </form>
    `;
    openModal("Select Bowler", html, "", () => {
      const inp = document.getElementById("bw-name");
      document.querySelectorAll("[data-pick]").forEach((ch) => {
        ch.onclick = () => { inp.value = ch.dataset.pick; };
      });
      document.getElementById("bowler-form").onsubmit = async (e) => {
        e.preventDefault();
        const res = await sendEvent("set_bowler", { bowler: inp.value.trim() });
        if (res) closeModal();
      };
    });
  }

  function openBatterModal(slot = "auto") {
    const inn = activeInnings();
    const candidates = availableBatters(inn);
    const html = `
      <form id="batter-form">
        <div class="field">
          <label for="bt-name">Incoming Batter (${esc(inn.batting_team)})</label>
          <input id="bt-name" class="input" placeholder="Type or tap below" required autocomplete="off" />
          ${candidates.length ? `<div class="quick-chips">${candidates.map((n) => `<button type="button" class="chip" data-pick="${esc(n)}">${esc(n)}</button>`).join("")}</div>` : ""}
        </div>
        <button type="submit" class="btn btn-primary btn-lg btn-block mt-3">Send Batter to Crease</button>
      </form>
    `;
    openModal("Select Incoming Batter", html, "", () => {
      const inp = document.getElementById("bt-name");
      document.querySelectorAll("[data-pick]").forEach((ch) => {
        ch.onclick = () => { inp.value = ch.dataset.pick; };
      });
      document.getElementById("batter-form").onsubmit = async (e) => {
        e.preventDefault();
        const res = await sendEvent("set_batter", { batter: inp.value.trim(), slot });
        if (res) closeModal();
      };
    });
  }

  function openExtraModal(extraType) {
    const names = {
      wide: "Wide (+1 extra)",
      no_ball: "No Ball (+1 extra & Free Hit)",
      bye: "Byes (legal ball)",
      leg_bye: "Leg Byes (legal ball)",
    };
    const isNb = extraType === "no_ball";
    const isWide = extraType === "wide";
    const html = `
      <form id="extra-form">
        <div class="field mb-2">
          <label>${isNb ? "Runs off the bat (in addition to +1 Nb)" : isWide ? "Additional runs run (in addition to +1 Wd)" : "Number of runs"}</label>
          <div class="quick-chips" id="ex-run-chips">
            ${(isNb || isWide ? [0, 1, 2, 3, 4, 6] : [1, 2, 3, 4]).map((r, i) => `
              <button type="button" class="btn ${i === 0 ? "btn-primary" : ""}" data-r="${r}" style="min-width:52px;">${r}</button>
            `).join("")}
          </div>
        </div>
        ${isNb ? `
          <div class="field mb-2">
            <label for="ex-byes">Extra Byes / Leg Byes (optional)</label>
            <input id="ex-byes" class="input" type="number" min="0" max="6" value="0" />
          </div>
        ` : ""}
        <button type="submit" class="btn btn-primary btn-lg btn-block mt-2">Record ${esc(names[extraType])}</button>
      </form>
    `;
    openModal(names[extraType], html, "", () => {
      let chosen = isNb || isWide ? 0 : 1;
      document.querySelectorAll("#ex-run-chips [data-r]").forEach((btn) => {
        btn.onclick = () => {
          chosen = Number(btn.dataset.r);
          document.querySelectorAll("#ex-run-chips [data-r]").forEach((b) => b.classList.toggle("btn-primary", b === btn));
        };
      });
      document.getElementById("extra-form").onsubmit = async (e) => {
        e.preventDefault();
        const payload = { extra_type: extraType, bat_runs: 0, extra_runs: 0 };
        if (isWide) payload.extra_runs = chosen;
        else if (isNb) {
          payload.bat_runs = chosen;
          payload.extra_runs = Number(document.getElementById("ex-byes").value || 0);
        } else {
          payload.extra_runs = chosen;
        }
        const res = await sendEvent("ball", payload);
        if (res) closeModal();
      };
    });
  }

  function openWicketModal() {
    const inn = activeInnings();
    const candidates = availableBatters(inn);
    const bowlSquad = squadForTeam(inn.bowling_team);
    const kinds = inn.free_hit
      ? [["run_out", "Run Out (Free Hit)"]]
      : [
          ["caught", "Caught"],
          ["bowled", "Bowled"],
          ["lbw", "LBW"],
          ["run_out", "Run Out"],
          ["stumped", "Stumped"],
          ["hit_wicket", "Hit Wicket"],
          ["retired_out", "Retired Out"],
        ];

    const html = `
      ${inn.free_hit ? `<div class="warn-note mb-2"><strong>Free Hit!</strong> Only a Run Out is allowed on this delivery.</div>` : ""}
      <form id="wicket-form" class="form-grid" style="grid-template-columns:1fr;gap:12px;">
        <div class="field">
          <label for="wk-kind">Dismissal Type</label>
          <select id="wk-kind" class="select">
            ${kinds.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label for="wk-out">Who is Out?</label>
          <select id="wk-out" class="select">
            <option value="${esc(inn.striker)}">${esc(inn.striker)} (Striker)</option>
            <option value="${esc(inn.non_striker)}">${esc(inn.non_striker)} (Non-Striker)</option>
          </select>
        </div>
        <div class="field" id="wk-fielder-wrap">
          <label for="wk-fielder">Fielder / Wicket-keeper (optional)</label>
          <input id="wk-fielder" class="input" list="dl-fielders" placeholder="e.g. Noah Reid" />
          <datalist id="dl-fielders">${bowlSquad.map((p) => `<option value="${esc(p)}">`).join("")}</datalist>
        </div>
        <div class="form-grid">
          <div class="field">
            <label for="wk-runs">Runs Completed</label>
            <input id="wk-runs" class="input" type="number" min="0" max="6" value="0" />
          </div>
          <div class="field">
            <label for="wk-extra">Delivery Type</label>
            <select id="wk-extra" class="select">
              <option value="">Legal ball</option>
              <option value="wide">Wide</option>
              <option value="no_ball">No Ball</option>
              <option value="bye">Bye</option>
              <option value="leg_bye">Leg Bye</option>
            </select>
          </div>
        </div>
        <label style="display:flex;align-items:center;gap:8px;font-size:0.86rem;cursor:pointer;">
          <input id="wk-crossed" type="checkbox" />
          <span>Batters crossed before wicket (swap strike)</span>
        </label>
        ${inn.wickets + 1 < inn.max_wickets ? `
          <div class="field">
            <label for="wk-next">Incoming Batter (optional — can pick after)</label>
            <input id="wk-next" class="input" placeholder="Enter next batter" autocomplete="off" />
            ${candidates.length ? `<div class="quick-chips">${candidates.slice(0, 6).map((n) => `<button type="button" class="chip" data-next="${esc(n)}">${esc(n)}</button>`).join("")}</div>` : ""}
          </div>
        ` : `<div class="info-note">This will be the final wicket (All Out).</div>`}
        <button type="submit" class="wicket-btn" style="margin:4px 0 0;">Record Wicket</button>
      </form>
    `;
    openModal("Record Wicket", html, "", () => {
      document.querySelectorAll("[data-next]").forEach((ch) => {
        ch.onclick = () => { document.getElementById("wk-next").value = ch.dataset.next; };
      });
      const kindSel = document.getElementById("wk-kind");
      const fielderWrap = document.getElementById("wk-fielder-wrap");
      const syncFielder = () => {
        const show = ["caught", "run_out", "stumped"].includes(kindSel.value);
        fielderWrap.style.display = show ? "flex" : "none";
      };
      kindSel.onchange = syncFielder;
      syncFielder();

      document.getElementById("wicket-form").onsubmit = async (e) => {
        e.preventDefault();
        const extraType = document.getElementById("wk-extra").value || null;
        const runs = Number(document.getElementById("wk-runs").value || 0);
        const payload = {
          is_wicket: true,
          wicket_kind: kindSel.value,
          out_batter: document.getElementById("wk-out").value,
          fielder: document.getElementById("wk-fielder").value.trim(),
          extra_type: extraType,
          bat_runs: extraType ? 0 : runs,
          extra_runs: extraType ? runs : 0,
          crossed: document.getElementById("wk-crossed").checked,
          next_batter: document.getElementById("wk-next") ? document.getElementById("wk-next").value.trim() : "",
        };
        const res = await sendEvent("ball", payload);
        if (res) closeModal();
      };
    });
  }

  function openMoreRunsModal() {
    const html = `
      <form id="more-runs-form" class="form-grid" style="grid-template-columns:1fr;gap:12px;">
        <div class="field">
          <label for="mr-val">Runs Scored</label>
          <div class="quick-chips mb-1" id="mr-run-chips">
            ${[5, 6, 7, 8].map((r, i) => `
              <button type="button" class="btn ${i === 0 ? "btn-primary" : ""}" data-mr="${r}" style="min-width:52px;">${r}</button>
            `).join("")}
          </div>
          <input id="mr-val" class="input" type="number" min="1" max="12" value="5" required />
        </div>
        <div class="field">
          <label for="mr-reason">Reason for 5+ Runs</label>
          <select id="mr-reason" class="select">
            <option value="Overthrow" data-type="bat">Overthrow (bat runs)</option>
            <option value="All-run" data-type="bat">All-run (ran between wickets)</option>
            <option value="Boundary + overthrow" data-type="bat">Boundary + overthrow (bat runs)</option>
            <option value="Penalty runs (helmet / equipment)" data-type="penalty">Penalty runs — hit helmet / equipment (extra)</option>
            <option value="Fielding infringement" data-type="penalty">Penalty runs — fielding infringement / unfair play (extra)</option>
            <option value="custom" data-type="bat">Other (enter custom reason)</option>
          </select>
          <span class="hint" id="mr-reason-hint">Credited to the striker and bowler on a legal ball.</span>
        </div>
        <div class="field" id="mr-custom-wrap" style="display:none;">
          <label for="mr-custom">Custom Reason</label>
          <input id="mr-custom" class="input" maxlength="60" placeholder="e.g. Ball stuck in fielder's gear, overthrow" />
        </div>
        <div class="field">
          <label for="mr-note">Additional Details (optional)</label>
          <input id="mr-note" class="input" maxlength="60" placeholder="e.g. 1 run + 4 overthrow to deep mid-wicket" />
        </div>
        <button type="submit" class="btn btn-primary btn-lg btn-block">Record Runs</button>
      </form>
    `;
    openModal("Custom Runs (5+)", html, "", () => {
      const valInp = document.getElementById("mr-val");
      const reasonSel = document.getElementById("mr-reason");
      const customWrap = document.getElementById("mr-custom-wrap");
      const customInp = document.getElementById("mr-custom");
      const noteInp = document.getElementById("mr-note");
      const hintEl = document.getElementById("mr-reason-hint");

      const syncChips = (v) => {
        document.querySelectorAll("#mr-run-chips [data-mr]").forEach((b) => {
          b.classList.toggle("btn-primary", Number(b.dataset.mr) === Number(v));
        });
      };

      document.querySelectorAll("#mr-run-chips [data-mr]").forEach((btn) => {
        btn.onclick = () => {
          valInp.value = btn.dataset.mr;
          syncChips(btn.dataset.mr);
        };
      });
      valInp.oninput = () => syncChips(valInp.value);

      const syncReason = () => {
        const opt = reasonSel.options[reasonSel.selectedIndex];
        const isCustom = reasonSel.value === "custom";
        const isPenalty = opt && opt.dataset.type === "penalty";
        customWrap.style.display = isCustom ? "flex" : "none";
        if (isCustom) customInp.focus();
        hintEl.textContent = isPenalty
          ? "Credited to Extras (Penalty), not to the batter or bowler. Does not consume a legal ball."
          : "Credited to the striker and bowler on a legal ball. Reason appears in commentary & ball history.";
      };
      reasonSel.onchange = syncReason;
      syncReason();

      document.getElementById("more-runs-form").onsubmit = async (e) => {
        e.preventDefault();
        const runs = Number(valInp.value || 0);
        const opt = reasonSel.options[reasonSel.selectedIndex];
        const isPenalty = opt && opt.dataset.type === "penalty";
        const baseReason = reasonSel.value === "custom" ? customInp.value.trim() : reasonSel.value;
        const details = noteInp.value.trim();
        const fullReason = [baseReason, details].filter(Boolean).join(" — ");
        if (reasonSel.value === "custom" && !baseReason) {
          toast("Please enter a custom reason.", "error");
          customInp.focus();
          return;
        }
        const payload = isPenalty
          ? { extra_type: "penalty", bat_runs: 0, extra_runs: runs, run_reason: fullReason }
          : { bat_runs: runs, run_reason: fullReason };
        const res = await sendEvent("ball", payload);
        if (res) closeModal();
      };
    });
  }

  function openAdjustOversModal() {
    const inn = activeInnings();
    const minOvers = Math.max(1, Math.ceil(inn.legal_balls / 6));
    const html = `
      <form id="overs-form">
        <div class="field mb-2">
          <label for="ov-val">Total Overs per Side (minimum ${minOvers})</label>
          <input id="ov-val" class="input" type="number" min="${minOvers}" max="100" value="${state.match.overs}" required />
        </div>
        <button type="submit" class="btn btn-primary btn-lg btn-block">Update Overs</button>
      </form>
    `;
    openModal("Adjust Match Overs", html, "", () => {
      document.getElementById("overs-form").onsubmit = async (e) => {
        e.preventDefault();
        const res = await sendEvent("update_overs", { overs: Number(document.getElementById("ov-val").value) });
        if (res) closeModal();
      };
    });
  }

  function openAddPlayerModal(defaultTeam = "A", defaultRole = "playing") {
    const m = state.match;
    const maxImpact = Math.max(0, 15 - (m.players_per_side || 11));
    const html = `
      <form id="add-player-form" class="form-grid" style="grid-template-columns:1fr;">
        <div class="field">
          <label for="ap-team">Team</label>
          <select id="ap-team" class="select">
            <option value="A" ${defaultTeam === "A" ? "selected" : ""}>${esc(m.team_a)}</option>
            <option value="B" ${defaultTeam === "B" ? "selected" : ""}>${esc(m.team_b)}</option>
          </select>
        </div>
        <div class="field">
          <label for="ap-role">Squad Role</label>
          <select id="ap-role" class="select">
            <option value="playing" ${defaultRole === "playing" ? "selected" : ""}>Playing XI (max ${m.players_per_side || 11})</option>
            <option value="impact_sub" ${defaultRole === "impact_sub" ? "selected" : ""} ${maxImpact === 0 ? "disabled" : ""}>Impact Sub / Bench (max ${maxImpact})</option>
          </select>
        </div>
        <div class="field">
          <label for="ap-name">Player Name</label>
          <input id="ap-name" class="input" placeholder="e.g. R. Sharma" required />
        </div>
        <button type="submit" class="btn btn-primary btn-lg btn-block">Add Player</button>
      </form>
    `;
    openModal("Add Player to Squad", html, "", () => {
      document.getElementById("add-player-form").onsubmit = async (e) => {
        e.preventDefault();
        const role = document.getElementById("ap-role").value;
        const res = await sendEvent("add_player", {
          team: document.getElementById("ap-team").value,
          name: document.getElementById("ap-name").value.trim(),
          role,
        });
        if (res) {
          toast(role === "impact_sub" ? "Impact Sub added to bench" : "Player added to Playing XI", "success");
          closeModal();
        }
      };
    });
  }

  function openImpactSubModal() {
    const m = state.match;
    const usedA = (m.impact_used && m.impact_used.A) || null;
    const usedB = (m.impact_used && m.impact_used.B) || null;
    const benchA = m.impact_subs_a || [];
    const benchB = m.impact_subs_b || [];
    const inn = activeInnings();

    const defaultTeam = !usedA && benchA.length ? "A" : (!usedB && benchB.length ? "B" : (!usedA ? "A" : "B"));

    const buildBody = (teamKey) => {
      const teamName = teamKey === "A" ? m.team_a : m.team_b;
      const used = teamKey === "A" ? usedA : usedB;
      const bench = teamKey === "A" ? benchA : benchB;
      const xi = teamKey === "A" ? (m.squad_a || []) : (m.squad_b || []);

      if (used) {
        return `
          <div class="info-note">
            <strong>${esc(teamName)} already used their Impact Sub:</strong><br/>
            <strong>${esc(used.player_in)}</strong> replaced <strong>${esc(used.player_out)}</strong> (Innings ${used.innings_number}, ${esc(used.over)} ov).
          </div>
        `;
      }
      if (!bench.length) {
        return `
          <div class="warn-note">
            <strong>No Impact Subs listed on ${esc(teamName)}'s bench.</strong>
            Add a substitute from the 15-member squad first.
          </div>
          <button type="button" class="btn btn-primary btn-block mt-2" id="imp-add-bench-btn">${icons.plus} Add Impact Sub to ${esc(teamName)}</button>
        `;
      }
      if (!xi.length) {
        return `<div class="warn-note">Add Playing XI players for ${esc(teamName)} before making an Impact Substitution.</div>`;
      }

      const outOptions = xi.map((p) => {
        const atCrease = inn.status === "in_progress" && inn.batting_team === teamName && (p === inn.striker || p === inn.non_striker);
        const midOver = inn.status === "in_progress" && inn.bowling_team === teamName && p === inn.current_bowler && inn.current_over_legal_balls > 0 && !inn.needs_new_bowler;
        const note = atCrease ? " (at crease)" : (midOver ? " (mid-over)" : "");
        return `<option value="${esc(p)}" ${atCrease || midOver ? "disabled" : ""}>${esc(p)}${note}</option>`;
      }).join("");

      return `
        <div class="field">
          <label for="imp-in">Incoming Impact Sub (from bench)</label>
          <select id="imp-in" class="select">
            ${bench.map((p) => `<option value="${esc(p)}">${esc(p)}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label for="imp-out">Outgoing Playing XI Player</label>
          <select id="imp-out" class="select">${outOptions}</select>
          <span class="hint">1 Impact Sub per team per match. Replaces the outgoing player without changing the wicket limit (${(m.players_per_side || 11) - 1} wkts).</span>
        </div>
        <button type="submit" class="btn btn-primary btn-lg btn-block">Confirm Impact Sub</button>
      `;
    };

    const html = `
      <div class="impact-status-grid">
        <div class="impact-status-box ${usedA ? "used" : ""}">
          <strong>${esc(m.team_a)}</strong>
          <div>${usedA ? `Used: ${esc(usedA.player_in)} for ${esc(usedA.player_out)}` : `Available · ${benchA.length} on bench`}</div>
        </div>
        <div class="impact-status-box ${usedB ? "used" : ""}">
          <strong>${esc(m.team_b)}</strong>
          <div>${usedB ? `Used: ${esc(usedB.player_in)} for ${esc(usedB.player_out)}` : `Available · ${benchB.length} on bench`}</div>
        </div>
      </div>
      <form id="impact-sub-form" class="form-grid" style="grid-template-columns:1fr;">
        <div class="field">
          <label for="imp-team">Team</label>
          <select id="imp-team" class="select">
            <option value="A" ${defaultTeam === "A" ? "selected" : ""}>${esc(m.team_a)}</option>
            <option value="B" ${defaultTeam === "B" ? "selected" : ""}>${esc(m.team_b)}</option>
          </select>
        </div>
        <div id="imp-dynamic" style="display:flex;flex-direction:column;gap:12px;">
          ${buildBody(defaultTeam)}
        </div>
      </form>
    `;

    openModal("Impact Sub (15-Member Squad)", html, "", () => {
      const teamSel = document.getElementById("imp-team");
      const dyn = document.getElementById("imp-dynamic");
      const wireAddBench = () => {
        const b = document.getElementById("imp-add-bench-btn");
        if (b) b.onclick = () => openAddPlayerModal(teamSel.value, "impact_sub");
      };
      wireAddBench();
      teamSel.onchange = () => {
        dyn.innerHTML = buildBody(teamSel.value);
        wireAddBench();
      };
      document.getElementById("impact-sub-form").onsubmit = async (e) => {
        e.preventDefault();
        const inEl = document.getElementById("imp-in");
        const outEl = document.getElementById("imp-out");
        if (!inEl || !outEl) return;
        const res = await sendEvent("impact_sub", {
          team: teamSel.value,
          player_in: inEl.value,
          player_out: outEl.value,
        });
        if (res) {
          toast(`Impact Sub complete: ${inEl.value} replaces ${outEl.value}`, "success");
          closeModal();
        }
      };
    });
  }

  // --- Views ---
  function renderTopbar() {
    const u = state.user;
    const initial = u ? (u.display_name || u.username || "?").trim().charAt(0).toUpperCase() : "";
    return `
      <header class="topbar">
        <div class="topbar-inner">
          <div class="topbar-row">
            <div class="brand" id="nav-home" role="button" tabindex="0">
              <div class="brand-mark"><img src="/static/logo.png" alt="Stryk!" class="brand-logo-img" /></div>
              <div>
                <span>Stryk!</span>
                <span class="brand-sub">Umpire-Only Cricket Scoring</span>
              </div>
            </div>
            <div class="topbar-auth">
              ${u
                ? `
                  <span class="user-chip" title="Signed in as @${esc(u.username)}">
                    <span class="user-avatar">${esc(initial)}</span>
                    <span class="user-name">${esc(u.display_name)}</span>
                  </span>
                  <button class="btn btn-sm btn-ghost" id="nav-signout">Sign Out</button>
                `
                : `<button class="btn btn-sm" id="nav-signin">Sign In</button>`}
              <button class="btn btn-icon btn-ghost" id="theme-toggle" title="Toggle theme" aria-label="Toggle theme">
                ${state.theme === "light" ? icons.moon : icons.sun}
              </button>
            </div>
          </div>
          <div class="topbar-primary">
            ${state.route !== "new" ? `<button class="btn btn-sm" id="nav-pin-unlock">${icons.lock} Resume with Code</button>` : ""}
            <button class="btn btn-sm btn-primary" id="nav-new">${icons.plus} New Match</button>
          </div>
        </div>
      </header>
    `;
  }

  function renderHome() {
    const cards = !state.user
      ? `
        <div class="card auth-gate-card">
          <div class="auth-gate-icon">${icons.lock}</div>
          <p style="font-size:1.08rem;font-weight:800;color:var(--text);margin:0;">Your match history is private to your account</p>
          <p class="small muted" style="max-width:460px;margin:0 0 8px;">
            Sign in or create a free account to see your own match history across devices and start new matches.
            Others using the same site link won't see your matches.
          </p>
          <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;">
            <button class="btn btn-primary" id="gate-signin">Sign In</button>
            <button class="btn" id="gate-signup">Create Account</button>
          </div>
          <span class="small muted mt-1">Have a live match link or Match Code? Open the link or tap <strong>Resume with Code</strong> above — no account needed.</span>
        </div>
      `
      : state.matches.length
      ? state.matches.map((m) => `
          <div class="card match-card" data-open-match="${esc(m.id)}">
            <div class="match-card-top">
              <span class="match-card-title">${esc(m.title)}</span>
              ${statusBadgeHtml(m.status)}
            </div>
            <div>
              ${m.innings.map((inn) => `
                <div class="match-team-row">
                  <span class="match-team-name">${esc(inn.batting_team)}</span>
                  <span class="tabular">
                    <span class="match-team-score">${inn.runs}/${inn.wickets}</span>
                    <span class="match-team-overs">(${esc(inn.overs)}/${inn.max_overs})</span>
                  </span>
                </div>
              `).join("")}
              ${m.innings.length === 1 ? `
                <div class="match-team-row muted">
                  <span class="match-team-name" style="font-weight:600;">${esc(m.innings[0].bowling_team)}</span>
                  <span class="small">Yet to bat</span>
                </div>
              ` : ""}
            </div>
            <div class="match-card-foot">
              <span class="mono" style="font-weight:700;">${esc(m.match_code)}</span>
              <span class="match-card-foot-actions">
                <span>${m.result ? esc(m.result.summary) : `Updated ${formatRelTime(m.updated_at)}`}</span>
                <button type="button" class="card-del-btn" data-delete-match="${esc(m.id)}" data-delete-title="${esc(m.title)}" title="Delete match">Delete</button>
              </span>
            </div>
          </div>
        `).join("")
      : `
        <div class="card empty-state" style="grid-column:1 / -1;">
          <p style="font-size:1.05rem;font-weight:700;color:var(--text);margin:0 0 6px;">No matches in your account yet</p>
          <p class="small" style="margin:0 0 16px;">Create your first match or load the live demo to test ball-by-ball scoring & device handoff.</p>
          <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;">
            <button class="btn btn-primary" id="empty-new">${icons.plus} Start New Match</button>
            <button class="btn" id="empty-demo">Try Live Demo Match</button>
          </div>
        </div>
      `;

    return `
      ${renderTopbar()}
      <main class="container">
        <section class="home-hero">
          <div>
            <span class="badge" style="background:rgba(255,255,255,0.16);color:#fff;">Built for real cricket grounds</span>
            <h1>Score live. Only umpires edit. Switch devices in seconds.</h1>
            <p>
              Keep your scoreboard publicly viewable for everyone while locking every run, extra, and wicket to authorized umpire devices. Phone battery dying? Share a one-time continuation link or QR code to resume the exact ball on another device.
            </p>
            <div class="hero-ctas">
              <button class="btn btn-hero btn-lg" id="hero-new">${icons.plus} Start New Match</button>
              <button class="btn btn-hero-outline btn-lg" id="hero-demo">Load Live Demo</button>
            </div>
          </div>
          <div class="hero-features">
            <div class="hero-feat">
              <div class="hero-feat-icon">${icons.shield}</div>
              <div><strong>Umpire-Only Edit Lock</strong><span>Public spectator links are strictly read-only on the server.</span></div>
            </div>
            <div class="hero-feat">
              <div class="hero-feat-icon">${icons.qr}</div>
              <div><strong>Battery-Safe Handoff Link & QR</strong><span>One-time takeover burns on claim & blocks old devices from double-scoring.</span></div>
            </div>
            <div class="hero-feat">
              <div class="hero-feat-icon">${icons.undo}</div>
              <div><strong>Real-Time Sync & Instant Undo</strong><span>Event-sourced cricket engine with live Server-Sent Events updates.</span></div>
            </div>
          </div>
        </section>

        <div class="section-head">
          <h2>${state.user ? "Your Matches" : "Matches"}</h2>
          ${state.user ? `<button class="btn btn-sm btn-ghost" id="refresh-matches">Refresh</button>` : ""}
        </div>
        <div class="match-grid">${cards}</div>
      </main>
    `;
  }

  function renderSquadChips(teamKey, players, isImpact = false) {
    if (!players.length) {
      return `<span class="squad-empty">${isImpact ? "No Impact Subs added (optional)." : "No players added yet (optional)."}</span>`;
    }
    return players
      .map(
        (name, idx) => `
          <span class="squad-chip ${isImpact ? "impact" : ""}">
            <span class="squad-chip-num tabular">${idx + 1}.</span>
            <span class="squad-chip-name" title="${esc(name)}">${esc(name)}</span>
            <button type="button" class="squad-chip-remove" data-remove-squad="${teamKey}" data-remove-role="${isImpact ? "impact" : "playing"}" data-remove-idx="${idx}" aria-label="Remove ${esc(name)}" title="Remove ${esc(name)}">&times;</button>
          </span>
        `
      )
      .join("");
  }

  function renderNewMatch() {
    const countA = state.newSquadA.length;
    const countB = state.newSquadB.length;
    const impCountA = state.newImpactA.length;
    const impCountB = state.newImpactB.length;
    return `
      ${renderTopbar()}
      <main class="container-narrow">
        <div class="section-head">
          <h2>Create New Match</h2>
          <button class="btn btn-sm" id="back-home">Back</button>
        </div>
        <form class="card card-pad" id="create-match-form">
          <div class="form-grid">
            <div class="field">
              <label for="m-teama">Team A</label>
              <input id="m-teama" class="input" placeholder="e.g. Royal Strikers" required />
            </div>
            <div class="field">
              <label for="m-teamb">Team B</label>
              <input id="m-teamb" class="input" placeholder="e.g. Coastal Kings" required />
            </div>
            <div class="field">
              <label for="m-overs">Overs per Side</label>
              <input id="m-overs" class="input" type="number" min="1" max="100" value="10" required />
            </div>
            <div class="field">
              <label for="m-players">Players per Side</label>
              <input id="m-players" class="input" type="number" min="2" max="15" value="11" required />
            </div>
            <div class="field">
              <label for="m-venue">Venue (optional)</label>
              <input id="m-venue" class="input" placeholder="e.g. Central Oval" />
            </div>
            <div class="field">
              <label for="m-pin">Umpire Recovery PIN (4–8 digits)</label>
              <input id="m-pin" class="input mono" type="password" inputmode="numeric" pattern="[0-9]{4,8}" placeholder="e.g. 2468" required />
              <span class="hint">Backup recovery if your phone dies before sharing a handoff link.</span>
            </div>
            <div class="field">
              <label for="m-toss-winner">Toss Winner</label>
              <select id="m-toss-winner" class="select">
                <option value="A">Team A</option>
                <option value="B">Team B</option>
              </select>
            </div>
            <div class="field">
              <label for="m-toss-dec">Toss Decision</label>
              <select id="m-toss-dec" class="select">
                <option value="bat">Bat first</option>
                <option value="bowl">Bowl first</option>
              </select>
            </div>
            <div class="field span-2">
              <label for="m-title">Match Title (optional)</label>
              <input id="m-title" class="input" placeholder="e.g. Sunday League Semi-Final" />
            </div>
            <div class="field">
              <div class="squad-label-row">
                <label for="m-squada-input">Team A Playing XI (optional)</label>
                <span class="squad-head-actions">
                  <button type="button" class="scan-chip-btn" data-scan-team="A" data-scan-role="playing" title="Scan player list with camera or image">${icons.camera} Scan</button>
                  <span class="squad-count tabular" id="m-squada-count">${countA} / 11</span>
                </span>
              </div>
              <div class="squad-input-row">
                <input id="m-squada-input" class="input" placeholder="Enter player name" autocomplete="off" />
                <button type="button" class="btn btn-primary squad-add-btn" id="m-squada-add" aria-label="Add player to Team A" title="Add player">${icons.plus}</button>
              </div>
              <div class="squad-chips" id="m-squada-list">${renderSquadChips("A", state.newSquadA)}</div>
              <div class="impact-section" id="m-impacta-section" ${state.newImpactEnabled ? "" : "hidden"}>
                <div class="squad-label-row">
                  <label for="m-impacta-input">Impact Subs (opt.)</label>
                  <span class="squad-head-actions">
                    <button type="button" class="scan-chip-btn" data-scan-team="A" data-scan-role="impact" title="Scan impact subs list">${icons.camera} Scan</button>
                    <span class="squad-count tabular" id="m-impacta-count">${impCountA} / 4</span>
                  </span>
                </div>
                <div class="squad-input-row">
                  <input id="m-impacta-input" class="input" placeholder="Enter impact sub name" autocomplete="off" />
                  <button type="button" class="btn squad-add-btn" id="m-impacta-add" aria-label="Add Impact Sub to Team A" title="Add Impact Sub">${icons.plus}</button>
                </div>
                <div class="squad-chips" id="m-impacta-list">${renderSquadChips("A", state.newImpactA, true)}</div>
              </div>
            </div>
            <div class="field">
              <div class="squad-label-row">
                <label for="m-squadb-input">Team B Playing XI (optional)</label>
                <span class="squad-head-actions">
                  <button type="button" class="scan-chip-btn" data-scan-team="B" data-scan-role="playing" title="Scan player list with camera or image">${icons.camera} Scan</button>
                  <span class="squad-count tabular" id="m-squadb-count">${countB} / 11</span>
                </span>
              </div>
              <div class="squad-input-row">
                <input id="m-squadb-input" class="input" placeholder="Enter player name" autocomplete="off" />
                <button type="button" class="btn btn-primary squad-add-btn" id="m-squadb-add" aria-label="Add player to Team B" title="Add player">${icons.plus}</button>
              </div>
              <div class="squad-chips" id="m-squadb-list">${renderSquadChips("B", state.newSquadB)}</div>
              <div class="impact-section" id="m-impactb-section" ${state.newImpactEnabled ? "" : "hidden"}>
                <div class="squad-label-row">
                  <label for="m-impactb-input">Impact Subs (opt.)</label>
                  <span class="squad-head-actions">
                    <button type="button" class="scan-chip-btn" data-scan-team="B" data-scan-role="impact" title="Scan impact subs list">${icons.camera} Scan</button>
                    <span class="squad-count tabular" id="m-impactb-count">${impCountB} / 4</span>
                  </span>
                </div>
                <div class="squad-input-row">
                  <input id="m-impactb-input" class="input" placeholder="Enter impact sub name" autocomplete="off" />
                  <button type="button" class="btn squad-add-btn" id="m-impactb-add" aria-label="Add Impact Sub to Team B" title="Add Impact Sub">${icons.plus}</button>
                </div>
                <div class="squad-chips" id="m-impactb-list">${renderSquadChips("B", state.newImpactB, true)}</div>
              </div>
            </div>
            <div class="field span-2" style="margin-top:-2px;gap:6px;">
              <label class="impact-toggle-row ${state.newImpactEnabled ? "active" : ""}" id="m-impact-toggle-label">
                <input type="checkbox" class="toggle-native" id="m-enable-impact" ${state.newImpactEnabled ? "checked" : ""} />
                <span class="impact-toggle-info">
                  <span class="impact-toggle-icon">${icons.zap}</span>
                  <span class="impact-toggle-text">
                    <strong>Impact Subs</strong>
                    <span class="muted" id="m-impact-toggle-meta">(up to 4 per team)</span>
                  </span>
                </span>
                <span class="toggle-switch" aria-hidden="true">
                  <span class="toggle-thumb"></span>
                </span>
              </label>
              <span class="hint" id="m-squad-hint" ${state.newImpactEnabled ? "" : "hidden"}>Each team can register up to a 15-member squad: Playing XI (on field) + optional Impact Subs (bench). Each team may use 1 Impact Sub during the match.</span>
            </div>
          </div>

          <div class="divider"></div>
          <div class="small" style="font-weight:750;margin-bottom:10px;">Opening Players (optional — type to filter from Playing XI)</div>
          <div class="openers-grid">
            <div class="field">
              <label for="m-striker" id="m-striker-label">Striker (Team A)</label>
              ${renderComboInput("m-striker", "Select or filter batter")}
            </div>
            <div class="field">
              <label for="m-nonstriker" id="m-nonstriker-label">Non-Striker (Team A)</label>
              ${renderComboInput("m-nonstriker", "Select or filter batter")}
            </div>
            <div class="field">
              <label for="m-bowler" id="m-bowler-label">Opening Bowler (Team B)</label>
              ${renderComboInput("m-bowler", "Select or filter bowler")}
            </div>
          </div>

          <button type="submit" class="btn btn-primary btn-lg btn-block mt-3">Create Match & Open Umpire Console</button>
        </form>
      </main>
    `;
  }

  function renderHandoffClaim() {
    if (!state.handoffPreview) {
      return `${renderTopbar()}<main class="container-narrow"><div class="card handoff-card"><div class="empty-state">Checking handoff link…</div></div></main>`;
    }

    const p = state.handoffPreview;
    if (!p.valid) {
      return `
        ${renderTopbar()}
        <main class="container-narrow">
          <div class="card handoff-card">
            <div class="handoff-icon" style="background:var(--red-soft);color:var(--red-text);">${icons.lock}</div>
            <h2 style="margin:0 0 8px;">Handoff Link Unavailable</h2>
            <p class="muted" style="margin:0 0 20px;">${esc(p.reason || "This link cannot be used.")}</p>
            <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;">
              <button class="btn btn-primary" id="ho-open-pin">${icons.lock} Recover with Match Code & PIN</button>
              <button class="btn" id="ho-go-home">Go Home</button>
            </div>
          </div>
        </main>
      `;
    }

    const m = p.match;
    const isTakeover = p.mode === "takeover";
    return `
      ${renderTopbar()}
      <main class="container-narrow">
        <div class="card handoff-card">
          <div class="handoff-icon">${icons.qr}</div>
          <span class="badge ${isTakeover ? "badge-break" : "badge-umpire"}">${isTakeover ? "One-Time Takeover" : "Co-Umpire Shared Access"}</span>
          <h2 style="margin:12px 0 6px;">Continue Scoring This Match</h2>
          <p class="small muted" style="margin:0;">
            ${isTakeover
              ? "Tapping below transfers full umpire scoring control to this device and locks out the previous device."
              : "Tapping below grants co-umpire scoring access on this device while keeping existing devices active."}
          </p>

          <div class="handoff-summary">
            <div class="small muted" style="font-weight:700;margin-bottom:6px;">${esc(m.title)} · <span class="mono">${esc(m.match_code)}</span></div>
            ${m.innings.map((inn) => `
              <div class="match-team-row">
                <span class="match-team-name">${esc(inn.batting_team)}</span>
                <span class="tabular"><strong>${inn.runs}/${inn.wickets}</strong> <span class="muted small">(${esc(inn.overs)}/${inn.max_overs} ov)</span></span>
              </div>
            `).join("")}
            <div class="small muted mt-1">${formatExpiry(p.expires_at)}</div>
          </div>

          <div class="field" style="text-align:left;margin-bottom:14px;">
            <label for="claim-device-label">Label this device (optional)</label>
            <input id="claim-device-label" class="input" placeholder="e.g. Umpire Phone #2" />
          </div>

          <button class="btn btn-primary btn-lg btn-block" id="claim-handoff-btn">
            ${icons.shield} ${isTakeover ? "Take Over Scoring Now" : "Join as Co-Umpire"}
          </button>
          <button class="btn btn-ghost btn-sm mt-2" id="claim-watch-only">Watch read-only instead</button>
        </div>
      </main>
    `;
  }

  function renderMatchPage() {
    if (!state.match) {
      return `${renderTopbar()}<main class="container"><div class="card empty-state">Loading match…</div></main>`;
    }

    const m = state.match;
    const inn = activeInnings();
    const firstInn = m.innings[0];
    const showLowBattery = state.isUmpire && state.battery && !state.battery.charging && state.battery.level <= 25;

    const statusStrip = state.isUmpire
      ? `
        <div class="status-strip status-strip-umpire">
          <div class="status-left">
            <span class="badge badge-umpire">${icons.shield} Umpire Active</span>
            <span class="small" style="color:var(--emerald-text);">${state.activeDeviceCount} device${state.activeDeviceCount === 1 ? "" : "s"} authorized</span>
            <span class="small" id="sse-chip" style="display:inline-flex;align-items:center;gap:5px;">
              ${state.sseStatus === "live" ? `<span class="pulse-dot"></span>Synced` : "Connecting…"}
            </span>
            ${showLowBattery ? `
              <button class="badge badge-warn" style="border:none;cursor:pointer;" id="low-bat-handoff">
                ${icons.battery} Battery ${state.battery.level}% — Hand Off Now
              </button>
            ` : ""}
          </div>
          <div class="status-right">
            <button class="btn btn-primary btn-sm" id="open-handoff-btn">${icons.share} Hand Off / Share Link</button>
          </div>
        </div>
      `
      : state.revokedReason === "transferred"
      ? `
        <div class="status-strip status-strip-transferred">
          <div class="status-left">
            <span class="badge badge-live">${icons.lock} Control Transferred</span>
            <span class="small">Scoring was handed off to another device. This screen is now read-only.</span>
          </div>
          <div class="status-right">
            <button class="btn btn-sm" id="unlock-umpire-btn">${icons.lock} Re-claim with PIN</button>
          </div>
        </div>
      `
      : `
        <div class="status-strip">
          <div class="status-left">
            <span class="badge badge-spectator">${icons.eye} Read-Only Spectator View</span>
            <span class="small muted">Live scores update automatically — only umpires can edit.</span>
            <span class="small" id="sse-chip" style="display:inline-flex;align-items:center;gap:5px;">
              ${state.sseStatus === "live" ? `<span class="pulse-dot"></span>Synced` : "Connecting…"}
            </span>
          </div>
          <div class="status-right">
            <button class="btn btn-sm" id="copy-spec-btn">${icons.copy} Share Scoreboard</button>
            <button class="btn btn-sm btn-primary" id="unlock-umpire-btn">${icons.lock} Umpire Login</button>
          </div>
        </div>
      `;

    const sbFooterLeft = m.result
      ? `<span class="sb-banner sb-banner-result">${esc(m.result.summary)}</span>`
      : inn.free_hit
      ? `<span class="sb-banner sb-banner-freehit">FREE HIT</span>`
      : inn.target !== null
      ? `<span>Need <strong>${inn.runs_needed}</strong> run${inn.runs_needed === 1 ? "" : "s"} off <strong>${inn.balls_remaining}</strong> ball${inn.balls_remaining === 1 ? "" : "s"} (Target ${inn.target})</span>`
      : m.status === "innings_break"
      ? `<span>Innings break — ${esc(inn.bowling_team)} need <strong>${inn.runs + 1}</strong> to win</span>`
      : `<span>${esc(m.toss_winner)} won toss & chose to ${esc(m.toss_decision)}</span>`;

    const prevSummary = m.innings.length >= 2
      ? `<div class="small" style="color:var(--hero-muted);">${esc(m.innings[m.innings.length - 2].batting_team)}: <strong style="color:#fff;">${m.innings[m.innings.length - 2].runs}/${m.innings[m.innings.length - 2].wickets}</strong> (${esc(m.innings[m.innings.length - 2].overs_display)} ov)</div>`
      : "";

    const scoreboard = `
      <section class="scoreboard-hero">
        <div class="sb-top">
          <div class="sb-meta">
            ${statusBadgeHtml(m.status)}
            <span class="code-chip">${esc(m.match_code)}</span>
            <span>${esc(m.title)}${m.venue ? ` · ${esc(m.venue)}` : ""}</span>
          </div>
          ${prevSummary}
        </div>
        <div class="sb-main">
          <div>
            <div class="sb-batting-label">${esc(inn.batting_team)} · ${esc(inn.label || `Innings ${inn.number}`)}</div>
            <div class="sb-score-line tabular">
              <span class="sb-score">${inn.runs}/${inn.wickets}</span>
              <span class="sb-overs">(${esc(inn.overs_display)} / ${inn.max_overs} ov)</span>
            </div>
          </div>
          <div class="sb-stats tabular">
            <div class="sb-stat">
              <span class="sb-stat-label">CRR</span>
              <span class="sb-stat-val">${inn.run_rate.toFixed(2)}</span>
            </div>
            ${inn.target !== null && inn.runs_needed > 0 ? `
              <div class="sb-stat">
                <span class="sb-stat-label">RRR</span>
                <span class="sb-stat-val">${inn.required_run_rate.toFixed(2)}</span>
              </div>
            ` : ""}
            ${inn.target === null && inn.projected_score !== null ? `
              <div class="sb-stat">
                <span class="sb-stat-label">Proj.</span>
                <span class="sb-stat-val">${inn.projected_score}</span>
              </div>
            ` : ""}
            <div class="sb-stat">
              <span class="sb-stat-label">Extras</span>
              <span class="sb-stat-val">${inn.extras.total}</span>
            </div>
          </div>
        </div>
        <div class="sb-footer">
          <div>${sbFooterLeft}</div>
          <div class="small" style="color:var(--hero-muted);">P'ship: <strong style="color:#fff;">${inn.partnership.runs} (${inn.partnership.balls})</strong></div>
        </div>
      </section>
    `;

    const striker = inn.batters_list.find((b) => b.name === inn.striker);
    const nonStriker = inn.batters_list.find((b) => b.name === inn.non_striker);
    const bowler = inn.bowlers_list.find((bw) => bw.name === inn.current_bowler);

    const activePlayersHtml = `
      <div class="players-grid">
        <div class="player-tile ${striker ? "striker" : ""}">
          <div class="player-tile-top">
            <span class="player-name">${striker ? `<span class="strike-dot"></span>${esc(striker.name)}*` : "No striker"}</span>
            ${state.isUmpire && striker && inn.status === "in_progress" ? `<button class="btn btn-ghost btn-sm" style="padding:2px 6px;font-size:0.72rem;" data-retire="${esc(striker.name)}">Retire</button>` : ""}
          </div>
          <div class="player-score tabular">${striker ? `${striker.runs} <span class="small muted">(${striker.balls})</span>` : "—"}</div>
          <div class="player-sub tabular">${striker ? `${striker.fours}×4 · ${striker.sixes}×6 · SR ${striker.strike_rate.toFixed(1)}` : "Set batter to start"}</div>
        </div>
        <div class="player-tile">
          <div class="player-tile-top">
            <span class="player-name">${nonStriker ? esc(nonStriker.name) : "No non-striker"}</span>
            ${state.isUmpire && nonStriker && inn.status === "in_progress" ? `<button class="btn btn-ghost btn-sm" style="padding:2px 6px;font-size:0.72rem;" data-retire="${esc(nonStriker.name)}">Retire</button>` : ""}
          </div>
          <div class="player-score tabular">${nonStriker ? `${nonStriker.runs} <span class="small muted">(${nonStriker.balls})</span>` : "—"}</div>
          <div class="player-sub tabular">${nonStriker ? `${nonStriker.fours}×4 · ${nonStriker.sixes}×6 · SR ${nonStriker.strike_rate.toFixed(1)}` : "Set batter to start"}</div>
        </div>
      </div>

      <div class="over-strip">
        <div>
          <div class="small muted" style="font-weight:700;">BOWLING · ${esc(inn.bowling_team)}</div>
          <div style="font-weight:800;font-size:0.98rem;">
            ${bowler ? `${esc(bowler.name)} <span class="tabular muted small" style="font-weight:600;">${bowler.overs_display}-${bowler.maidens}-${bowler.runs}-${bowler.wickets} · Econ ${bowler.economy.toFixed(2)}</span>` : "No bowler selected"}
          </div>
        </div>
        <div class="over-pills">
          <span class="small muted" style="font-weight:700;margin-right:2px;">This over:</span>
          ${inn.current_over_balls.length
            ? inn.current_over_balls.map((b) => `<span class="ball-pill ${ballPillClass(b)}" title="${esc(b.over + (b.run_reason ? " · " + b.run_reason : ""))}">${esc(b.label)}</span>`).join("")
            : `<span class="small muted">—</span>`}
        </div>
      </div>
    `;

    const tabContent = state.activeTab === "live"
      ? `
        ${activePlayersHtml}
        <div class="card card-pad">
          <div class="section-head" style="margin-bottom:6px;">
            <h2 style="font-size:0.94rem;">Recent Balls</h2>
            <span class="small muted">Live feed</span>
          </div>
          ${inn.commentary.length
            ? inn.commentary.slice(0, 12).map((c) => `
                <div class="comm-item">
                  <span class="comm-over tabular">${esc(c.over)}</span>
                  <span class="ball-pill sm ${c.kind === "wicket" ? "wicket" : c.kind === "six" ? "six" : c.kind === "four" ? "four" : c.kind === "extra" ? "extra" : "dot"}">${esc(c.label)}</span>
                  <div>${esc(c.text)}</div>
                </div>
              `).join("")
            : `<div class="empty-state small">No balls bowled yet.</div>`}
        </div>
      `
      : state.activeTab === "scorecard"
      ? renderScorecard(m)
      : state.activeTab === "overs"
      ? renderOversTab(m)
      : renderCommentaryTab(m);

    const isTie = m.status === "completed" && m.result && m.result.type === "tie";
    const nextSoNum = (m.innings.filter((x) => x.is_super_over).length / 2) + 1;
    const nextSoLabel = nextSoNum === 1 ? "Super Over" : `Super Over ${nextSoNum}`;
    const pdfUrl = `/api/matches/${encodeURIComponent(m.id)}/scorecard.pdf`;
    const matchCompleteCard = m.status === "completed"
      ? `
        <section class="summary-card" aria-label="Match Summary">
          <div class="summary-card-main">
            <div class="summary-card-title">${icons.shield} Match Summary — ${esc(m.result ? m.result.summary : "Match Completed")}</div>
            <div class="summary-card-scores tabular">
              ${m.innings.map((i) => `<span><strong>${esc(i.batting_team)}${i.is_super_over ? " (SO)" : ""}:</strong> ${i.runs}/${i.wickets} <span class="muted">(${esc(i.overs_display)}/${i.max_overs} ov)</span></span>`).join("")}
            </div>
          </div>
          <div class="summary-card-actions">
            ${isTie && state.isUmpire ? `<button class="btn btn-amber btn-sm" id="start-super-over-btn">${icons.zap} Start ${esc(nextSoLabel)}</button>` : ""}
            <button class="btn btn-sm" id="view-full-scorecard-btn">View Full Scorecard</button>
            <a class="btn btn-primary btn-sm" href="${pdfUrl}" download data-pdf-download>${icons.download} Download Summary PDF</a>
          </div>
        </section>
        ${renderAwardsSection(m)}
      `
      : "";

    const scoringPad = state.isUmpire ? renderScoringPad(m, inn) : "";

    return `
      ${renderTopbar()}
      <main class="container">
        ${statusStrip}
        ${scoreboard}
        ${matchCompleteCard}
        <div class="${state.isUmpire ? "match-layout" : ""}">
          <div>
            <div class="tabs">
              <button class="tab-btn ${state.activeTab === "live" ? "active" : ""}" data-tab="live">Live</button>
              <button class="tab-btn ${state.activeTab === "scorecard" ? "active" : ""}" data-tab="scorecard">Scorecard</button>
              <button class="tab-btn ${state.activeTab === "overs" ? "active" : ""}" data-tab="overs">Overs</button>
              <button class="tab-btn ${state.activeTab === "commentary" ? "active" : ""}" data-tab="commentary">Commentary</button>
            </div>
            ${tabContent}
          </div>
          ${scoringPad}
        </div>
      </main>
    `;
  }

  function renderScoringPad(m, inn) {
    const needsSetup = inn.status === "in_progress" && (!inn.striker || !inn.non_striker || (!inn.current_bowler && !inn.needs_new_bowler));
    const canScore = inn.status === "in_progress" && !needsSetup && !inn.needs_new_batter && !inn.needs_new_bowler;

    let promptBanner = "";
    if (m.status === "innings_break") {
      const chaseLabel = inn.is_super_over ? "Start Super Over Chase" : "Start 2nd Innings";
      const doneLabel = inn.is_super_over ? `${inn.label || "Super Over"} Complete` : "1st Innings Complete";
      promptBanner = `
        <div class="alert-prompt">
          <strong>${esc(doneLabel)} (${inn.runs}/${inn.wickets} in ${inn.overs_display} ov)</strong>
          <button class="btn btn-primary btn-block" id="start-2nd-btn">${esc(chaseLabel)} (${esc(inn.bowling_team)} chase ${inn.runs + 1})</button>
        </div>
      `;
    } else if (m.status === "completed") {
      const pdfUrl = `/api/matches/${encodeURIComponent(m.id)}/scorecard.pdf`;
      const isTie = m.result && m.result.type === "tie";
      const nextSoNum = (m.innings.filter((x) => x.is_super_over).length / 2) + 1;
      const nextSoLabel = nextSoNum === 1 ? "Super Over" : `Super Over ${nextSoNum}`;
      promptBanner = `
        <div class="alert-prompt" style="background:var(--brand-soft);border-color:var(--brand);">
          <strong>${isTie ? "Match Tied!" : "Match Completed!"} ${esc(m.result ? m.result.summary : "")}</strong>
          ${isTie ? `<button class="btn btn-amber btn-block" id="pad-super-over-btn">${icons.zap} Start ${esc(nextSoLabel)} (1 over · 2 wkts)</button>` : ""}
          <a class="btn btn-primary btn-block" href="${pdfUrl}" download data-pdf-download>${icons.download} Download Summary PDF</a>
        </div>
      `;
    } else if (needsSetup) {
      promptBanner = `
        <div class="alert-prompt">
          <strong>Set opening batters & bowler to start scoring</strong>
          <button class="btn btn-primary btn-block" id="set-openers-btn">Set Players</button>
        </div>
      `;
    } else if (inn.needs_new_batter) {
      promptBanner = `
        <div class="alert-prompt">
          <strong>Wicket! Select the incoming batter</strong>
          <button class="btn btn-primary btn-block" id="pick-batter-btn">Select Incoming Batter</button>
        </div>
      `;
    } else if (inn.needs_new_bowler) {
      promptBanner = `
        <div class="alert-prompt">
          <strong>End of Over ${inn.legal_balls / 6} — Choose next bowler</strong>
          <button class="btn btn-primary btn-block" id="pick-bowler-btn">Select Next Bowler</button>
        </div>
      `;
    }

    return `
      <aside class="card card-pad pad-card">
        <div class="pad-head">
          <h3>Umpire Scoring Pad</h3>
          <span class="small muted mono">v${m.version}</span>
        </div>
        ${promptBanner}
        <div class="runs-grid">
          <button class="score-btn" data-run="0" ${canScore ? "" : "disabled"}>0<span class="sub">Dot</span></button>
          <button class="score-btn" data-run="1" ${canScore ? "" : "disabled"}>1<span class="sub">Single</span></button>
          <button class="score-btn" data-run="2" ${canScore ? "" : "disabled"}>2<span class="sub">Two</span></button>
          <button class="score-btn" data-run="3" ${canScore ? "" : "disabled"}>3<span class="sub">Three</span></button>
          <button class="score-btn four" data-run="4" ${canScore ? "" : "disabled"}>4<span class="sub">Four</span></button>
          <button class="score-btn six" data-run="6" ${canScore ? "" : "disabled"}>6<span class="sub">Six</span></button>
        </div>
        <div class="extras-grid">
          <button class="extra-btn" data-extra="wide" ${canScore ? "" : "disabled"}>WD</button>
          <button class="extra-btn" data-extra="no_ball" ${canScore ? "" : "disabled"}>NB</button>
          <button class="extra-btn" data-extra="bye" ${canScore ? "" : "disabled"}>B</button>
          <button class="extra-btn" data-extra="leg_bye" ${canScore ? "" : "disabled"}>LB</button>
          <button class="extra-btn more" id="more-runs-btn" ${canScore ? "" : "disabled"}>5+</button>
        </div>
        <button class="wicket-btn" id="wicket-btn" ${canScore ? "" : "disabled"}>Wicket</button>

        <div class="pad-actions">
          <button class="btn btn-sm" id="undo-btn" ${m.event_count > 0 ? "" : "disabled"}>${icons.undo} Undo Last</button>
          <button class="btn btn-sm" id="swap-btn" ${inn.status === "in_progress" && inn.striker && inn.non_striker ? "" : "disabled"}>${icons.swap} Swap Strike</button>
          <button class="btn btn-sm" id="chg-bowler-btn" ${inn.status === "in_progress" ? "" : "disabled"}>Change Bowler</button>
          <button class="btn btn-sm" id="adj-overs-btn" ${inn.status === "in_progress" ? "" : "disabled"}>Adjust Overs</button>
          <button class="btn btn-sm" id="add-player-btn" ${m.status !== "completed" ? "" : "disabled"}>Add Player</button>
          <button class="btn btn-sm" id="impact-sub-btn" ${m.status !== "completed" ? "" : "disabled"}>Impact Sub</button>
          <button class="btn btn-sm btn-danger" id="end-inn-btn" ${inn.status === "in_progress" ? "" : "disabled"}>End Innings</button>
        </div>
      </aside>
    `;
  }

  function renderAwardsSection(m) {
    const awardsList = (m.awards && Array.isArray(m.awards.list)) ? m.awards.list : [];
    if (!awardsList.length) return "";
    const byKey = {};
    awardsList.forEach((a) => { byKey[a.key] = a; });
    const featured = ["motm", "game_changer"].map((k) => byKey[k]).filter(Boolean);
    const categories = ["best_batter", "best_bowler", "most_dots", "most_sixes", "most_fours"].map((k) => byKey[k]).filter(Boolean);

    const cardHtml = (a, cls = "", iconHtml = "") => `
      <div class="award-card ${cls}">
        <span class="award-label">${iconHtml}${esc(a.title)}</span>
        <span class="award-winner" title="${esc(a.has_winner ? a.name : "")}">${a.has_winner ? esc(a.name) : "—"}</span>
        ${a.has_winner && a.team ? `<span class="award-team">${esc(a.team)}</span>` : ""}
        <span class="award-stat tabular">${esc(a.stat)}</span>
      </div>
    `;

    return `
      <section class="awards-panel" aria-label="Match Awards">
        <div class="awards-head">
          <h3>${icons.trophy} ${m.status === "completed" ? "Match Awards" : "Current Award Leaders"}</h3>
          <span class="small muted">${m.status === "completed" ? "Final honours" : "Live based on score"}</span>
        </div>
        <div class="awards-featured">
          ${featured.map((a) => cardHtml(a, a.key === "motm" ? "motm" : "game-changer", a.key === "motm" ? icons.trophy : icons.zap)).join("")}
        </div>
        <div class="awards-grid">
          ${categories.map((a) => cardHtml(a)).join("")}
        </div>
      </section>
    `;
  }

  function renderScorecard(m) {
    const pdfUrl = `/api/matches/${encodeURIComponent(m.id)}/scorecard.pdf`;
    const toolbar = `
      <div class="scorecard-toolbar">
        <span class="small muted">${m.status === "completed" ? "Final match scorecard ready to export." : "Export current scorecard snapshot as PDF."}</span>
        <a class="btn btn-sm ${m.status === "completed" ? "btn-primary" : ""}" href="${pdfUrl}" download data-pdf-download>${icons.download} Download PDF</a>
      </div>
    `;
    const awardsBlock = m.status !== "completed" ? renderAwardsSection(m) : "";
    return toolbar + awardsBlock + m.innings.map((inn) => `
      <div class="card mb-2" style="overflow:hidden;">
        <div style="padding:13px 16px;background:var(--surface-2);border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <strong>${esc(inn.batting_team)} — ${esc(inn.label || `Innings ${inn.number}`)}${inn.is_super_over ? ` <span class="badge badge-warn" style="margin-left:4px;font-size:0.62rem;">Super Over</span>` : ""}</strong>
          <strong class="tabular">${inn.runs}/${inn.wickets} <span class="small muted">(${esc(inn.overs_display)}/${inn.max_overs} ov)</span></strong>
        </div>
        <div class="table-wrap">
          <table class="score-table">
            <thead>
              <tr><th>Batter</th><th class="num">R</th><th class="num">B</th><th class="num">4s</th><th class="num">6s</th><th class="num">SR</th></tr>
            </thead>
            <tbody>
              ${inn.batters_list.length
                ? inn.batters_list.map((b) => `
                    <tr>
                      <td>
                        <strong>${esc(b.name)}${b.is_striker ? "*" : ""}</strong>${b.is_impact_in ? `<span class="imp-tag in">IMP IN</span>` : ""}${b.is_impact_out ? `<span class="imp-tag out">IMP OUT</span>` : ""}
                        <span class="dismissal-sub">${esc(b.dismissal)}</span>
                      </td>
                      <td class="num"><strong>${b.runs}</strong></td>
                      <td class="num">${b.balls}</td>
                      <td class="num">${b.fours}</td>
                      <td class="num">${b.sixes}</td>
                      <td class="num">${b.strike_rate.toFixed(1)}</td>
                    </tr>
                  `).join("")
                : `<tr><td colspan="6" class="muted">No batting records yet.</td></tr>`}
              <tr>
                <td><strong>Extras</strong> <span class="small muted">(Wd ${inn.extras.wides}, Nb ${inn.extras.no_balls}, B ${inn.extras.byes}, Lb ${inn.extras.leg_byes}${inn.extras.penalty ? `, P ${inn.extras.penalty}` : ""})</span></td>
                <td class="num" colspan="5"><strong>${inn.extras.total}</strong></td>
              </tr>
            </tbody>
          </table>
        </div>
        ${inn.fall_of_wickets.length ? `
          <div style="padding:10px 16px;border-top:1px solid var(--border);font-size:0.8rem;">
            <strong>Fall of Wickets:</strong>
            <span class="muted">${inn.fall_of_wickets.map((f) => `${f.runs}-${f.wicket} (${esc(f.batter)}, ${f.over})`).join(" · ")}</span>
          </div>
        ` : ""}
        <div style="padding:10px 16px 6px;border-top:1px solid var(--border);font-size:0.78rem;font-weight:750;text-transform:uppercase;color:var(--text-muted);">Bowling — ${esc(inn.bowling_team)}</div>
        <div class="table-wrap">
          <table class="score-table">
            <thead>
              <tr><th>Bowler</th><th class="num">O</th><th class="num">M</th><th class="num">R</th><th class="num">W</th><th class="num">Econ</th></tr>
            </thead>
            <tbody>
              ${inn.bowlers_list.length
                ? inn.bowlers_list.map((bw) => `
                    <tr>
                      <td><strong>${esc(bw.name)}${bw.is_current ? "*" : ""}</strong>${bw.is_impact_in ? `<span class="imp-tag in">IMP IN</span>` : ""}${bw.is_impact_out ? `<span class="imp-tag out">IMP OUT</span>` : ""}</td>
                      <td class="num">${esc(bw.overs_display)}</td>
                      <td class="num">${bw.maidens}</td>
                      <td class="num">${bw.runs}</td>
                      <td class="num"><strong>${bw.wickets}</strong></td>
                      <td class="num">${bw.economy.toFixed(2)}</td>
                    </tr>
                  `).join("")
                : `<tr><td colspan="6" class="muted">No bowling records yet.</td></tr>`}
            </tbody>
          </table>
        </div>
      </div>
    `).join("") + renderImpactSummaryCard(m);
  }

  function renderImpactSummaryCard(m) {
    const usedA = (m.impact_used && m.impact_used.A) || null;
    const usedB = (m.impact_used && m.impact_used.B) || null;
    const benchA = m.impact_subs_a || [];
    const benchB = m.impact_subs_b || [];
    if (!usedA && !usedB && !benchA.length && !benchB.length) return "";
    const row = (teamName, used, bench) => `
      <div class="impact-summary-row">
        <div>
          <strong>${esc(teamName)}:</strong>
          ${used
            ? `<span class="imp-tag in">IMP IN</span> <strong>${esc(used.player_in)}</strong> replaced <strong>${esc(used.player_out)}</strong> <span class="muted">(Inn ${used.innings_number}, ${esc(used.over)} ov)</span>`
            : `<span class="muted">Not used</span>`}
        </div>
        ${bench.length ? `<div class="small muted">Bench: ${esc(bench.join(", "))}</div>` : ""}
      </div>
    `;
    return `
      <div class="impact-summary-card">
        <div class="small" style="font-weight:750;text-transform:uppercase;color:var(--text-muted);">Impact Subs</div>
        ${row(m.team_a, usedA, benchA)}
        ${row(m.team_b, usedB, benchB)}
      </div>
    `;
  }

  function renderOversTab(m) {
    return m.innings.slice().reverse().map((inn) => `
      <div class="card card-pad mb-2">
        <div class="section-head" style="margin-bottom:6px;">
          <h2 style="font-size:0.94rem;">${esc(inn.batting_team)} — Overs</h2>
          <span class="small muted tabular">${inn.runs}/${inn.wickets} (${esc(inn.overs_display)})</span>
        </div>
        ${inn.overs_log.length
          ? inn.overs_log.slice().reverse().map((ov) => `
              <div class="over-row">
                <div>
                  <strong>Over ${ov.over_number}</strong>
                  <div class="small muted">${esc(ov.bowler)} · ${ov.runs} run${ov.runs === 1 ? "" : "s"}${ov.wickets ? `, ${ov.wickets} wkt` : ""}</div>
                </div>
                <div class="over-pills">
                  ${ov.balls.map((b) => `<span class="ball-pill sm ${ballPillClass(b)}" title="${esc(b.over + (b.run_reason ? " · " + b.run_reason : ""))}">${esc(b.label)}</span>`).join("")}
                </div>
              </div>
            `).join("")
          : `<div class="empty-state small">No overs bowled yet.</div>`}
      </div>
    `).join("");
  }

  function renderCommentaryTab(m) {
    return m.innings.slice().reverse().map((inn) => `
      <div class="card card-pad mb-2">
        <div class="section-head" style="margin-bottom:6px;">
          <h2 style="font-size:0.94rem;">${esc(inn.batting_team)} — Ball-by-Ball</h2>
        </div>
        ${inn.commentary.length
          ? inn.commentary.map((c) => `
              <div class="comm-item">
                <span class="comm-over tabular">${esc(c.over)}</span>
                <span class="ball-pill sm ${c.kind === "wicket" ? "wicket" : c.kind === "six" ? "six" : c.kind === "four" ? "four" : c.kind === "extra" ? "extra" : "dot"}">${esc(c.label)}</span>
                <div>${esc(c.text)}</div>
              </div>
            `).join("")
          : `<div class="empty-state small">No commentary yet.</div>`}
      </div>
    `).join("");
  }

  // --- Render & Event Binding ---
  function render() {
    if (state.route === "home") $app.innerHTML = renderHome();
    else if (state.route === "new") $app.innerHTML = renderNewMatch();
    else if (state.route === "handoff") $app.innerHTML = renderHandoffClaim();
    else $app.innerHTML = renderMatchPage();
    bindEvents();
  }

  function bindEvents() {
    const goNewMatch = () => {
      if (!state.user) {
        openAuthModal("login", () => navigate("/new"));
        return;
      }
      navigate("/new");
    };

    const navHome = document.getElementById("nav-home");
    if (navHome) navHome.onclick = () => navigate("/");
    const navNew = document.getElementById("nav-new");
    if (navNew) navNew.onclick = goNewMatch;
    const navPin = document.getElementById("nav-pin-unlock");
    if (navPin) navPin.onclick = () => openPinModal(state.match ? state.match.match_code : "");
    const navSignIn = document.getElementById("nav-signin");
    if (navSignIn) navSignIn.onclick = () => openAuthModal("login");
    const navSignOut = document.getElementById("nav-signout");
    if (navSignOut) navSignOut.onclick = signOutUser;
    const themeBtn = document.getElementById("theme-toggle");
    if (themeBtn) themeBtn.onclick = toggleTheme;

    const loadDemo = async () => {
      if (!state.user) {
        openAuthModal("login", () => loadDemo());
        return;
      }
      try {
        const data = await api("/api/matches/demo", { method: "POST", body: JSON.stringify({}) });
        state.match = data.match;
        state.isUmpire = true;
        state.session = data.session;
        state.revokedReason = null;
        state.activeDeviceCount = data.active_device_count;
        state.publicUrl = data.public_url;
        window.history.pushState(null, "", `/match/${data.match.id}`);
        state.route = "match";
        connectSSE(data.match.id);
        toast(`Demo match loaded! Match Code: ${data.match.match_code} · Recovery PIN: ${data.demo_pin}`, "success");
        render();
      } catch (err) {
        if (err.code === "AUTH_REQUIRED") {
          openAuthModal("login", () => loadDemo());
          return;
        }
        toast(err.message, "error");
      }
    };

    if (state.route === "home") {
      const gateSignIn = document.getElementById("gate-signin");
      if (gateSignIn) gateSignIn.onclick = () => openAuthModal("login");
      const gateSignUp = document.getElementById("gate-signup");
      if (gateSignUp) gateSignUp.onclick = () => openAuthModal("signup");
      const heroNew = document.getElementById("hero-new");
      if (heroNew) heroNew.onclick = goNewMatch;
      const heroDemo = document.getElementById("hero-demo");
      if (heroDemo) heroDemo.onclick = loadDemo;
      const emptyNew = document.getElementById("empty-new");
      if (emptyNew) emptyNew.onclick = goNewMatch;
      const emptyDemo = document.getElementById("empty-demo");
      if (emptyDemo) emptyDemo.onclick = loadDemo;
      const refresh = document.getElementById("refresh-matches");
      if (refresh) refresh.onclick = loadMatches;
      document.querySelectorAll("[data-delete-match]").forEach((btn) => {
        btn.onclick = async (e) => {
          e.stopPropagation();
          const title = btn.dataset.deleteTitle || "this match";
          if (!confirm(`Delete "${title}" from your match history? This cannot be undone.`)) return;
          try {
            await api(`/api/matches/${encodeURIComponent(btn.dataset.deleteMatch)}`, { method: "DELETE" });
            toast("Match deleted", "success");
            await loadMatches();
          } catch (err) {
            if (err.code === "AUTH_REQUIRED") {
              openAuthModal("login");
              return;
            }
            toast(err.message, "error");
          }
        };
      });
      document.querySelectorAll("[data-open-match]").forEach((card) => {
        card.onclick = () => navigate(`/match/${card.dataset.openMatch}`);
      });
    }

    if (state.route === "new") {
      const back = document.getElementById("back-home");
      if (back) back.onclick = () => navigate("/");

      const cleanName = (raw) => String(raw || "").trim().replace(/\s+/g, " ").slice(0, 48);
      const getMaxPlayers = () => {
        const el = document.getElementById("m-players");
        const val = Number(el ? el.value : 11);
        if (!Number.isFinite(val)) return 11;
        return Math.min(15, Math.max(2, Math.floor(val)));
      };

      const syncSquadUI = (teamKey) => {
        const maxPlayers = getMaxPlayers();
        const maxImpact = Math.max(0, 15 - maxPlayers);
        const list = teamKey === "A" ? state.newSquadA : state.newSquadB;
        const impList = teamKey === "A" ? state.newImpactA : state.newImpactB;
        const lower = teamKey.toLowerCase();

        const listEl = document.getElementById(`m-squad${lower}-list`);
        const countEl = document.getElementById(`m-squad${lower}-count`);
        const inputEl = document.getElementById(`m-squad${lower}-input`);
        const addBtn = document.getElementById(`m-squad${lower}-add`);
        const labelEl = document.querySelector(`label[for="m-squad${lower}-input"]`);

        if (labelEl) {
          labelEl.textContent = maxPlayers === 11
            ? `Team ${teamKey} Playing XI (optional)`
            : `Team ${teamKey} Squad (optional)`;
        }
        if (listEl) listEl.innerHTML = renderSquadChips(teamKey, list, false);
        if (countEl) {
          if (list.length > maxPlayers) {
            const extra = list.length - maxPlayers;
            countEl.textContent = `${list.length} / ${maxPlayers} · Remove ${extra}`;
            countEl.className = "squad-count tabular over";
          } else if (list.length === maxPlayers) {
            countEl.textContent = `${list.length} / ${maxPlayers} · Full`;
            countEl.className = "squad-count tabular full";
          } else {
            countEl.textContent = `${list.length} / ${maxPlayers}`;
            countEl.className = "squad-count tabular";
          }
        }
        const isFull = list.length >= maxPlayers;
        if (inputEl) {
          inputEl.disabled = isFull;
          inputEl.placeholder = isFull
            ? (maxPlayers === 11 ? "Playing XI full (11/11)" : `Squad full (${maxPlayers}/${maxPlayers})`)
            : "Enter player name";
        }
        if (addBtn) addBtn.disabled = isFull;

        // Impact Subs bench UI
        const impListEl = document.getElementById(`m-impact${lower}-list`);
        const impCountEl = document.getElementById(`m-impact${lower}-count`);
        const impInputEl = document.getElementById(`m-impact${lower}-input`);
        const impAddBtn = document.getElementById(`m-impact${lower}-add`);

        if (impListEl) impListEl.innerHTML = renderSquadChips(teamKey, impList, true);
        if (impCountEl) {
          if (impList.length > maxImpact) {
            const extra = impList.length - maxImpact;
            impCountEl.textContent = `${impList.length} / ${maxImpact} · Remove ${extra}`;
            impCountEl.className = "squad-count tabular over";
          } else if (maxImpact > 0 && impList.length === maxImpact) {
            impCountEl.textContent = `${impList.length} / ${maxImpact} · Full`;
            impCountEl.className = "squad-count tabular full";
          } else {
            impCountEl.textContent = `${impList.length} / ${maxImpact}`;
            impCountEl.className = "squad-count tabular";
          }
        }
        const impFull = impList.length >= maxImpact;
        if (impInputEl) {
          impInputEl.disabled = impFull;
          impInputEl.placeholder = maxImpact === 0
            ? "No slots (15/15 on field)"
            : (impFull ? `Bench full (${maxImpact}/${maxImpact})` : "Enter impact sub name");
        }
        if (impAddBtn) impAddBtn.disabled = impFull;

        const hintEl = document.getElementById("m-squad-hint");
        const impToggle = document.getElementById("m-enable-impact");
        const impToggleLabel = document.getElementById("m-impact-toggle-label");
        const impToggleMeta = document.getElementById("m-impact-toggle-meta");
        const impSecA = document.getElementById("m-impacta-section");
        const impSecB = document.getElementById("m-impactb-section");
        const showImpact = Boolean(state.newImpactEnabled && maxImpact > 0);
        if (impToggle) {
          impToggle.disabled = maxImpact === 0;
          impToggle.checked = showImpact;
        }
        if (impToggleLabel) {
          impToggleLabel.classList.toggle("active", showImpact);
        }
        if (impToggleMeta) {
          impToggleMeta.textContent = maxImpact > 0
            ? `(up to ${maxImpact} per team)`
            : `(0 slots — 15/15 on field)`;
        }
        if (impSecA) impSecA.hidden = !showImpact;
        if (impSecB) impSecB.hidden = !showImpact;
        if (hintEl) {
          hintEl.hidden = !showImpact;
          hintEl.textContent = maxImpact > 0
            ? `Each team can register up to a 15-member squad: ${maxPlayers} Playing ${maxPlayers === 11 ? "XI" : "players"} + up to ${maxImpact} Impact Sub${maxImpact === 1 ? "" : "s"} (bench). Each team may use 1 Impact Sub during the match.`
            : `All 15 squad slots are assigned to the playing side — no Impact Sub slots remaining.`;
        }

        [listEl, impListEl].forEach((container) => {
          if (!container) return;
          container.querySelectorAll("[data-remove-squad]").forEach((btn) => {
            btn.onclick = () => {
              const key = btn.dataset.removeSquad;
              const role = btn.dataset.removeRole;
              const idx = Number(btn.dataset.removeIdx);
              const target = role === "impact"
                ? (key === "A" ? state.newImpactA : state.newImpactB)
                : (key === "A" ? state.newSquadA : state.newSquadB);
              if (idx >= 0 && idx < target.length) {
                target.splice(idx, 1);
                syncSquadUI(key);
              }
            };
          });
        });
      };

      const addDraftPlayer = (teamKey, role = "playing", silent = false) => {
        const lower = teamKey.toLowerCase();
        const isImpact = role === "impact";
        const input = document.getElementById(isImpact ? `m-impact${lower}-input` : `m-squad${lower}-input`);
        if (!input) return;
        const name = cleanName(input.value);
        if (!name) {
          if (!silent && !input.disabled) input.focus();
          return;
        }
        const maxPlayers = getMaxPlayers();
        const maxImpact = Math.max(0, 15 - maxPlayers);
        const xiList = teamKey === "A" ? state.newSquadA : state.newSquadB;
        const impList = teamKey === "A" ? state.newImpactA : state.newImpactB;
        const target = isImpact ? impList : xiList;
        const limit = isImpact ? maxImpact : maxPlayers;

        if (xiList.some((p) => p.toLowerCase() === name.toLowerCase())) {
          if (!silent) toast(`${name} is already in Team ${teamKey}'s Playing XI.`, "error");
          input.select();
          return;
        }
        if (impList.some((p) => p.toLowerCase() === name.toLowerCase())) {
          if (!silent) toast(`${name} is already on Team ${teamKey}'s Impact Sub bench.`, "error");
          input.select();
          return;
        }
        if (target.length >= limit) {
          if (!silent) {
            toast(
              isImpact
                ? `Team ${teamKey} already has ${limit} Impact Sub${limit === 1 ? "" : "s"} (max 15-member squad).`
                : `Team ${teamKey} already has ${limit} players (Players per Side limit).`,
              "error"
            );
          }
          return;
        }
        target.push(name);
        input.value = "";
        syncSquadUI(teamKey);
        if (!silent && target.length < limit) input.focus();
      };

      syncSquadUI("A");
      syncSquadUI("B");

      const playersPerSideInput = document.getElementById("m-players");
      if (playersPerSideInput) {
        playersPerSideInput.addEventListener("input", () => {
          syncSquadUI("A");
          syncSquadUI("B");
        });
      }

      const enableImpactChk = document.getElementById("m-enable-impact");
      if (enableImpactChk) {
        enableImpactChk.addEventListener("change", () => {
          state.newImpactEnabled = enableImpactChk.checked;
          syncSquadUI("A");
          syncSquadUI("B");
          if (state.newImpactEnabled) {
            const firstImp = document.getElementById("m-impacta-input");
            if (firstImp && !firstImp.disabled) firstImp.focus();
          }
        });
      }

      ["A", "B"].forEach((teamKey) => {
        const lower = teamKey.toLowerCase();
        [["playing", `m-squad${lower}-add`, `m-squad${lower}-input`], ["impact", `m-impact${lower}-add`, `m-impact${lower}-input`]].forEach(
          ([role, btnId, inputId]) => {
            const addBtn = document.getElementById(btnId);
            const input = document.getElementById(inputId);
            if (addBtn) addBtn.onclick = () => addDraftPlayer(teamKey, role);
            if (input) {
              input.addEventListener("keydown", (e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  addDraftPlayer(teamKey, role);
                }
              });
            }
          }
        );
      });

      // Wire filterable dropdowns for Striker, Non-Striker, and Opening Bowler
      const getBattingFirstKey = () => {
        const tw = document.getElementById("m-toss-winner")?.value || "A";
        const td = document.getElementById("m-toss-dec")?.value || "bat";
        return ((tw === "A" && td === "bat") || (tw === "B" && td === "bowl")) ? "A" : "B";
      };
      const getTeamLabel = (key) => {
        const el = document.getElementById(key === "A" ? "m-teama" : "m-teamb");
        const val = el ? el.value.trim() : "";
        return val || (key === "A" ? "Team A" : "Team B");
      };
      const syncOpenerLabels = () => {
        const batKey = getBattingFirstKey();
        const bowlKey = batKey === "A" ? "B" : "A";
        const batLabel = getTeamLabel(batKey);
        const bowlLabel = getTeamLabel(bowlKey);
        const sLbl = document.getElementById("m-striker-label");
        const nsLbl = document.getElementById("m-nonstriker-label");
        const bwLbl = document.getElementById("m-bowler-label");
        if (sLbl) sLbl.textContent = `Striker (${batLabel})`;
        if (nsLbl) nsLbl.textContent = `Non-Striker (${batLabel})`;
        if (bwLbl) bwLbl.textContent = `Opening Bowler (${bowlLabel})`;
      };
      syncOpenerLabels();

      const mStrikerEl = document.getElementById("m-striker");
      const mNonStrikerEl = document.getElementById("m-nonstriker");
      const mStrikerCombo = attachPlayerCombo(
        "m-striker",
        () => (getBattingFirstKey() === "A" ? state.newSquadA : state.newSquadB),
        {
          excludeFn: () => (mNonStrikerEl ? mNonStrikerEl.value : ""),
          emptyText: "Add players to Playing XI above, or type a name.",
          onSelect: () => { if (mNonStrikerCombo) mNonStrikerCombo.refresh(); },
        }
      );
      const mNonStrikerCombo = attachPlayerCombo(
        "m-nonstriker",
        () => (getBattingFirstKey() === "A" ? state.newSquadA : state.newSquadB),
        {
          excludeFn: () => (mStrikerEl ? mStrikerEl.value : ""),
          emptyText: "Add players to Playing XI above, or type a name.",
          onSelect: () => { if (mStrikerCombo) mStrikerCombo.refresh(); },
        }
      );
      const mBowlerCombo = attachPlayerCombo(
        "m-bowler",
        () => (getBattingFirstKey() === "A" ? state.newSquadB : state.newSquadA),
        {
          emptyText: "Add players to Playing XI above, or type a name.",
        }
      );

      ["m-teama", "m-teamb", "m-toss-winner", "m-toss-dec"].forEach((id) => {
        const el = document.getElementById(id);
        if (!el) return;
        const evt = el.tagName === "SELECT" ? "change" : "input";
        el.addEventListener(evt, () => {
          syncOpenerLabels();
          if (mStrikerCombo) mStrikerCombo.refresh();
          if (mNonStrikerCombo) mNonStrikerCombo.refresh();
          if (mBowlerCombo) mBowlerCombo.refresh();
        });
      });

      const openScanSquadModal = (teamKey, role = "playing") => {
        const isImpact = role === "impact";
        const maxPlayers = getMaxPlayers();
        const maxImpact = Math.max(0, 15 - maxPlayers);
        const xiList = teamKey === "A" ? state.newSquadA : state.newSquadB;
        const impList = teamKey === "A" ? state.newImpactA : state.newImpactB;
        const teamLabel = (document.getElementById(teamKey === "A" ? "m-teama" : "m-teamb")?.value.trim()) || `Team ${teamKey}`;
        const slotsLeft = isImpact ? Math.max(0, maxImpact - impList.length) : Math.max(0, maxPlayers - xiList.length);
        const benchSlotsLeft = Math.max(0, maxImpact - impList.length);
        const targetLabel = isImpact ? "Impact Subs" : (maxPlayers === 11 ? "Playing XI" : "Squad");

        if (slotsLeft <= 0 && (isImpact || benchSlotsLeft <= 0)) {
          toast(`${teamLabel}'s ${targetLabel} is already full.`, "error");
          return;
        }

        let stream = null;
        let previewUrl = "";
        let rawText = "";
        let ocrEngine = "";
        let detectedRows = []; // [{ name, checked }]
        let statusText = "";
        let stage = "pick"; // pick | camera | scanning | review

        const stopStream = () => {
          if (stream) {
            stream.getTracks().forEach((t) => t.stop());
            stream = null;
          }
        };

        const parsePlayerNamesClient = (text) => {
          if (!text) return [];
          const headerRe = /^(?:(?:team\s*(?:a|b|1|2)\s+)?(?:playing\s*(?:xi|11|squad|team)|team\s*(?:a|b|1|2|list|name|sheet|players)?|(?:full\s*)?squad(?:\s*list)?|players?(?:\s*list|\s*names?)?|impact\s*(?:subs?|players?)(?:\s*list)?|substitutes?|bench|reserves?|extras?|12th\s*man)|match(?:\s*title|\s*no|\s*date)?|date|venue|ground|pitch|overs?|toss|captain|vice\s*captain|wicket\s*keeper|umpire|scorer|signature|sign|sl\.?\s*no|sr\.?\s*no|s\.?\s*no|no\.?|name)$/i;
          const seen = new Set();
          const out = [];
          for (const origLine of String(text).split(/\r?\n/)) {
            const line = origLine.trim();
            if (!line) continue;
            if (/^(?:venue|ground|date|time|match|toss|overs|umpire|scorer|title|format|signature)\s*[:\-]/i.test(line)) continue;
            const parts = /[,;]/.test(line) ? line.split(/[,;]+/) : (line.includes("\t") ? line.split(/\t+/) : [line]);
            for (const p of parts) {
              let s = p.trim();
              s = s.replace(/^\s*(?:\(?\d{1,2}\)?[.)\-:]+|\(?[•·▪◦*+|]+\)?\s*|[#\-–—]\s+)+/, "");
              s = s.replace(/^\s*\d{1,2}\s+(?=[A-Za-z])/, "");
              s = s.replace(/^(?:12th\s*man|captain|cap|c|wk|vc)\s*[:\-]\s*/i, "");
              s = s.replace(/\s*(?:[\(\[]\s*(?:c|vc|wk|w\/k|cap|capt|captain|keeper|bat|batter|batsman|bowl|bowler|ar|all[\s-]*rounder|sub|imp|impact)\s*[\)\]]|\s+[-–—]\s*(?:c|vc|wk|captain|wicket[\s-]*keeper|batter|batsman|bowler|all[\s-]*rounder|sub|impact)\b.*)+\s*$/i, "");
              s = s.replace(/^[^A-Za-z]+/, "").replace(/[^A-Za-z.'\s-]+$/, "").replace(/\s+/g, " ").trim().replace(/[-:;,]$/, "").trim();
              if (!s || headerRe.test(s.replace(/[:\-]+$/, "").trim())) continue;
              const letters = (s.match(/[A-Za-z]/g) || []).length;
              const digits = (s.match(/\d/g) || []).length;
              if (letters < 2 || digits > letters) continue;
              s = s.slice(0, 48);
              const k = s.toLowerCase();
              if (!seen.has(k)) {
                seen.add(k);
                out.push(s);
              }
            }
          }
          return out;
        };

        const loadTesseractCdn = () => new Promise((resolve, reject) => {
          if (window.Tesseract) return resolve(window.Tesseract);
          const script = document.createElement("script");
          script.src = "https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js";
          script.async = true;
          script.onload = () => (window.Tesseract ? resolve(window.Tesseract) : reject(new Error("OCR library failed to initialize.")));
          script.onerror = () => reject(new Error("Could not load browser OCR. Check your internet connection."));
          document.head.appendChild(script);
        });

        const resizeDataUrl = (fileOrDataUrl) => new Promise((resolve, reject) => {
          const readAsUrl = typeof fileOrDataUrl === "string"
            ? Promise.resolve(fileOrDataUrl)
            : new Promise((res, rej) => {
                const fr = new FileReader();
                fr.onload = () => res(fr.result);
                fr.onerror = () => rej(new Error("Could not read image file."));
                fr.readAsDataURL(fileOrDataUrl);
              });

          readAsUrl.then((src) => {
            const img = new Image();
            img.onload = () => {
              const maxSide = 1800;
              let { width, height } = img;
              if (width > maxSide || height > maxSide) {
                const scale = maxSide / Math.max(width, height);
                width = Math.max(1, Math.round(width * scale));
                height = Math.max(1, Math.round(height * scale));
              }
              const canvas = document.createElement("canvas");
              canvas.width = width;
              canvas.height = height;
              const ctx = canvas.getContext("2d");
              ctx.fillStyle = "#ffffff";
              ctx.fillRect(0, 0, width, height);
              ctx.drawImage(img, 0, 0, width, height);
              resolve(canvas.toDataURL("image/jpeg", 0.88));
            };
            img.onerror = () => reject(new Error("Unsupported or corrupted image."));
            img.src = src;
          }).catch(reject);
        });

        const runOcr = async (source) => {
          stopStream();
          stage = "scanning";
          statusText = "Preparing image…";
          renderModalContent();
          try {
            const dataUrl = await resizeDataUrl(source);
            previewUrl = dataUrl;
            statusText = "Reading player names from image…";
            renderModalContent();

            let players = [];
            rawText = "";
            ocrEngine = "";

            // 1. Try fast local/server Tesseract OCR first
            try {
              const resp = await api("/api/ocr/players", {
                method: "POST",
                body: JSON.stringify({ image: dataUrl }),
              });
              if (resp && resp.available) {
                rawText = resp.raw_text || "";
                players = Array.isArray(resp.players) ? resp.players : [];
                ocrEngine = "Server OCR (Tesseract)";
              }
            } catch (err) {
              if (err.code === "AUTH_REQUIRED") {
                closeModal();
                openAuthModal("login");
                return;
              }
              // Fall through to browser OCR fallback
            }

            // 2. Fallback: load Tesseract.js in the browser if server OCR isn't installed
            if (!ocrEngine) {
              statusText = "Loading browser OCR…";
              renderModalContent();
              const T = await loadTesseractCdn();
              const res = await T.recognize(dataUrl, "eng", {
                logger: (msg) => {
                  if (msg.status === "recognizing text" && typeof msg.progress === "number") {
                    const el = document.getElementById("scan-status-text");
                    if (el) el.textContent = `Reading player names… ${Math.round(msg.progress * 100)}%`;
                  }
                },
              });
              rawText = (res && res.data && res.data.text) ? res.data.text.trim() : "";
              players = parsePlayerNamesClient(rawText);
              ocrEngine = "Browser OCR (Tesseract.js)";
            }

            const existingLower = new Set([...xiList, ...impList].map((n) => n.toLowerCase()));
            detectedRows = players.map((name) => ({
              name,
              checked: !existingLower.has(name.toLowerCase()),
            }));
            stage = "review";
            renderModalContent();
          } catch (err) {
            toast(err.message || "Could not scan image.", "error");
            stage = "pick";
            renderModalContent();
          }
        };

        const renderModalContent = () => {
          const bodyEl = document.querySelector("#modal-root .modal-body");
          if (!bodyEl) return;

          if (stage === "pick") {
            const hasGetUserMedia = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
            bodyEl.innerHTML = `
              <div class="info-note mb-2">
                Snap a clear, well-lit photo of a handwritten or printed <strong>${esc(targetLabel)}</strong> sheet. You can review and edit every name before adding.
              </div>
              <div class="scan-actions-grid">
                <label class="btn btn-primary" style="cursor:pointer;">
                  ${icons.camera} Take Photo
                  <input type="file" id="scan-capture-input" accept="image/*" capture="environment" hidden />
                </label>
                <label class="btn" style="cursor:pointer;">
                  Upload Image
                  <input type="file" id="scan-file-input" accept="image/*" hidden />
                </label>
                ${hasGetUserMedia ? `<button type="button" class="btn full-span" id="scan-live-cam-btn">${icons.camera} Open Live Camera Preview</button>` : ""}
              </div>
              <div class="small muted">Tips: hold the camera straight over the list, keep one name per line, and avoid shadows on the paper.</div>
            `;
            const capInp = document.getElementById("scan-capture-input");
            const fileInp = document.getElementById("scan-file-input");
            if (capInp) capInp.onchange = () => { if (capInp.files && capInp.files[0]) runOcr(capInp.files[0]); };
            if (fileInp) fileInp.onchange = () => { if (fileInp.files && fileInp.files[0]) runOcr(fileInp.files[0]); };
            const liveBtn = document.getElementById("scan-live-cam-btn");
            if (liveBtn) {
              liveBtn.onclick = async () => {
                try {
                  stream = await navigator.mediaDevices.getUserMedia({
                    video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 960 } },
                    audio: false,
                  });
                  stage = "camera";
                  renderModalContent();
                } catch {
                  toast("Camera access blocked or unavailable — use Take Photo or Upload Image instead.", "error");
                }
              };
            }
            return;
          }

          if (stage === "camera") {
            bodyEl.innerHTML = `
              <div class="scan-video-wrap">
                <video id="scan-video" autoplay playsinline muted></video>
              </div>
              <div class="scan-actions-grid">
                <button type="button" class="btn" id="scan-cam-cancel">Cancel</button>
                <button type="button" class="btn btn-primary" id="scan-cam-snap">${icons.camera} Capture Photo</button>
              </div>
            `;
            const video = document.getElementById("scan-video");
            if (video && stream) video.srcObject = stream;
            document.getElementById("scan-cam-cancel").onclick = () => {
              stopStream();
              stage = "pick";
              renderModalContent();
            };
            document.getElementById("scan-cam-snap").onclick = () => {
              if (!video || !video.videoWidth) {
                toast("Camera is still starting — try again in a second.", "error");
                return;
              }
              const canvas = document.createElement("canvas");
              canvas.width = video.videoWidth;
              canvas.height = video.videoHeight;
              canvas.getContext("2d").drawImage(video, 0, 0);
              runOcr(canvas.toDataURL("image/jpeg", 0.9));
            };
            return;
          }

          if (stage === "scanning") {
            bodyEl.innerHTML = `
              ${previewUrl ? `<div class="scan-preview-row"><img src="${previewUrl}" alt="Scanned sheet" class="scan-preview-thumb" /><div class="small muted">Processing team sheet…</div></div>` : ""}
              <div class="scan-status">
                <span class="scan-spinner"></span>
                <span id="scan-status-text">${esc(statusText)}</span>
              </div>
            `;
            return;
          }

          // stage === "review"
          const checkedCount = detectedRows.filter((r) => r.checked && cleanName(r.name)).length;
          const canSpillToBench = state.newImpactEnabled && !isImpact && benchSlotsLeft > 0 && checkedCount > slotsLeft;

          bodyEl.innerHTML = `
            <div class="scan-preview-row">
              ${previewUrl ? `<img src="${previewUrl}" alt="Scanned list" class="scan-preview-thumb" />` : ""}
              <div style="flex:1;min-width:0;">
                <div style="font-weight:750;font-size:0.86rem;">${detectedRows.length} name${detectedRows.length === 1 ? "" : "s"} detected</div>
                <div class="small muted">${esc(ocrEngine || "OCR")} · ${slotsLeft} ${esc(targetLabel)} slot${slotsLeft === 1 ? "" : "s"} left</div>
              </div>
              <button type="button" class="btn btn-sm" id="scan-retry-btn">Rescan</button>
            </div>
            ${detectedRows.length
              ? `<div class="scan-list" id="scan-rows-list">
                  ${detectedRows.map((row, idx) => `
                    <div class="scan-row">
                      <input type="checkbox" data-scan-chk="${idx}" ${row.checked ? "checked" : ""} />
                      <input type="text" class="input" data-scan-name="${idx}" value="${esc(row.name)}" maxlength="48" placeholder="Player name" />
                      <button type="button" class="squad-chip-remove" data-scan-del="${idx}" aria-label="Remove row" title="Remove">&times;</button>
                    </div>
                  `).join("")}
                </div>`
              : `<div class="warn-note mb-2">No clear player names were read. Try a brighter, closer photo or add names manually below.</div>`}
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;flex-wrap:wrap;">
              <button type="button" class="btn btn-sm" id="scan-add-row">${icons.plus} Add Row</button>
              <button type="button" class="btn btn-sm btn-ghost" id="scan-toggle-raw">View Raw Text</button>
            </div>
            <pre class="scan-raw-box" id="scan-raw-box" hidden>${esc(rawText || "(empty)")}</pre>
            ${canSpillToBench ? `
              <label class="scan-overflow-opt">
                <input type="checkbox" id="scan-spill-bench" checked />
                <span>Add extra players (up to ${benchSlotsLeft}) to <strong>Impact Subs</strong> bench automatically.</span>
              </label>
            ` : ""}
            <button type="button" class="btn btn-primary btn-lg btn-block" id="scan-confirm-btn">Add Selected Players</button>
          `;

          document.getElementById("scan-retry-btn").onclick = () => {
            stage = "pick";
            renderModalContent();
          };
          document.getElementById("scan-toggle-raw").onclick = () => {
            const box = document.getElementById("scan-raw-box");
            if (box) box.hidden = !box.hidden;
          };
          document.getElementById("scan-add-row").onclick = () => {
            detectedRows.push({ name: "", checked: true });
            renderModalContent();
            const inputs = bodyEl.querySelectorAll("[data-scan-name]");
            if (inputs.length) inputs[inputs.length - 1].focus();
          };
          bodyEl.querySelectorAll("[data-scan-chk]").forEach((cb) => {
            cb.onchange = () => { detectedRows[Number(cb.dataset.scanChk)].checked = cb.checked; };
          });
          bodyEl.querySelectorAll("[data-scan-name]").forEach((inp) => {
            inp.oninput = () => { detectedRows[Number(inp.dataset.scanName)].name = inp.value; };
          });
          bodyEl.querySelectorAll("[data-scan-del]").forEach((btn) => {
            btn.onclick = () => {
              detectedRows.splice(Number(btn.dataset.scanDel), 1);
              renderModalContent();
            };
          });
          document.getElementById("scan-confirm-btn").onclick = () => {
            const spill = Boolean(document.getElementById("scan-spill-bench")?.checked);
            let addedMain = 0;
            let addedBench = 0;
            let skipped = 0;

            for (const row of detectedRows) {
              if (!row.checked) continue;
              const name = cleanName(row.name);
              if (!name) continue;
              const exists = xiList.some((p) => p.toLowerCase() === name.toLowerCase())
                || impList.some((p) => p.toLowerCase() === name.toLowerCase());
              if (exists) {
                skipped++;
                continue;
              }
              if (isImpact) {
                if (impList.length < maxImpact) {
                  impList.push(name);
                  addedMain++;
                } else {
                  skipped++;
                }
              } else {
                if (xiList.length < maxPlayers) {
                  xiList.push(name);
                  addedMain++;
                } else if (spill && impList.length < maxImpact) {
                  impList.push(name);
                  addedBench++;
                } else {
                  skipped++;
                }
              }
            }

            syncSquadUI(teamKey);
            if (mStrikerCombo) mStrikerCombo.refresh();
            if (mNonStrikerCombo) mNonStrikerCombo.refresh();
            if (mBowlerCombo) mBowlerCombo.refresh();
            closeModal();

            const parts = [];
            if (addedMain) parts.push(`${addedMain} added to ${targetLabel}`);
            if (addedBench) parts.push(`${addedBench} added to Impact Subs`);
            if (skipped) parts.push(`${skipped} skipped (duplicate/full)`);
            toast(parts.length ? parts.join(" · ") : "No new players added.", parts.length && (addedMain || addedBench) ? "success" : "info");
          };
        };

        openModal(`Scan ${targetLabel} — ${teamLabel}`, `<div></div>`, "", () => {
          const prevCleanup = state.modalCleanup;
          state.modalCleanup = () => {
            stopStream();
            if (prevCleanup) prevCleanup();
          };
          renderModalContent();
        });
      };

      document.querySelectorAll("[data-scan-team]").forEach((btn) => {
        btn.onclick = () => openScanSquadModal(btn.dataset.scanTeam, btn.dataset.scanRole || "playing");
      });

      const form = document.getElementById("create-match-form");
      if (form) {
        form.onsubmit = async (e) => {
          e.preventDefault();
          // Include any player name typed into the box but not yet clicked with '+'
          addDraftPlayer("A", "playing", true);
          addDraftPlayer("B", "playing", true);
          const maxPlayers = getMaxPlayers();
          const maxImpact = Math.max(0, 15 - maxPlayers);
          const useImpact = Boolean(state.newImpactEnabled && maxImpact > 0);
          if (useImpact) {
            addDraftPlayer("A", "impact", true);
            addDraftPlayer("B", "impact", true);
          }
          if (state.newSquadA.length > maxPlayers) {
            toast(`Team A has ${state.newSquadA.length} players, exceeding Players per Side (${maxPlayers}). Remove ${state.newSquadA.length - maxPlayers} player(s).`, "error");
            return;
          }
          if (state.newSquadB.length > maxPlayers) {
            toast(`Team B has ${state.newSquadB.length} players, exceeding Players per Side (${maxPlayers}). Remove ${state.newSquadB.length - maxPlayers} player(s).`, "error");
            return;
          }
          if (useImpact && state.newImpactA.length > maxImpact) {
            toast(`Team A has ${state.newImpactA.length} Impact Subs, exceeding the 15-member squad limit (${maxImpact} allowed).`, "error");
            return;
          }
          if (useImpact && state.newImpactB.length > maxImpact) {
            toast(`Team B has ${state.newImpactB.length} Impact Subs, exceeding the 15-member squad limit (${maxImpact} allowed).`, "error");
            return;
          }
          const team_a = document.getElementById("m-teama").value.trim();
          const team_b = document.getElementById("m-teamb").value.trim();
          const tossSel = document.getElementById("m-toss-winner").value;
          const payload = {
            team_a,
            team_b,
            overs: Number(document.getElementById("m-overs").value),
            players_per_side: Number(document.getElementById("m-players").value),
            venue: document.getElementById("m-venue").value.trim(),
            umpire_pin: document.getElementById("m-pin").value.trim(),
            toss_winner: tossSel === "A" ? team_a : team_b,
            toss_decision: document.getElementById("m-toss-dec").value,
            title: document.getElementById("m-title").value.trim(),
            squad_a: state.newSquadA.slice(),
            squad_b: state.newSquadB.slice(),
            impact_subs_a: useImpact ? state.newImpactA.slice() : [],
            impact_subs_b: useImpact ? state.newImpactB.slice() : [],
            striker: document.getElementById("m-striker").value.trim(),
            non_striker: document.getElementById("m-nonstriker").value.trim(),
            bowler: document.getElementById("m-bowler").value.trim(),
          };
          try {
            const data = await api("/api/matches", { method: "POST", body: JSON.stringify(payload) });
            state.match = data.match;
            state.isUmpire = true;
            state.session = data.session;
            state.revokedReason = null;
            state.activeDeviceCount = data.active_device_count;
            state.publicUrl = data.public_url;
            window.history.pushState(null, "", `/match/${data.match.id}`);
            state.newSquadA = [];
            state.newSquadB = [];
            state.newImpactA = [];
            state.newImpactB = [];
            state.newImpactEnabled = false;
            state.route = "match";
            connectSSE(data.match.id);
            toast(`Match created! Code: ${data.match.match_code}`, "success");
            render();
          } catch (err) {
            if (err.code === "AUTH_REQUIRED") {
              openAuthModal("login");
              return;
            }
            toast(err.message, "error");
          }
        };
      }
    }

    if (state.route === "handoff") {
      const goHome = document.getElementById("ho-go-home");
      if (goHome) goHome.onclick = () => navigate("/");
      const openPin = document.getElementById("ho-open-pin");
      if (openPin) openPin.onclick = () => openPinModal();
      const watchOnly = document.getElementById("claim-watch-only");
      if (watchOnly && state.handoffPreview && state.handoffPreview.match) {
        watchOnly.onclick = () => navigate(`/match/${state.handoffPreview.match.id}`);
      }
      const claimBtn = document.getElementById("claim-handoff-btn");
      if (claimBtn) {
        claimBtn.onclick = async () => {
          claimBtn.disabled = true;
          try {
            const device_label = document.getElementById("claim-device-label").value.trim();
            const data = await api("/api/handoff/claim", {
              method: "POST",
              body: JSON.stringify({ token: state.handoffToken, device_label }),
            });
            state.handoffToken = null;
            state.handoffPreview = null;
            state.match = data.match;
            state.isUmpire = true;
            state.session = data.session;
            state.revokedReason = null;
            state.activeDeviceCount = data.active_device_count;
            state.publicUrl = data.public_url;
            window.history.replaceState(null, "", `/match/${data.match.id}`);
            state.route = "match";
            connectSSE(data.match.id);
            toast(
              data.revoked_others
                ? "Control transferred! You are now the sole active umpire."
                : "Joined as co-umpire! You can now score.",
              "success"
            );
            render();
          } catch (err) {
            claimBtn.disabled = false;
            toast(err.message, "error");
            state.handoffPreview = { valid: false, reason: err.message };
            render();
          }
        };
      }
    }

    if (state.route === "match" && state.match) {
      document.querySelectorAll("[data-tab]").forEach((btn) => {
        btn.onclick = () => {
          state.activeTab = btn.dataset.tab;
          render();
        };
      });

      const hoBtn = document.getElementById("open-handoff-btn");
      if (hoBtn) hoBtn.onclick = () => openHandoffModal("share");
      const lowBatBtn = document.getElementById("low-bat-handoff");
      if (lowBatBtn) lowBatBtn.onclick = () => openHandoffModal("share");
      const unlockBtn = document.getElementById("unlock-umpire-btn");
      if (unlockBtn) unlockBtn.onclick = () => openPinModal(state.match.match_code);
      const copySpecBtn = document.getElementById("copy-spec-btn");
      if (copySpecBtn) copySpecBtn.onclick = () => copyText(state.publicUrl || window.location.href, "Spectator link copied!");
      const viewScBtn = document.getElementById("view-full-scorecard-btn");
      if (viewScBtn) {
        viewScBtn.onclick = () => {
          state.activeTab = "scorecard";
          render();
        };
      }
      document.querySelectorAll("[data-pdf-download]").forEach((link) => {
        link.addEventListener("click", () => toast("Downloading scorecard PDF…", "success"));
      });

      if (state.isUmpire) {
        document.querySelectorAll("[data-run]").forEach((btn) => {
          btn.onclick = () => sendEvent("ball", { bat_runs: Number(btn.dataset.run) });
        });
        document.querySelectorAll("[data-extra]").forEach((btn) => {
          btn.onclick = () => openExtraModal(btn.dataset.extra);
        });
        const moreBtn = document.getElementById("more-runs-btn");
        if (moreBtn) moreBtn.onclick = openMoreRunsModal;
        const wkBtn = document.getElementById("wicket-btn");
        if (wkBtn) wkBtn.onclick = openWicketModal;
        const undoBtn = document.getElementById("undo-btn");
        if (undoBtn) undoBtn.onclick = undoLast;
        const swapBtn = document.getElementById("swap-btn");
        if (swapBtn) swapBtn.onclick = () => sendEvent("swap_strike");
        const chgBowler = document.getElementById("chg-bowler-btn");
        if (chgBowler) chgBowler.onclick = openBowlerModal;
        const adjOvers = document.getElementById("adj-overs-btn");
        if (adjOvers) adjOvers.onclick = openAdjustOversModal;
        const addPlayer = document.getElementById("add-player-btn");
        if (addPlayer) addPlayer.onclick = () => openAddPlayerModal();
        const impactBtn = document.getElementById("impact-sub-btn");
        if (impactBtn) impactBtn.onclick = openImpactSubModal;
        const endInn = document.getElementById("end-inn-btn");
        if (endInn) {
          endInn.onclick = async () => {
            if (!confirm("End the current innings now?")) return;
            await sendEvent("end_innings", { reason: "declared" });
          };
        }
        const setOpeners = document.getElementById("set-openers-btn");
        if (setOpeners) setOpeners.onclick = () => openSetOpenersModal(false);
        const start2nd = document.getElementById("start-2nd-btn");
        if (start2nd) start2nd.onclick = () => openSetOpenersModal("second");
        const startSo = document.getElementById("start-super-over-btn");
        if (startSo) startSo.onclick = () => openSetOpenersModal("super_over");
        const padSo = document.getElementById("pad-super-over-btn");
        if (padSo) padSo.onclick = () => openSetOpenersModal("super_over");
        const pickBat = document.getElementById("pick-batter-btn");
        if (pickBat) pickBat.onclick = () => openBatterModal("auto");
        const pickBowl = document.getElementById("pick-bowler-btn");
        if (pickBowl) pickBowl.onclick = openBowlerModal;
        document.querySelectorAll("[data-retire]").forEach((btn) => {
          btn.onclick = async () => {
            if (!confirm(`Mark ${btn.dataset.retire} as retired hurt?`)) return;
            await sendEvent("retire_hurt", { batter: btn.dataset.retire });
          };
        });
      }
    }
  }

  // --- Boot ---
  (async () => {
    loadServerInfo();
    await loadCurrentUser();
    await navigate(window.location.pathname, false);
  })();
})();

