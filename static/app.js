// FireSafe MVP v3.1 - Frontend con Mapas Reales Interactivos (Leaflet + OpenStreetMap)
let sessionToken = null;
let currentUser = null;
let appState = null;
let citizenPin = { lat: -33.6350, lng: -71.1830 };
let selectedWazeType = "Fuego visible";
let lastSimData = null;
let autoRefreshTimer = null;

// Instancias de mapas Leaflet y sus capas
let citizenMap = null, citizenLayer = null;
let opMap = null, opLayer = null;
let tacMap = null, tacLayer = null;

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function toast(msg, type = "info") {
  const box = document.getElementById("toast-box");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

async function api(path, opts = {}) {
  const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
  if (sessionToken) headers["Authorization"] = `Bearer ${sessionToken}`;
  const res = await fetch(path, Object.assign({}, opts, { headers }));
  const data = await res.json().catch(() => ({}));
  return { status: res.status, data };
}

function createTileLayer() {
  return L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 18,
    attribution: "&copy; OpenStreetMap contributors",
  });
}

// ===== LOGIN =====
async function prefillProfile(username, password) {
  document.getElementById("login-email").value = username;
  document.getElementById("login-password").value = password;
  const { data } = await api(`/api/auth/totp-hint?email=${encodeURIComponent(username)}`);
  if (data.ok) {
    document.getElementById("login-totp").value = data.totp_code;
    toast(`Credenciales de ${username} listas. Presiona "Ingresar a FireSafe".`, "ok");
  }
}

document.getElementById("btn-get-totp").addEventListener("click", async () => {
  const email = document.getElementById("login-email").value.trim();
  if (!email) return toast("Ingresa primero tu usuario o correo.", "warn");
  const { data } = await api(`/api/auth/totp-hint?email=${encodeURIComponent(email)}`);
  if (data.ok) {
    document.getElementById("login-totp").value = data.totp_code;
    toast("Código MFA cargado.", "ok");
  } else {
    toast(data.error || "Usuario no encontrado", "err");
  }
});

document.getElementById("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const email = document.getElementById("login-email").value.trim();
  const password = document.getElementById("login-password").value;
  const totp_code = document.getElementById("login-totp").value.trim();
  const msgEl = document.getElementById("login-msg");
  msgEl.textContent = "Verificando...";

  const { status, data } = await api("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password, totp_code }),
  });

  if (status === 200 && data.ok) {
    sessionToken = data.token;
    currentUser = data.user;
    msgEl.textContent = "";
    enterAuthenticatedView();
  } else {
    msgEl.style.color = "#fca5a5";
    msgEl.textContent = data.error || "Error al iniciar sesión";
  }
});

document.getElementById("btn-logout").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" });
  sessionToken = null;
  currentUser = null;
  appState = null;
  lastSimData = null;
  if (autoRefreshTimer) { clearInterval(autoRefreshTimer); autoRefreshTimer = null; }
  document.getElementById("app-shell").classList.add("hidden");
  document.getElementById("login-screen").classList.remove("hidden");
  document.getElementById("login-totp").value = "";
  toast("Sesión cerrada correctamente.", "info");
});

async function enterAuthenticatedView() {
  document.getElementById("login-screen").classList.add("hidden");
  document.getElementById("app-shell").classList.remove("hidden");

  const roleLabels = {
    ciudadano: "Ciudadano / Vecino",
    operador_central: "Operador Central SENAPRED",
    coordinador_tactico: "Coordinador Táctico CONAF",
    administrador: "Administrador NOC",
  };
  document.getElementById("top-user-info").textContent = `${currentUser.full_name} (${currentUser.organization})`;
  document.getElementById("top-role-badge").textContent = roleLabels[currentUser.role] || currentUser.role;

  ["view-ciudadano", "view-operador", "view-tactico", "view-admin"].forEach((id) => {
    document.getElementById(id).classList.add("hidden");
  });

  if (currentUser.role === "ciudadano") document.getElementById("view-ciudadano").classList.remove("hidden");
  if (currentUser.role === "operador_central") document.getElementById("view-operador").classList.remove("hidden");
  if (currentUser.role === "coordinador_tactico") document.getElementById("view-tactico").classList.remove("hidden");
  if (currentUser.role === "administrador") document.getElementById("view-admin").classList.remove("hidden");

  await refreshState();
  if (autoRefreshTimer) clearInterval(autoRefreshTimer);
  autoRefreshTimer = setInterval(() => {
    if (sessionToken && currentUser) refreshState();
  }, 5000);
}

async function refreshState() {
  const { data } = await api("/api/state");
  if (!data.ok) return;
  appState = data;

  if (currentUser.role === "ciudadano") renderCitizenView();
  if (currentUser.role === "operador_central") renderOperatorView();
  if (currentUser.role === "coordinador_tactico") renderTacticalView();
  if (currentUser.role === "administrador") renderAdminView();
}

// ===== 1. VISTA CIUDADANO (WAZE / SOSAFE CON MAPA REAL + PIN GPS) =====
let citizenAutoLocated = false;
let citizenPinMarker = null;

function getOfflineQueue() {
  try { return JSON.parse(localStorage.getItem("firesafe_offline_queue") || "[]"); }
  catch { return []; }
}
function saveOfflineQueue(q) {
  localStorage.setItem("firesafe_offline_queue", JSON.stringify(q));
  document.getElementById("offline-count").textContent = q.length;
}

function createPinIcon() {
  return L.divIcon({
    className: "custom-pin-wrap",
    html: '<div class="gps-pin"><div class="gps-pin-pulse"></div><div class="gps-pin-head"></div></div>',
    iconSize: [34, 34],
    iconAnchor: [0, 0],
    popupAnchor: [0, -34],
  });
}

async function reverseGeocodeSector(lat, lng) {
  try {
    const res = await fetch(
      `https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat=${lat}&lon=${lng}&zoom=14&accept-language=es`
    );
    if (!res.ok) return;
    const info = await res.json();
    const addr = info.address || {};
    const parts = [
      addr.neighbourhood || addr.suburb || addr.road || addr.village,
      addr.city || addr.town || addr.municipality || addr.county,
    ].filter(Boolean);
    if (parts.length > 0) {
      document.getElementById("cit-sector").value = parts.join(", ");
    }
  } catch {
    // Si no hay conexión a Nominatim, se conserva el valor actual o referencia GPS
  }
}

function updateCitizenPin(lat, lng, centerMap = false, shouldGeocode = true) {
  citizenPin = { lat: Number(lat.toFixed(5)), lng: Number(lng.toFixed(5)) };
  const label = document.getElementById("cit-coords-label");
  if (label) label.textContent = `GPS: ${citizenPin.lat}, ${citizenPin.lng}`;

  if (citizenMap && centerMap) {
    citizenMap.setView([citizenPin.lat, citizenPin.lng], 14);
  }
  renderCitizenMapMarkers();
  if (shouldGeocode) reverseGeocodeSector(citizenPin.lat, citizenPin.lng);
}

function initCitizenMapIfNeeded() {
  if (typeof L === "undefined") return;
  if (!citizenMap) {
    citizenMap = L.map("citizen-map").setView([citizenPin.lat, citizenPin.lng], 11);
    createTileLayer().addTo(citizenMap);
    citizenLayer = L.layerGroup().addTo(citizenMap);
    citizenMap.on("click", (e) => {
      updateCitizenPin(e.latlng.lat, e.latlng.lng, false, true);
      toast(`PIN movido a ${citizenPin.lat}, ${citizenPin.lng}. Toca + REPORTAR para avisar.`, "info");
    });
  }
  setTimeout(() => citizenMap.invalidateSize(), 120);

  if (!citizenAutoLocated) {
    citizenAutoLocated = true;
    citizenUseMyLocation(false);
  }
}

function renderCitizenMapMarkers() {
  if (!citizenLayer || !appState) return;
  citizenLayer.clearLayers();

  (appState.incidents || []).forEach((inc) => {
    L.circleMarker([inc.lat, inc.lng], {
      radius: 12, color: "#ef4444", fillColor: "#ef4444", fillOpacity: 0.45, weight: 2,
    })
      .bindPopup(`<strong>🔥 ${esc(inc.sector)}</strong><br/>Estado: ${esc(inc.status)}`)
      .addTo(citizenLayer);
  });

  (appState.citizen_reports || []).forEach((rep) => {
    L.circleMarker([rep.lat, rep.lng], {
      radius: 7, color: "#0b1220", fillColor: "#f59e0b", fillOpacity: 0.9, weight: 1.5,
    })
      .bindPopup(`<strong>📢 Reporte vecinal</strong><br/>${esc(rep.sector)}<br/>${esc(rep.description)}`)
      .addTo(citizenLayer);
  });

  // PIN real arrastrable para la ubicación del usuario
  citizenPinMarker = L.marker([citizenPin.lat, citizenPin.lng], {
    icon: createPinIcon(),
    draggable: true,
    zIndexOffset: 1000,
  })
    .bindPopup(`<strong>📍 Tu ubicación (PIN)</strong><br/>Lat: ${citizenPin.lat}, Lng: ${citizenPin.lng}<br/><span style="font-size:11px;color:#93a6c7;">Puedes arrastrar este PIN o tocar + REPORTAR</span>`)
    .addTo(citizenLayer);

  citizenPinMarker.on("dragend", (ev) => {
    const pos = ev.target.getLatLng();
    updateCitizenPin(pos.lat, pos.lng, false, true);
    toast(`PIN actualizado a ${citizenPin.lat}, ${citizenPin.lng}.`, "info");
  });
}

function renderCitizenView() {
  const alerts = appState.mass_alerts || [];
  const banner = document.getElementById("citizen-sae-banner");
  if (alerts.length > 0) {
    const a = alerts[0];
    banner.className = "sae-banner alert";
    banner.innerHTML = `
      <div>
        <div style="font-weight:800; font-size:15px;">🚨 ALERTA OFICIAL SAE — ${esc(a.sector)}</div>
        <div style="font-size:13px; margin-top:2px;">${esc(a.message)}</div>
      </div>
      <span class="badge b-red">Activa</span>
    `;
  } else {
    banner.className = "sae-banner safe";
    banner.innerHTML = `<div><strong>✅ Tu sector está sin alertas de evacuación activas.</strong></div>`;
  }

  initCitizenMapIfNeeded();
  renderCitizenMapMarkers();

  const reports = appState.citizen_reports || [];
  document.getElementById("citizen-feed-count").textContent = reports.length;
  document.getElementById("citizen-feed").innerHTML = reports.map((r) => `
    <div class="feed-item">
      <div class="feed-item-top">
        <strong>${esc(r.sector)}</strong>
        <span class="badge ${r.status.includes("Validado") ? "b-green" : "b-amber"}">${esc(r.status)}</span>
      </div>
      <div style="font-size:13px;">${esc(r.description)}</div>
      <div class="small-muted" style="margin-top:4px;">Vecino ${esc(r.anon_citizen_hash)} · GPS ${Number(r.lat).toFixed(4)}, ${Number(r.lng).toFixed(4)} · ${esc(r.created_at.slice(11, 16))} UTC</div>
    </div>
  `).join("") || `<div class="small-muted">Aún no hay reportes vecinales en tu zona.</div>`;

  document.getElementById("offline-count").textContent = getOfflineQueue().length;
  document.getElementById("cit-coords-label").textContent = `GPS: ${citizenPin.lat}, ${citizenPin.lng}`;
}

function citizenUseMyLocation(userTriggered = true) {
  if (!navigator.geolocation) {
    if (userTriggered) toast("Tu navegador no soporta GPS. Toca el mapa o arrastra el PIN.", "warn");
    return;
  }
  if (userTriggered) toast("Obteniendo tu ubicación GPS...", "info");
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      updateCitizenPin(pos.coords.latitude, pos.coords.longitude, true, true);
      if (citizenPinMarker) citizenPinMarker.openPopup();
      toast("📍 PIN fijado en tu ubicación GPS actual.", "ok");
    },
    (err) => {
      if (userTriggered) {
        const reason = err.code === 1
          ? "Permiso de ubicación denegado en el navegador. Puedes mover el PIN tocando el mapa o arrastrándolo."
          : "No se pudo obtener señal GPS. Puedes tocar el mapa o arrastrar el PIN manualmente.";
        toast(reason, "warn");
      }
    },
    { enableHighAccuracy: true, timeout: 8000, maximumAge: 30000 }
  );
}

function openCitizenSheet() {
  document.getElementById("citizen-sheet-backdrop").classList.remove("hidden");
  document.getElementById("cit-coords-label").textContent = `GPS: ${citizenPin.lat}, ${citizenPin.lng}`;
}
function closeCitizenSheet() {
  document.getElementById("citizen-sheet-backdrop").classList.add("hidden");
}
function selectWazeType(btn) {
  document.querySelectorAll(".waze-type-btn").forEach((b) => b.classList.remove("selected"));
  btn.classList.add("selected");
  selectedWazeType = btn.dataset.type;
}

async function submitCitizenWazeReport() {
  const sector = document.getElementById("cit-sector").value.trim() || `Mi ubicación (${citizenPin.lat}, ${citizenPin.lng})`;
  const extra = document.getElementById("cit-desc").value.trim();
  const description = extra ? `${selectedWazeType}: ${extra}` : `${selectedWazeType} reportado por vecino.`;
  const isOffline = document.getElementById("cit-offline").checked;

  const payload = {
    sector, lat: citizenPin.lat, lng: citizenPin.lng, description,
    photo_label: "evidencia_movil.jpg", zone_type: "forestal", synced_from_offline: false,
  };

  if (isOffline) {
    const q = getOfflineQueue();
    q.push(payload);
    saveOfflineQueue(q);
    closeCitizenSheet();
    toast("Guardado sin señal. Se enviará cuando presiones 'Enviar pendientes'.", "warn");
    return;
  }

  const { status, data } = await api("/api/crowdsourcing/report", {
    method: "POST", body: JSON.stringify(payload),
  });
  if ((status === 200 || status === 201) && data.ok) {
    closeCitizenSheet();
    document.getElementById("cit-desc").value = "";
    const isValidated = Boolean(data.promoted_incident_id) || data.status === "Validado por la comunidad";
    toast(
      isValidated
        ? "¡Gracias! 3+ vecinos coincidieron: alerta elevada automáticamente a Emergencia."
        : `¡Reporte ${data.report_id} enviado desde tu ubicación! Gracias por cuidar a tu comunidad.`,
      "ok"
    );
    await refreshState();
  } else {
    toast(data.error || "No se pudo enviar el reporte.", "err");
  }
}

async function syncOfflineQueue() {
  const q = getOfflineQueue();
  if (!q.length) return toast("No hay reportes pendientes por enviar.", "info");
  let sent = 0;
  for (const item of q) {
    item.synced_from_offline = true;
    const { status, data } = await api("/api/crowdsourcing/report", { method: "POST", body: JSON.stringify(item) });
    if ((status === 200 || status === 201) && data.ok) sent++;
  }
  saveOfflineQueue([]);
  toast(`${sent} reporte(s) sincronizados al recuperar señal.`, "ok");
  await refreshState();
}

async function testCitizenRbacBlock() {
  const { status, data } = await api("/api/alerts/dispatch", {
    method: "POST", body: JSON.stringify({ incident_id: "INC-2026-001", pin: "2026" }),
  });
  if (status === 403) toast(`Seguridad RBAC verificada (HTTP 403): ${data.error}`, "ok");
}

// ===== 2. VISTA OPERADOR CENTRAL (MAPA REAL) =====
function renderOperatorView() {
  const m = appState.metrics;
  document.getElementById("op-kpis").innerHTML = `
    <div class="kpi-card"><div class="kpi-label">Incidentes Activos</div><div class="kpi-val" style="color:#fca5a5">${m.active_incidents_count}</div></div>
    <div class="kpi-card"><div class="kpi-label">Nodos IoT Activos</div><div class="kpi-val" style="color:#6ee7b7">${m.active_iot_nodes}/${m.total_iot_nodes}</div></div>
    <div class="kpi-card"><div class="kpi-label">Reportes Vecinales</div><div class="kpi-val" style="color:#fcd34d">${m.citizen_reports_count}</div></div>
    <div class="kpi-card"><div class="kpi-label">Alertas SAE Emitidas</div><div class="kpi-val" style="color:#7dd3fc">${m.mass_alerts_count}</div></div>
  `;

  if (typeof L !== "undefined") {
    if (!opMap) {
      opMap = L.map("op-map").setView([-33.45, -71.4], 7);
      createTileLayer().addTo(opMap);
      opLayer = L.layerGroup().addTo(opMap);
    }
    setTimeout(() => opMap.invalidateSize(), 120);
    opLayer.clearLayers();

    (appState.iot_nodes || []).forEach((n) => {
      L.circleMarker([n.lat, n.lng], {
        radius: 6, color: "#0b1220", fillColor: n.status === "Activo" ? "#10b981" : "#f59e0b", fillOpacity: 0.9, weight: 1.5,
      })
        .bindPopup(`<strong>📡 ${esc(n.node_id)}</strong><br/>${esc(n.sector)}<br/>Temp: ${n.temperature_c}°C (${esc(n.status)})`)
        .addTo(opLayer);
    });
    (appState.satellite_cache || []).forEach((s) => {
      L.circleMarker([s.lat, s.lng], {
        radius: 5, color: "#38bdf8", fillColor: "#38bdf8", fillOpacity: 0.85,
      })
        .bindPopup(`<strong>🛰️ ${esc(s.source_name)}</strong><br/>${esc(s.sector)} (${s.brightness_k}K)`)
        .addTo(opLayer);
    });
    (appState.citizen_reports || []).forEach((rep) => {
      L.circleMarker([rep.lat, rep.lng], {
        radius: 8, color: "#ffffff", fillColor: "#f59e0b", fillOpacity: 0.95, weight: 2,
      })
        .bindPopup(`<strong>📢 Reporte Vecinal (${esc(rep.report_id)})</strong><br/>${esc(rep.sector)}<br/>${esc(rep.description)}<br/><span style="font-size:11px;color:#93a6c7;">GPS: ${Number(rep.lat).toFixed(4)}, ${Number(rep.lng).toFixed(4)} · ${esc(rep.status)}</span>`)
        .addTo(opLayer);
    });
    (appState.incidents || []).forEach((inc) => {
      L.circleMarker([inc.lat, inc.lng], {
        radius: 11, color: "#ef4444", fillColor: "#ef4444", fillOpacity: 0.45, weight: 2,
      })
        .bindPopup(`<strong>🔥 ${esc(inc.incident_id)}</strong><br/>${esc(inc.sector)}<br/>Estado: ${esc(inc.status)}`)
        .addTo(opLayer);
    });
  }

  const incs = appState.incidents || [];
  const opReports = appState.citizen_reports || [];

  // Mostrar primero los reportes ciudadanos pendientes de revisión y luego los incidentes oficiales
  const pendingReportsRows = opReports
    .filter((r) => !r.status.includes("Confirmado") && !r.status.includes("Descartado"))
    .map((r) => `
      <tr style="background: rgba(245, 158, 11, 0.08);">
        <td><strong>${esc(r.report_id)}</strong><div class="small-muted">📢 Ciudadano</div></td>
        <td>${esc(r.sector)}</td>
        <td>${esc(r.description)}</td>
        <td><span class="badge b-amber">${esc(r.status)}</span></td>
        <td style="display:flex; gap:6px; flex-wrap:wrap;">
          <button class="btn btn-success btn-sm" onclick="opReviewCitizenReport('${esc(r.report_id)}','Confirmar')">Confirmar</button>
          <button class="btn btn-secondary btn-sm" onclick="opReviewCitizenReport('${esc(r.report_id)}','Descartar')">Descartar</button>
          <button class="btn btn-secondary btn-sm" onclick="opFocusLocation(${Number(r.lat)}, ${Number(r.lng)})">📍</button>
        </td>
      </tr>
    `).join("");

  const incidentRows = incs.map((i) => `
    <tr>
      <td><strong>${esc(i.incident_id)}</strong><div class="small-muted">${esc(i.source)}</div></td>
      <td>${esc(i.sector)}</td>
      <td>${Math.round(i.confidence * 100)}%</td>
      <td><span class="badge ${i.status === "Controlado" ? "b-green" : i.status === "Falso Positivo" ? "b-blue" : "b-red"}">${esc(i.status)}</span></td>
      <td style="display:flex; gap:6px;">
        <button class="btn btn-secondary btn-sm" onclick="opSetStatus('${esc(i.incident_id)}','Confirmado')">Confirmar</button>
        <button class="btn btn-secondary btn-sm" onclick="opSetStatus('${esc(i.incident_id)}','Falso Positivo')">Descartar</button>
      </td>
    </tr>
  `).join("");

  document.getElementById("op-incidents-tbody").innerHTML = pendingReportsRows + incidentRows;

  const sel = document.getElementById("op-alert-incident");
  const prevSel = sel.value;
  sel.innerHTML = incs.map((i) => `<option value="${esc(i.incident_id)}">${esc(i.incident_id)} — ${esc(i.sector)}</option>`).join("");
  if (prevSel && incs.some((i) => i.incident_id === prevSel)) sel.value = prevSel;

  const opRepCount = document.getElementById("op-reports-count");
  if (opRepCount) opRepCount.textContent = opReports.length;
  const opRepFeed = document.getElementById("op-reports-feed");
  if (opRepFeed) {
    opRepFeed.innerHTML = opReports.map((r) => {
      const badgeCls = r.status.includes("Confirmado") || r.status.includes("Validado")
        ? "b-green"
        : r.status.includes("Descartado")
        ? "b-blue"
        : "b-amber";
      const isReviewed = r.status.includes("Confirmado") || r.status.includes("Descartado");
      return `
        <div class="feed-item">
          <div class="feed-item-top">
            <strong>${esc(r.sector)}</strong>
            <span class="badge ${badgeCls}">${esc(r.status)}</span>
          </div>
          <div style="font-size:12.5px;">${esc(r.description)}</div>
          <div class="small-muted" style="margin-top:4px;">${esc(r.report_id)} · ${esc(r.anon_citizen_hash)} · GPS ${Number(r.lat).toFixed(4)}, ${Number(r.lng).toFixed(4)}</div>
          <div style="display:flex; gap:6px; margin-top:8px; flex-wrap:wrap;">
            ${!isReviewed ? `
              <button class="btn btn-success btn-sm" onclick="opReviewCitizenReport('${esc(r.report_id)}','Confirmar')">✅ Confirmar</button>
              <button class="btn btn-secondary btn-sm" onclick="opReviewCitizenReport('${esc(r.report_id)}','Descartar')">❌ Descartar</button>
            ` : ""}
            <button class="btn btn-secondary btn-sm" onclick="opFocusLocation(${Number(r.lat)}, ${Number(r.lng)})">📍 Ver en mapa</button>
          </div>
        </div>
      `;
    }).join("") || `<div class="small-muted">Sin reportes ciudadanos aún.</div>`;
  }

  document.getElementById("op-alerts-feed").innerHTML = (appState.mass_alerts || []).map((a) => `
    <div class="feed-item">
      <div class="feed-item-top"><strong>${esc(a.alert_id)}</strong><span class="badge b-red">${Math.round(a.delivery_ratio * 100)}% entrega</span></div>
      <div style="font-size:12.5px;">${esc(a.sector)} · ${a.delivered_citizens}/${a.target_citizens} ciudadanos</div>
      <div class="small-muted">${esc(a.gateway_used)} (${a.latency_seconds}s)</div>
    </div>
  `).join("");
}

function opFocusLocation(lat, lng) {
  if (opMap) opMap.setView([lat, lng], 14);
}
async function opReviewCitizenReport(report_id, action) {
  const { status, data } = await api("/api/crowdsourcing/review", {
    method: "POST",
    body: JSON.stringify({ report_id, action }),
  });
  toast(data.message || data.error, status === 200 ? "ok" : "err");
  await refreshState();
}
async function opSetStatus(incident_id, statusVal) {
  const { status, data } = await api("/api/incidents/update-status", { method: "POST", body: JSON.stringify({ incident_id, status: statusVal }) });
  toast(data.message || data.error, status === 200 ? "ok" : "err");
  await refreshState();
}
async function opSimulatePTZ() {
  const { status, data } = await api("/api/ai/ptz-detect", {
    method: "POST", body: JSON.stringify({ camera_id: "PTZ-07", sector: "Quebrada Escobares, Quilpué", lat: -33.068, lng: -71.375, confidence: 0.91 }),
  });
  toast(data.message || data.error, status === 200 ? "ok" : "err");
  await refreshState();
}
async function opSyncSatellite(timeoutFlag) {
  const { status, data } = await api("/api/satellite/sync", { method: "POST", body: JSON.stringify({ simulate_timeout: timeoutFlag }) });
  toast(data.message || data.error, status === 200 ? "ok" : "err");
  await refreshState();
}
async function opDispatchAlert() {
  const incident_id = document.getElementById("op-alert-incident").value;
  const custom_message = document.getElementById("op-alert-msg").value;
  const pin = document.getElementById("op-alert-pin").value;
  const { status, data } = await api("/api/alerts/dispatch", {
    method: "POST", body: JSON.stringify({ incident_id, pin, clicks_used: 3, custom_message }),
  });
  toast(data.message || data.error, status === 200 ? "ok" : "err");
  await refreshState();
}
async function opExportGeoJson() {
  const { status, data } = await api("/api/gis/export");
  if (status === 200) {
    const blob = new Blob([JSON.stringify(data.geojson, null, 2)], { type: "application/geo+json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "firesafe_incidentes_ogc.geojson";
    a.click();
    toast("GeoJSON OGC exportado.", "ok");
  }
}

// ===== 3. VISTA COORDINADOR TÁCTICO (MAPA REAL + POLÍGONOS DE PROPAGACIÓN + PLAN TÁCTICO) =====
let tacNeedsFitBounds = false;

function geoRingToLatLngs(geojsonFeature) {
  const ring = geojsonFeature?.geometry?.coordinates?.[0] || [];
  return ring.map((pt) => [pt[1], pt[0]]);
}

function renderTacticalView() {
  const incs = appState.incidents || [];
  const sel = document.getElementById("tac-incident");
  const prev = sel.value;
  sel.innerHTML = incs.map((i) => `<option value="${esc(i.incident_id)}">${esc(i.incident_id)} — ${esc(i.sector)} (${esc(i.status)})</option>`).join("");
  if (prev && incs.some((i) => i.incident_id === prev)) sel.value = prev;

  if (!sel.dataset.boundChange) {
    sel.dataset.boundChange = "1";
    sel.addEventListener("change", () => {
      const chosen = (appState?.incidents || []).find((i) => i.incident_id === sel.value);
      if (chosen && tacMap) {
        tacMap.setView([chosen.lat, chosen.lng], 12);
      }
    });
  }

  if (typeof L !== "undefined") {
    if (!tacMap) {
      const firstInc = incs[0] || { lat: -33.175, lng: -71.532 };
      tacMap = L.map("tac-map").setView([firstInc.lat, firstInc.lng], 11);
      createTileLayer().addTo(tacMap);
      tacLayer = L.layerGroup().addTo(tacMap);
    }
    setTimeout(() => tacMap.invalidateSize(), 120);
    tacLayer.clearLayers();

    if (lastSimData && lastSimData.projection) {
      const p = lastSimData.projection;
      const latLngs4h = geoRingToLatLngs(p.cone_4h_geojson);
      const latLngs2h = geoRingToLatLngs(p.cone_2h_geojson);

      let poly4hLayer = null;
      if (latLngs4h.length >= 3) {
        poly4hLayer = L.polygon(latLngs4h, {
          color: "#f59e0b",
          fillColor: "#f59e0b",
          fillOpacity: 0.28,
          weight: 2.5,
          dashArray: "6 4",
        })
          .bindPopup(`<strong>🔥 Polígono de Propagación 4h</strong><br/>Área estimada: <strong>${p.area_4h_ha} ha</strong><br/>Avance frente: ${p.distance_4h_km} km<br/>Viento: ${esc(lastSimData.inputs.wind_dir)} (${lastSimData.inputs.wind_kmh} km/h)`)
          .addTo(tacLayer);
      }

      if (latLngs2h.length >= 3) {
        L.polygon(latLngs2h, {
          color: "#ef4444",
          fillColor: "#f97316",
          fillOpacity: 0.45,
          weight: 3,
        })
          .bindPopup(`<strong>🔥 Polígono de Propagación 2h (Zona Crítica)</strong><br/>Área estimada: <strong>${p.area_2h_ha} ha</strong><br/>Avance frente: ${p.distance_2h_km} km`)
          .addTo(tacLayer);
      }

      // Línea de cortafuego sugerida perpendicular al avance
      if (Array.isArray(p.firebreak_line) && p.firebreak_line.length >= 2) {
        const fbLatLngs = p.firebreak_line.map((pt) => [pt[1], pt[0]]);
        L.polyline(fbLatLngs, {
          color: "#38bdf8", weight: 4, dashArray: "8 6", opacity: 0.95,
        })
          .bindPopup(`<strong>🛡️ Línea de Cortafuego Sugerida</strong><br/>Frente 2h (~${p.distance_2h_km} km)`)
          .addTo(tacLayer);
      }

      // Vector de dirección del viento desde el foco hacia el frente de 4h
      if (Array.isArray(p.wind_vector) && p.wind_vector.length === 2) {
        const startLL = [p.wind_vector[0][1], p.wind_vector[0][0]];
        const endLL = [p.wind_vector[1][1], p.wind_vector[1][0]];
        L.polyline([startLL, endLL], {
          color: "#fde68a", weight: 2.5, dashArray: "4 6", opacity: 0.95,
        }).addTo(tacLayer);

        L.marker(endLL, {
          icon: L.divIcon({
            className: "custom-pin-wrap",
            html: `<div class="tac-wind-label">🌬️ ${esc(lastSimData.inputs.wind_dir)} · ${lastSimData.inputs.wind_kmh} km/h (${p.area_4h_ha} ha)</div>`,
            iconSize: [0, 0],
            iconAnchor: [0, 0],
          }),
          interactive: false,
        }).addTo(tacLayer);
      }

      if (tacNeedsFitBounds && poly4hLayer) {
        tacNeedsFitBounds = false;
        const bounds = poly4hLayer.getBounds();
        setTimeout(() => {
          tacMap.invalidateSize();
          tacMap.fitBounds(bounds, { padding: [40, 40] });
        }, 160);
      }
    }

    (appState.citizen_reports || []).forEach((rep) => {
      L.circleMarker([rep.lat, rep.lng], {
        radius: 6, color: "#0b1220", fillColor: "#a855f7", fillOpacity: 0.9, weight: 1.5,
      })
        .bindPopup(`<strong>📢 Reporte Vecinal</strong><br/>${esc(rep.sector)}<br/>${esc(rep.description)}`)
        .addTo(tacLayer);
    });
    incs.forEach((inc) => {
      L.circleMarker([inc.lat, inc.lng], {
        radius: 9, color: "#ffffff", fillColor: "#ef4444", fillOpacity: 0.95, weight: 2.5,
      })
        .bindPopup(`<strong>🔥 ${esc(inc.incident_id)}</strong><br/>${esc(inc.sector)}<br/>Estado: ${esc(inc.status)}`)
        .addTo(tacLayer);
    });
  }
}

function renderTacticalPlanCard(data) {
  const p = data.projection;
  const metaEl = document.getElementById("tac-plan-meta");
  if (metaEl) metaEl.textContent = `${data.incident_id} · ${data.sector}`;

  const summaryEl = document.getElementById("tac-sim-summary");
  if (summaryEl) {
    summaryEl.classList.remove("hidden");
    summaryEl.innerHTML = `
      <div class="tac-stat"><div class="ts-label">Velocidad avance</div><div class="ts-val" style="color:#fca5a5;">${p.spread_speed_kmh} km/h</div></div>
      <div class="tac-stat"><div class="ts-label">Área est. (2h)</div><div class="ts-val" style="color:#fdba74;">${p.area_2h_ha} ha</div></div>
      <div class="tac-stat"><div class="ts-label">Área est. (4h)</div><div class="ts-val" style="color:#fcd34d;">${p.area_4h_ha} ha</div></div>
      <div class="tac-stat"><div class="ts-label">Población en riesgo</div><div class="ts-val" style="color:#7dd3fc;">${p.population_at_risk} pers.</div></div>
    `;
  }

  const warnings = [data.data_warning, data.tactical_caution].filter(Boolean).map((w) => `
    <div class="feed-item" style="border-color: rgba(245,158,11,0.5); background: rgba(245,158,11,0.08);">
      <div style="font-size:12.5px; color:#fcd34d;">⚠️ ${esc(w)}</div>
    </div>
  `).join("");

  document.getElementById("tac-actions-list").innerHTML = warnings + data.tactical_actions.map((a) => `
    <div class="feed-item">
      <div class="feed-item-top"><strong>#${a.priority} ${esc(a.category)}</strong><span class="badge ${a.priority === 1 ? "b-red" : "b-amber"}">Prioridad ${a.priority}</span></div>
      <div style="font-size:13.5px; font-weight:700; margin-top:2px;">${esc(a.title)}</div>
      <div class="small-muted" style="margin-top:4px;">${esc(a.detail)}</div>
    </div>
  `).join("");
}

async function tacRunSimulation() {
  const payload = {
    incident_id: document.getElementById("tac-incident").value,
    wind_kmh: Number(document.getElementById("tac-wind").value),
    wind_dir: document.getElementById("tac-dir").value,
    slope_deg: Number(document.getElementById("tac-slope").value),
    fuel_moisture: Number(document.getElementById("tac-moist").value),
  };
  const { status, data } = await api("/api/tactical/simulate", { method: "POST", body: JSON.stringify(payload) });
  if (status === 200 && data.ok) {
    lastSimData = data;
    tacNeedsFitBounds = true;
    document.getElementById("tac-speed-badge").textContent = `${data.projection.spread_speed_kmh} km/h · Viento ${data.inputs.wind_dir} · 4h: ${data.projection.area_4h_ha} ha`;
    renderTacticalPlanCard(data);
    renderTacticalView();
    toast(`Simulación completada en ${data.render_latency_ms} ms. Polígonos 2h/4h y Plan Táctico actualizados.`, "ok");
  } else {
    toast(data.error || "Error en simulación", "err");
  }
}

async function tacSetStatus(newStatus) {
  const incident_id = document.getElementById("tac-incident").value;
  const { status, data } = await api("/api/incidents/update-status", { method: "POST", body: JSON.stringify({ incident_id, status: newStatus }) });
  toast(data.message || data.error, status === 200 ? "ok" : "err");
  await refreshState();
}

// ===== 4. VISTA ADMINISTRADOR NOC =====
function renderAdminView() {
  const m = appState.metrics;
  document.getElementById("adm-kpis").innerHTML = `
    <div class="kpi-card"><div class="kpi-label">Disponibilidad SLA</div><div class="kpi-val" style="color:#6ee7b7">${m.sla_availability_pct}%</div></div>
    <div class="kpi-card"><div class="kpi-label">Cobertura Territorial</div><div class="kpi-val" style="color:#7dd3fc">${m.effective_territorial_coverage_pct}%</div></div>
    <div class="kpi-card"><div class="kpi-label">Nodos en Failover</div><div class="kpi-val" style="color:#fcd34d">${m.failover_iot_nodes}</div></div>
    <div class="kpi-card"><div class="kpi-label">Tickets Abiertos</div><div class="kpi-val">${(appState.maintenance_tickets || []).filter((t) => t.status !== "Resuelto").length}</div></div>
  `;

  document.getElementById("adm-nodes-tbody").innerHTML = (appState.iot_nodes || []).map((n) => `
    <tr>
      <td><strong>${esc(n.node_id)}</strong></td>
      <td>${esc(n.sector)}</td>
      <td>${n.temperature_c}°C</td>
      <td><span class="badge ${n.status === "Activo" ? "b-green" : "b-amber"}">${esc(n.status)}</span><div class="small-muted">${esc(n.failover_source)}</div></td>
      <td>
        ${n.status === "Activo"
          ? `<button class="btn btn-secondary btn-sm" onclick="admFailover('${esc(n.node_id)}')">Simular Caída</button>`
          : `<button class="btn btn-success btn-sm" onclick="admRestore('${esc(n.node_id)}')">Restaurar</button>`}
      </td>
    </tr>
  `).join("");

  document.getElementById("adm-tickets-list").innerHTML = (appState.maintenance_tickets || []).map((t) => `
    <div class="feed-item">
      <div class="feed-item-top"><strong>${esc(t.ticket_id)} (${esc(t.node_id)})</strong><span class="badge ${t.status === "Resuelto" ? "b-green" : "b-amber"}">${esc(t.status)}</span></div>
      <div style="font-size:12.5px;">${esc(t.issue)}</div>
      <div class="small-muted">${esc(t.failover_action)}</div>
    </div>
  `).join("") || `<div class="small-muted">Sin tickets de mantenimiento registrados.</div>`;

  document.getElementById("adm-audit-list").innerHTML = (appState.audit_logs || []).map((l) => `
    <div class="feed-item">
      <div class="feed-item-top"><strong>${esc(l.action)}</strong><span class="small-muted">${esc(l.actor_role)}</span></div>
      <div style="font-size:12.5px;">${esc(l.details)}</div>
      <div class="small-muted" style="font-family:monospace;">SHA-256: ${esc(l.entry_hash.slice(0, 24))}...</div>
    </div>
  `).join("");
}

async function admFailover(node_id) {
  const { status, data } = await api("/api/admin/node-failover", { method: "POST", body: JSON.stringify({ node_id }) });
  toast(data.message || data.error, status === 200 ? "warn" : "err");
  await refreshState();
}
async function admRestore(node_id) {
  const { status, data } = await api("/api/admin/node-restore", { method: "POST", body: JSON.stringify({ node_id }) });
  toast(`Nodo ${node_id} restaurado.`, status === 200 ? "ok" : "err");
  await refreshState();
}
async function admSendTelemetry() {
  const { status, data } = await api("/api/iot/telemetry", {
    method: "POST", body: JSON.stringify({ node_id: "IOT-MEL-03", temperature_c: 56.4, humidity_pct: 12.0, gas_ppm: 430.0 }),
  });
  toast(data.message || data.error, status === 200 ? "ok" : "err");
  await refreshState();
}
async function admVerifyAudit() {
  const { status, data } = await api("/api/admin/audit-verify");
  const el = document.getElementById("adm-audit-verify-msg");
  el.style.color = data.chain_valid ? "#6ee7b7" : "#fca5a5";
  el.textContent = data.message || data.error;
  toast(data.message || data.error, data.chain_valid ? "ok" : "err");
}
