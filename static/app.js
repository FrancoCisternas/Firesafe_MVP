/* FireSafe MVP v2.0 - Controlador Multi-Perfil RBAC + Mapa GIS Interactivo (Leaflet + Vectorial Offline) */

let sessionToken = null;
let currentUser = null;
let appState = null;
let currentMapSector = "centro";
let activeSimProjection = null;
let dispatchClicks = 0;

let selectedCoords = { lat: -33.1750, lng: -71.5320 };
let leafletMap = null;
let leafletLayerGroup = null;
let leafletBaseLayers = {};
let activeBaseLayer = null;
let selectedPinMarker = null;

const DEMO_ACCOUNTS = {
  cmendoza: {
    username: "cmendoza",
    email: "carlos.mendoza@senapred.cl",
    password: "Operador2026!",
    role: "operador_central",
    badgeClass: "role-operador",
    badgeText: "OPERADOR DE CENTRAL",
    bannerTitle: "Sala Central de Monitoreo y Alerta Temprana (SENAPRED / CONAF)",
    bannerSubtitle: "Correlación multi-sensor en tiempo real, validación de cámaras PTZ + IA, satélite NASA y despacho masivo SAE (<= 3 clics).",
    defaultSector: "centro",
    layers: { iot: true, incidents: true, sat: true, crowd: true, cones: true, alerts: true },
    bottomPanels: { incidents: true, reports: true, audit: false },
  },
  msilva: {
    username: "msilva",
    email: "mauricio.silva@conaf.cl",
    password: "Tactico2026!",
    role: "coordinador_tactico",
    badgeClass: "role-tactico",
    badgeText: "COORDINADOR TÁCTICO EN TERRENO",
    bannerTitle: "Puesto de Mando Táctico de Brigadas Forestales (CONAF)",
    bannerSubtitle: "Modelamiento predictivo de propagación a 2h y 4h, maniobras de contención priorizadas por vidas humanas y despliegue de recursos.",
    defaultSector: "centro",
    layers: { iot: true, incidents: true, sat: false, crowd: true, cones: true, alerts: true },
    bottomPanels: { incidents: true, reports: true, audit: false },
  },
  raraya: {
    username: "raraya",
    email: "roberto.araya@vecinos.cl",
    password: "Ciudadano2026!",
    role: "ciudadano",
    badgeClass: "role-ciudadano",
    badgeText: "PORTAL CIUDADANO / RESIDENTE",
    bannerTitle: "Red Comunitaria de Prevención y Alerta Temprana (Ley N° 19.628)",
    bannerSubtitle: "Visualiza zonas de evacuación oficiales, reporta columnas de humo con identidad anonimizada y sincroniza reportes sin señal (Offline-First).",
    defaultSector: "melipilla",
    layers: { iot: false, incidents: true, sat: false, crowd: true, cones: false, alerts: true },
    bottomPanels: { incidents: false, reports: true, audit: false },
  },
  vrios: {
    username: "vrios",
    email: "valentina.rios@senapred.cl",
    password: "Admin2026!",
    role: "administrador",
    badgeClass: "role-admin",
    badgeText: "ADMINISTRADOR DE SISTEMA / NOC",
    bannerTitle: "Centro de Operaciones de Red (NOC), Salud IoT y Auditoría Criptográfica",
    bannerSubtitle: "Supervisión de telemetría MQTT, conmutación automática satelital (SLA >= 99.9%), mantenimiento preventivo y bitácora SHA-256.",
    defaultSector: "centro",
    layers: { iot: true, incidents: true, sat: true, crowd: false, cones: false, alerts: false },
    bottomPanels: { incidents: true, reports: false, audit: true },
  },
};

const SECTOR_VIEWS = {
  centro: { lat: -33.1450, lng: -71.4300, zoom: 11, label: "Valparaíso / Peñuelas" },
  melipilla: { lat: -33.6345, lng: -71.1830, zoom: 13, label: "Melipilla / Olmué" },
  sur: { lat: -37.1850, lng: -72.9420, zoom: 12, label: "Santa Juana / Biobío" },
};

function showToast(msg, type = "success") {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = `toast ${type}`;
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => el.classList.add("hidden"), 5200);
}

function playEmergencyTone() {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sawtooth";
    osc.frequency.setValueAtTime(660, ctx.currentTime);
    osc.frequency.linearRampToValueAtTime(880, ctx.currentTime + 0.25);
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.5);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.5);
  } catch (e) {}
}

async function apiCall(url, method = "GET", body = null) {
  const headers = { "Content-Type": "application/json" };
  if (sessionToken) headers["Authorization"] = `Bearer ${sessionToken}`;
  const opts = { method, headers };
  if (body) opts.body = JSON.stringify(body);
  const res = await fetch(url, opts);
  const data = await res.json();
  return { status: res.status, data };
}

/* =========================================================================
   1. AUTENTICACIÓN MFA Y TRANSICIÓN A VISTA DE PERFIL
   ========================================================================= */

function selectLoginAccount(userKey) {
  const acc = DEMO_ACCOUNTS[userKey];
  if (!acc) return;
  document.querySelectorAll(".cred-card").forEach((c) => {
    c.classList.toggle("active", c.dataset.user === userKey);
  });
  document.getElementById("login-email").value = acc.username;
  document.getElementById("login-password").value = acc.password;
  document.getElementById("login-totp").value = "";
  fetchTotpHint();
}

async function fetchTotpHint() {
  const identifier = document.getElementById("login-email").value.trim();
  if (!identifier) return null;
  const { data } = await apiCall(`/api/auth/totp-hint?email=${encodeURIComponent(identifier)}`);
  if (data.ok) {
    document.getElementById("login-totp").value = data.totp_code;
    return data.totp_code;
  }
  return null;
}

async function quickLogin(userKey) {
  const acc = DEMO_ACCOUNTS[userKey];
  if (!acc) return;
  document.getElementById("login-email").value = acc.username;
  document.getElementById("login-password").value = acc.password;
  const code = await fetchTotpHint();
  if (code) {
    await loginWithMfa();
  }
}

async function loginWithMfa() {
  const email = document.getElementById("login-email").value.trim();
  const password = document.getElementById("login-password").value;
  const totp_code = document.getElementById("login-totp").value.trim();

  const { status, data } = await apiCall("/api/auth/login", "POST", { email, password, totp_code });
  const fb = document.getElementById("auth-feedback");
  fb.classList.remove("hidden", "ok", "err");

  if (status === 200 && data.ok) {
    sessionToken = data.token;
    currentUser = data.user;
    fb.classList.add("ok");
    fb.textContent = `Acceso autorizado (${data.auth_latency_ms} ms) | ${currentUser.full_name} (${currentUser.role})`;

    // Cambiar de pantalla de Login a Workspace personalizado del rol
    document.getElementById("login-screen").classList.add("hidden");
    document.getElementById("app-workspace").classList.remove("hidden");

    const topPill = document.getElementById("topbar-user-pill");
    topPill.classList.remove("hidden");
    document.getElementById("topbar-user-label").textContent = `${currentUser.full_name} (@${currentUser.username})`;

    applyRoleWorkspaceView(currentUser);
    await refreshDashboardState();

    // Asegurar que Leaflet recalcule su tamaño tras mostrar el contenedor
    setTimeout(() => {
      if (leafletMap) {
        leafletMap.invalidateSize();
      }
      const profileCfg = DEMO_ACCOUNTS[currentUser.username] || Object.values(DEMO_ACCOUNTS).find((a) => a.role === currentUser.role);
      if (profileCfg) {
        flyToSector(profileCfg.defaultSector);
      }
    }, 80);

    showToast(`Sesión iniciada como ${currentUser.full_name} (${currentUser.role})`, "success");
  } else {
    fb.classList.add("err");
    fb.textContent = data.error || "Error de autenticación MFA";
    showToast(data.error || "Fallo de autenticación MFA", "error");
  }
}

function logoutUser() {
  sessionToken = null;
  currentUser = null;
  document.getElementById("app-workspace").classList.add("hidden");
  document.getElementById("login-screen").classList.remove("hidden");
  document.getElementById("topbar-user-pill").classList.add("hidden");
  document.getElementById("auth-feedback").classList.add("hidden");
  closePtzOverlay();
  fetchTotpHint();
}

async function simulateInvalidMfa() {
  document.getElementById("login-totp").value = "000000";
  await loginWithMfa();
}

async function unlockCurrentUser() {
  const email = document.getElementById("login-email").value.trim();
  await apiCall("/api/auth/reset-lockout", "POST", { email });
  showToast(`Bloqueo MFA restablecido para ${email}`, "success");
  await fetchTotpHint();
}

async function testUnauthorizedRbac() {
  const { status, data } = await apiCall("/api/alerts/dispatch", "POST", {
    incident_id: "INC-2026-001",
    pin: "2026",
    clicks_used: 3,
  });
  if (status === 403 || status === 401) {
    showToast(`RBAC Verificado (HTTP ${status}): ${data.error}`, "error");
    await refreshDashboardState();
  } else {
    showToast("El perfil actual posee permisos de despacho.", "success");
  }
}

function applyRoleWorkspaceView(user) {
  const cfg = DEMO_ACCOUNTS[user.username] || Object.values(DEMO_ACCOUNTS).find((a) => a.role === user.role) || DEMO_ACCOUNTS.cmendoza;

  // 1. Banner contextual superior
  const tagEl = document.getElementById("role-banner-tag");
  tagEl.className = `role-tag ${cfg.badgeClass}`;
  tagEl.textContent = cfg.badgeText;
  document.getElementById("role-banner-org").textContent = `${user.organization} • ${user.location_desc}`;
  document.getElementById("role-banner-title").textContent = cfg.bannerTitle;
  document.getElementById("role-banner-subtitle").textContent = cfg.bannerSubtitle;

  // 2. Mostrar ÚNICAMENTE la vista derecha correspondiente al rol logueado
  document.querySelectorAll(".role-view").forEach((v) => v.classList.add("hidden"));
  const activeRoleView = document.getElementById(`view-${user.role}`);
  if (activeRoleView) {
    activeRoleView.classList.remove("hidden");
  }

  // 3. Configurar capas GIS por defecto según el perfil
  Object.entries(cfg.layers).forEach(([layerKey, enabled]) => {
    const chk = document.getElementById(`layer-${layerKey}`);
    if (chk) chk.checked = enabled;
  });

  // 4. Mostrar u ocultar paneles inferiores según relevancia del perfil
  document.getElementById("panel-bottom-incidents").classList.toggle("hidden", !cfg.bottomPanels.incidents);
  document.getElementById("panel-bottom-reports").classList.toggle("hidden", !cfg.bottomPanels.reports);
  document.getElementById("panel-bottom-audit").classList.toggle("hidden", !cfg.bottomPanels.audit);

  // 5. Personalizar textos del mapa para ciudadano vs operadores
  if (user.role === "ciudadano") {
    document.getElementById("map-panel-title").innerHTML = 'Mapa Comunitario de Riesgo y Alertas <span class="tag-hu">Haz clic para marcar humo</span>';
    document.getElementById("map-panel-hint").textContent = "Haz clic en el punto del mapa donde ves humo o fuego para adjuntar automáticamente las coordenadas GPS a tu reporte.";
    document.getElementById("citizen-anon-preview").textContent = `ANON-${user.username.toUpperCase()}9F82C41A`;
  } else {
    document.getElementById("map-panel-title").innerHTML = 'Visor Cartográfico Interactivo (OGC / WGS84) <span class="tag-hu">Zoom &bull; Pan &bull; Clic</span>';
    document.getElementById("map-panel-hint").textContent = "Haz clic en cualquier marcador para inspeccionar telemetría, o haz clic en el mapa para fijar coordenadas.";
  }
}

/* =========================================================================
   2. MOTOR DE MAPA INTERACTIVO (LEAFLET CON 3 CAPAS BASE + FALLBACK SVG)
   ========================================================================= */

function initInteractiveMap() {
  const mapDiv = document.getElementById("leaflet-map");
  const svgFallback = document.getElementById("fallback-svg-map");
  const badge = document.getElementById("map-engine-badge");

  if (typeof L !== "undefined" && mapDiv) {
    try {
      leafletMap = L.map("leaflet-map", {
        center: [-33.1450, -71.4300],
        zoom: 11,
        zoomControl: true,
      });

      leafletBaseLayers = {
        topo: L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
          maxZoom: 18,
          attribution: "&copy; OpenStreetMap contributors | FireSafe GIS",
        }),
        satellite: L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", {
          maxZoom: 18,
          attribution: "&copy; Esri World Imagery | FireSafe GIS",
        }),
        dark: L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
          maxZoom: 18,
          attribution: "&copy; CartoDB | FireSafe GIS",
        }),
      };

      activeBaseLayer = leafletBaseLayers.topo;
      activeBaseLayer.addTo(leafletMap);
      leafletLayerGroup = L.layerGroup().addTo(leafletMap);

      leafletMap.on("click", (e) => {
        setSelectedCoordinates(e.latlng.lat, e.latlng.lng, true);
      });

      badge.textContent = "GIS Interactivo (Zoom/Pan/Capas)";
      return;
    } catch (err) {
      console.warn("Leaflet fallback activado:", err);
    }
  }

  // Fallback vectorial interactivo offline si no hay acceso a CDN de tiles
  mapDiv.classList.add("hidden");
  svgFallback.classList.remove("hidden");
  badge.textContent = "GIS Vectorial Offline Interactivo";

  svgFallback.addEventListener("click", (evt) => {
    const rect = svgFallback.getBoundingClientRect();
    const px = ((evt.clientX - rect.left) / rect.width) * 760;
    const py = ((evt.clientY - rect.top) / rect.height) * 440;
    const coords = unprojectFallbackSvg(px, py);
    setSelectedCoordinates(coords.lat, coords.lng, true);
  });
}

function changeBaseMap(styleKey) {
  if (!leafletMap || !leafletBaseLayers[styleKey]) return;
  if (activeBaseLayer) leafletMap.removeLayer(activeBaseLayer);
  activeBaseLayer = leafletBaseLayers[styleKey];
  activeBaseLayer.addTo(leafletMap);
}

function flyToSector(sectorKey) {
  currentMapSector = sectorKey;
  ["centro", "melipilla", "sur"].forEach((k) => {
    const btn = document.getElementById(`btn-region-${k}`);
    if (btn) {
      btn.className = k === sectorKey ? "btn btn-sm btn-secondary active" : "btn btn-sm btn-ghost";
    }
  });

  const view = SECTOR_VIEWS[sectorKey] || SECTOR_VIEWS.centro;
  if (leafletMap) {
    leafletMap.flyTo([view.lat, view.lng], view.zoom, { duration: 0.7 });
  }
  renderGisMap();
}

function setSelectedCoordinates(lat, lng, notify = false) {
  selectedCoords = { lat: Number(lat.toFixed(5)), lng: Number(lng.toFixed(5)) };
  document.getElementById("clicked-coords-display").textContent =
    `Coordenadas seleccionadas: ${selectedCoords.lat}, ${selectedCoords.lng}`;

  if (leafletMap) {
    if (selectedPinMarker) {
      selectedPinMarker.setLatLng([selectedCoords.lat, selectedCoords.lng]);
    } else {
      selectedPinMarker = L.circleMarker([selectedCoords.lat, selectedCoords.lng], {
        radius: 8,
        color: "#ffffff",
        weight: 2,
        fillColor: "#3b82f6",
        fillOpacity: 0.95,
      }).addTo(leafletMap);
    }
    selectedPinMarker.bindPopup(`<strong>Punto Seleccionado</strong><br/>Lat: ${selectedCoords.lat}<br/>Lng: ${selectedCoords.lng}`);
  } else {
    renderFallbackSvgMap();
  }

  if (notify) {
    showToast(`Punto fijado en mapa: ${selectedCoords.lat}, ${selectedCoords.lng}`, "success");
  }
}

function renderGisMap() {
  if (!appState) return;
  if (leafletMap && leafletLayerGroup) {
    renderLeafletLayers();
  } else {
    renderFallbackSvgMap();
  }
}

function renderLeafletLayers() {
  leafletLayerGroup.clearLayers();

  const showIot = document.getElementById("layer-iot").checked;
  const showInc = document.getElementById("layer-incidents").checked;
  const showSat = document.getElementById("layer-sat").checked;
  const showCrowd = document.getElementById("layer-crowd").checked;
  const showCones = document.getElementById("layer-cones").checked;
  const showAlerts = document.getElementById("layer-alerts").checked;

  // 1. Polígonos de Evacuación Masiva SAE
  if (showAlerts) {
    appState.mass_alerts.forEach((a) => {
      try {
        const poly = JSON.parse(a.polygon_geojson);
        const latLngs = poly.geometry.coordinates[0].map(([lng, lat]) => [lat, lng]);
        L.polygon(latLngs, {
          color: "#ef4444",
          weight: 2,
          dashArray: "6,4",
          fillColor: "#ef4444",
          fillOpacity: 0.16,
        })
          .bindPopup(`<strong>Alerta Evacuación ${a.alert_id}</strong><br/>${a.sector}<br/>${a.message}`)
          .addTo(leafletLayerGroup);
      } catch (e) {}
    });
  }

  // 2. Conos Predictivos de Propagación (2h y 4h)
  if (showCones && activeSimProjection) {
    [
      { cone: activeSimProjection.cone_4h_geojson, color: "#f59e0b", fillOpacity: 0.22, label: "Proyección 4 Horas" },
      { cone: activeSimProjection.cone_2h_geojson, color: "#ef4444", fillOpacity: 0.36, label: "Proyección 2 Horas" },
    ].forEach(({ cone, color, fillOpacity, label }) => {
      const latLngs = cone.geometry.coordinates[0].map(([lng, lat]) => [lat, lng]);
      L.polygon(latLngs, {
        color,
        weight: 2,
        fillColor: color,
        fillOpacity,
      })
        .bindPopup(`<strong>${label}</strong><br/>Área estimada: ${cone.properties.area_ha} ha<br/>Velocidad: ${cone.properties.speed_kmh} km/h`)
        .addTo(leafletLayerGroup);
    });
  }

  // 3. Anomalías Térmicas Satelitales NASA MODIS / VIIRS
  if (showSat) {
    appState.satellite_cache.forEach((s) => {
      L.rectangle(
        [
          [s.lat - 0.008, s.lng - 0.01],
          [s.lat + 0.008, s.lng + 0.01],
        ],
        { color: "#e879f9", weight: 2, fillColor: "#e879f9", fillOpacity: 0.25 }
      )
        .bindPopup(`<strong>${s.source_name}</strong><br/>Sector: ${s.sector}<br/>Brillo: ${s.brightness_k} K (${s.confidence})`)
        .addTo(leafletLayerGroup);
    });
  }

  // 4. Sensores IoT LoRaWAN / MQTT
  if (showIot) {
    appState.iot_nodes.forEach((n) => {
      let color = "#10b981";
      if (n.status !== "Activo") color = "#f59e0b";
      else if (n.risk_level === "Riesgo Severo") color = "#ef4444";
      else if (n.risk_level === "Alerta Preventiva") color = "#f97316";

      L.circleMarker([n.lat, n.lng], {
        radius: 9,
        color: "#ffffff",
        weight: 2,
        fillColor: color,
        fillOpacity: 0.95,
      })
        .bindPopup(
          `<strong>Sensor ${n.node_id} (${n.name})</strong><br/>` +
            `Sector: ${n.sector}<br/>` +
            `Temp: <strong>${n.temperature_c} °C</strong> | Hum: ${n.humidity_pct}% | Gas: ${n.gas_ppm} ppm<br/>` +
            `Estado: <strong>${n.status}</strong> (${n.risk_level})<br/>` +
            `Enlace: ${n.failover_source}`
        )
        .addTo(leafletLayerGroup);
    });
  }

  // 5. Reportes Ciudadanos (Crowdsourcing Anonimizado)
  if (showCrowd) {
    appState.citizen_reports.forEach((r) => {
      const col = r.status === "Validado por la comunidad" ? "#38bdf8" : "#94a3b8";
      L.circleMarker([r.lat, r.lng], {
        radius: 7,
        color: "#0f172a",
        weight: 2,
        fillColor: col,
        fillOpacity: 0.9,
      })
        .bindPopup(`<strong>Reporte ${r.report_id}</strong> (${r.anon_citizen_hash})<br/>Estado: <strong>${r.status}</strong><br/>${r.description}`)
        .addTo(leafletLayerGroup);
    });
  }

  // 6. Focos Activos y Detecciones PTZ + IA
  if (showInc) {
    appState.incidents.forEach((inc) => {
      const isCrit = inc.severity === "Crítico" || inc.status === "Validado por la comunidad";
      const col = isCrit ? "#f97316" : "#facc15";
      L.circle([inc.lat, inc.lng], {
        radius: isCrit ? 1400 : 750,
        color: col,
        weight: 2,
        fillColor: col,
        fillOpacity: 0.25,
      })
        .bindPopup(
          `<strong>${inc.incident_id}: ${inc.title}</strong><br/>` +
            `Sector: ${inc.sector}<br/>` +
            `Estado: <strong>${inc.status}</strong> | Fuente: ${inc.source}<br/>` +
            `Población expuesta: ${inc.estimated_population} hab.`
        )
        .addTo(leafletLayerGroup);
    });
  }
}

/* Fallback Vectorial Interactivo (si no hay conexión a Internet para tiles) */
function projectFallbackSvg(lat, lng) {
  if (currentMapSector === "sur") {
    const x = ((lng - -73.15) / (-72.70 - -73.15)) * 680 + 40;
    const y = ((-37.00 - lat) / (-37.00 - -37.35)) * 370 + 35;
    return { x, y, visible: lat < -36.0 };
  }
  const x = ((lng - -71.68) / (-70.95 - -71.68)) * 680 + 40;
  const y = ((-32.85 - lat) / (-32.85 - -33.75)) * 370 + 35;
  return { x, y, visible: lat >= -34.2 && lat <= -32.4 };
}

function unprojectFallbackSvg(px, py) {
  if (currentMapSector === "sur") {
    const lng = -73.15 + ((px - 40) / 680) * (-72.70 - -73.15);
    const lat = -37.00 - ((py - 35) / 370) * (-37.00 - -37.35);
    return { lat, lng };
  }
  const lng = -71.68 + ((px - 40) / 680) * (-70.95 - -71.68);
  const lat = -32.85 - ((py - 35) / 370) * (-32.85 - -33.75);
  return { lat, lng };
}

function renderFallbackSvgMap() {
  const svg = document.getElementById("fallback-svg-map");
  if (!svg || !appState) return;

  const showIot = document.getElementById("layer-iot").checked;
  const showInc = document.getElementById("layer-incidents").checked;
  const showSat = document.getElementById("layer-sat").checked;
  const showCrowd = document.getElementById("layer-crowd").checked;
  const showCones = document.getElementById("layer-cones").checked;
  const showAlerts = document.getElementById("layer-alerts").checked;

  let html = `
    <defs>
      <pattern id="grid" width="38" height="38" patternUnits="userSpaceOnUse">
        <path d="M 38 0 L 0 0 0 38" fill="none" stroke="#1e352f" stroke-width="1"/>
      </pattern>
    </defs>
    <rect width="760" height="440" fill="#132a24"/>
    <rect width="760" height="440" fill="url(#grid)"/>
    <path d="M 0,0 L 145,0 L 125,145 L 155,280 L 115,440 L 0,440 Z" fill="#0d2b45"/>
    <path d="M 140,95 Q 320,145 560,210" fill="none" stroke="#475569" stroke-width="3" stroke-dasharray="8,5"/>
    <path d="M 280,20 Q 340,220 390,430" fill="none" stroke="#475569" stroke-width="3"/>
    <text x="18" y="26" fill="#7dd3fc" font-size="11" font-family="monospace">OCÉANO PACÍFICO</text>
    <text x="165" y="88" fill="#94a3b8" font-size="11">Valparaíso / Peñuelas</text>
    <text x="410" y="95" fill="#94a3b8" font-size="11">Olmué / La Campana</text>
    <text x="430" y="340" fill="#94a3b8" font-size="11">Melipilla Interfaz Rural</text>
  `;

  if (showAlerts) {
    appState.mass_alerts.forEach((a) => {
      try {
        const poly = JSON.parse(a.polygon_geojson);
        const pts = poly.geometry.coordinates[0].map(([lng, lat]) => projectFallbackSvg(lat, lng));
        if (pts[0].visible) {
          html += `<polygon points="${pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ")}" fill="rgba(239,68,68,0.2)" stroke="#ef4444" stroke-width="2" stroke-dasharray="6,4"/>`;
        }
      } catch (e) {}
    });
  }

  if (showCones && activeSimProjection) {
    [
      { cone: activeSimProjection.cone_4h_geojson, fill: "rgba(245,158,11,0.28)", stroke: "#f59e0b" },
      { cone: activeSimProjection.cone_2h_geojson, fill: "rgba(239,68,68,0.42)", stroke: "#ef4444" },
    ].forEach(({ cone, fill, stroke }) => {
      const pts = cone.geometry.coordinates[0].map(([lng, lat]) => projectFallbackSvg(lat, lng));
      if (pts[0].visible) {
        html += `<polygon points="${pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ")}" fill="${fill}" stroke="${stroke}" stroke-width="2"/>`;
      }
    });
  }

  if (showSat) {
    appState.satellite_cache.forEach((s) => {
      const p = projectFallbackSvg(s.lat, s.lng);
      if (!p.visible) return;
      html += `<rect x="${p.x - 11}" y="${p.y - 11}" width="22" height="22" fill="rgba(232,121,249,0.3)" stroke="#e879f9" stroke-width="2"/>`;
    });
  }

  if (showIot) {
    appState.iot_nodes.forEach((n) => {
      const p = projectFallbackSvg(n.lat, n.lng);
      if (!p.visible) return;
      const color = n.status !== "Activo" ? "#f59e0b" : n.risk_level === "Riesgo Severo" ? "#ef4444" : "#10b981";
      html += `
        <circle cx="${p.x}" cy="${p.y}" r="8" fill="${color}" stroke="#fff" stroke-width="2"/>
        <text x="${p.x + 11}" y="${p.y + 4}" fill="#f8fafc" font-size="11" font-weight="700">${n.node_id} (${n.temperature_c}°C)</text>
      `;
    });
  }

  if (showCrowd) {
    appState.citizen_reports.forEach((r) => {
      const p = projectFallbackSvg(r.lat, r.lng);
      if (!p.visible) return;
      const col = r.status === "Validado por la comunidad" ? "#38bdf8" : "#cbd5e1";
      html += `<polygon points="${p.x},${p.y - 9} ${p.x + 8},${p.y + 7} ${p.x - 8},${p.y + 7}" fill="${col}" stroke="#0f172a" stroke-width="1.5"/>`;
    });
  }

  if (showInc) {
    appState.incidents.forEach((inc) => {
      const p = projectFallbackSvg(inc.lat, inc.lng);
      if (!p.visible) return;
      html += `
        <circle cx="${p.x}" cy="${p.y}" r="16" fill="rgba(249,115,22,0.22)" stroke="#f97316" stroke-width="2"/>
        <circle cx="${p.x}" cy="${p.y}" r="6" fill="#f97316"/>
        <text x="${p.x - 32}" y="${p.y + 27}" fill="#fed7aa" font-size="10.5" font-weight="700">${inc.incident_id}</text>
      `;
    });
  }

  const sel = projectFallbackSvg(selectedCoords.lat, selectedCoords.lng);
  if (sel.visible) {
    html += `<circle cx="${sel.x}" cy="${sel.y}" r="7" fill="#3b82f6" stroke="#fff" stroke-width="2"/>`;
  }

  svg.innerHTML = html;
}

/* =========================================================================
   3. ACCIONES POR PERFIL OPERATIVO
   ========================================================================= */

async function triggerPtzDetection(confidence, camera_id, sector) {
  const { status, data } = await apiCall("/api/ai/ptz-detect", "POST", {
    camera_id,
    sector,
    lat: selectedCoords.lat,
    lng: selectedCoords.lng,
    confidence,
  });
  if (status !== 200) return showToast(data.error, "error");

  if (data.sound_alarm) {
    playEmergencyTone();
    document.getElementById("ptz-overlay").classList.remove("hidden");
    document.getElementById("ptz-bbox-label").textContent = data.bounding_box.label;
    document.getElementById("ptz-footer-text").textContent = `Alarma sonora activa (${data.processing_ms} ms) • ${sector}`;
    showToast(`ALARMA SONORA ${camera_id}: Humo detectado (${Math.round(confidence * 100)}%) en ${sector}`, "error");
  } else {
    showToast(`Detección dudosa (${Math.round(confidence * 100)}%) derivada a Cola de Anomalías Pendientes sin alarma sonora.`, "success");
  }
  await refreshDashboardState();
}

function closePtzOverlay() {
  document.getElementById("ptz-overlay").classList.add("hidden");
}

async function syncSatellite(simulate_timeout) {
  const { status, data } = await apiCall("/api/satellite/sync", "POST", { simulate_timeout });
  if (status !== 200) return showToast(data.error, "error");
  const banner = document.getElementById("sat-banner");
  if (data.fallback_active) {
    banner.classList.remove("hidden");
    banner.textContent = `${data.banner} • Caché válida: ${data.cached_timestamp_utc} (Reintento cada ${data.retry_interval_seconds}s)`;
    showToast(data.message, "error");
  } else {
    banner.classList.add("hidden");
    showToast(data.message, "success");
  }
  await refreshDashboardState();
}

function registerDispatchClick(step) {
  dispatchClicks = Math.max(dispatchClicks, step);
  document.getElementById("dispatch-click-counter").textContent = `${dispatchClicks} / 3 clics`;
}

async function executeMassDispatch() {
  registerDispatchClick(3);
  const incident_id = document.getElementById("dispatch-incident-select").value;
  const pin = document.getElementById("dispatch-pin").value;
  const uninhabited_zone = document.getElementById("dispatch-uninhabited").checked;
  const simulate_primary_gateway_503 = document.getElementById("dispatch-failover-503").checked;

  const { status, data } = await apiCall("/api/alerts/dispatch", "POST", {
    incident_id,
    pin,
    clicks_used: dispatchClicks,
    uninhabited_zone,
    simulate_primary_gateway_503,
  });

  if (status !== 200) return showToast(data.error, "error");
  dispatchClicks = 0;
  document.getElementById("dispatch-click-counter").textContent = "0 / 3 clics";

  if (data.uninhabited_zone) {
    showToast(data.warning, "success");
  } else {
    showToast(
      `Alerta ${data.alert_id} enviada a ${data.delivered_citizens}/${data.target_citizens} ciudadanos (${data.delivery_pct}%) en ${data.latency_seconds}s (<180s) | ${data.gateway_used}`,
      "success"
    );
  }
  await refreshDashboardState();
}

async function exportGeoJson(empty) {
  const { status, data } = await apiCall(`/api/gis/export?empty=${empty}`);
  if (status !== 200) return showToast(data.error, "error");

  const blob = new Blob([JSON.stringify(data.geojson, null, 2)], { type: "application/geo+json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "firesafe_focos_activos_ogc.geojson";
  a.click();
  URL.revokeObjectURL(url);
  showToast(`Capa OGC GeoJSON exportada en ${data.generation_ms} ms (<2000 ms)`, "success");
}

async function runTacticalSimulation() {
  const incident_id = document.getElementById("sim-incident-select").value;
  const wind_kmh = parseFloat(document.getElementById("sim-wind").value);
  const slope_deg = parseFloat(document.getElementById("sim-slope").value);
  const fuel_moisture = parseFloat(document.getElementById("sim-moisture").value);
  const weather_station_offline = document.getElementById("sim-weather-offline").checked;
  const missing_vegetation_map = document.getElementById("sim-missing-veg").checked;

  const { status, data } = await apiCall("/api/tactical/simulate", "POST", {
    incident_id, wind_kmh, slope_deg, fuel_moisture, weather_station_offline, missing_vegetation_map,
  });
  if (status !== 200) return showToast(data.error, "error");

  activeSimProjection = data.projection;
  document.getElementById("layer-cones").checked = true;
  renderGisMap();

  let warningsHtml = "";
  if (data.data_warning) warningsHtml += `<div class="alert-banner warning">${data.data_warning}</div>`;
  if (data.tactical_caution) warningsHtml += `<div class="alert-banner warning">${data.tactical_caution}</div>`;
  document.getElementById("tactical-warnings").innerHTML = warningsHtml;

  document.getElementById("tactical-metrics").innerHTML = `
    <div class="kpi-mini"><span>Velocidad</span><strong>${data.projection.spread_speed_kmh} km/h</strong></div>
    <div class="kpi-mini"><span>Área 2h</span><strong>${data.projection.area_2h_ha} ha</strong></div>
    <div class="kpi-mini"><span>Área 4h</span><strong>${data.projection.area_4h_ha} ha</strong></div>
  `;

  document.getElementById("tactical-actions-list").innerHTML = data.tactical_actions
    .map((act) => `<li><strong>[Prioridad ${act.priority}] ${act.title}:</strong> ${act.detail}</li>`)
    .join("");

  showToast(`Simulación completada en ${data.render_latency_ms} ms y conos proyectados en el mapa.`, "success");
  await refreshDashboardState();
}

function getOfflineQueue() {
  try { return JSON.parse(localStorage.getItem("firesafe_offline_reports") || "[]"); } catch (e) { return []; }
}
function saveOfflineQueue(list) {
  localStorage.setItem("firesafe_offline_reports", JSON.stringify(list));
  const el = document.getElementById("offline-queue-count");
  if (el) el.textContent = String(list.length);
}

async function submitCitizenReportForm() {
  const payload = {
    citizen_identifier: currentUser ? currentUser.email : "roberto.araya@vecinos.cl",
    sector: document.getElementById("crowd-sector").value.trim(),
    lat: selectedCoords.lat,
    lng: selectedCoords.lng,
    description: document.getElementById("crowd-desc").value.trim(),
    zone_type: document.getElementById("crowd-zone-type").value,
    synced_from_offline: false,
  };

  if (document.getElementById("crowd-offline-mode").checked) {
    const q = getOfflineQueue();
    payload.synced_from_offline = true;
    q.push(payload);
    saveOfflineQueue(q);
    showToast("Sin cobertura celular: Reporte cifrado guardado en memoria local (RF-11).", "success");
    return;
  }

  const { status, data } = await apiCall("/api/crowdsourcing/report", "POST", payload);
  if (status !== 201) return showToast(data.error, "error");
  showToast(`ID Anonimizado ${data.anon_citizen_hash} (Ley 19.628) | Estado: ${data.status}`, "success");
  await refreshDashboardState();
}

async function syncOfflineQueue() {
  const q = getOfflineQueue();
  if (!q.length) return showToast("No hay reportes pendientes en memoria offline.", "success");
  for (const item of q) {
    await apiCall("/api/crowdsourcing/report", "POST", item);
  }
  saveOfflineQueue([]);
  document.getElementById("crowd-offline-mode").checked = false;
  showToast(`${q.length} reporte(s) sincronizados automáticamente tras recuperar conectividad.`, "success");
  await refreshDashboardState();
}

async function simulateCommunityCluster() {
  const baseLat = -33.6352;
  const baseLng = -71.1835;
  for (let i = 1; i <= 2; i++) {
    const { status, data } = await apiCall("/api/crowdsourcing/report", "POST", {
      citizen_identifier: `vecino_sector_${i}@rural.cl`,
      sector: "Melipilla - Sector Parcelas",
      lat: baseLat + i * 0.0004,
      lng: baseLng + i * 0.0004,
      description: `Confirmación vecinal #${i + 1} de columna de humo en parcelas.`,
      zone_type: "forestal",
    });
    if (status !== 201) return showToast(data.error, "error");
    if (data.status === "Validado por la comunidad") {
      showToast(data.message, "success");
    }
  }
  flyToSector("melipilla");
  await refreshDashboardState();
}

async function sendIotTelemetry(corrupt) {
  const payload = corrupt
    ? { node_id: "IOT-OLM-02", temperature_c: 1850.0, humidity_pct: -12, gas_ppm: 9999 }
    : { node_id: "IOT-OLM-02", temperature_c: 58.4, humidity_pct: 11.0, gas_ppm: 520.0 };

  const { status, data } = await apiCall("/api/iot/telemetry", "POST", payload);
  if (status === 422) {
    showToast(data.error, "error");
  } else if (status === 200) {
    showToast(data.message, "success");
  } else {
    showToast(data.error, "error");
  }
  await refreshDashboardState();
}

async function triggerNodeFailover(node_id) {
  const { status, data } = await apiCall("/api/admin/node-failover", "POST", { node_id });
  if (status !== 200) return showToast(data.error, "error");
  showToast(data.message, "error");
  await refreshDashboardState();
}

async function restoreNode(node_id) {
  const { status, data } = await apiCall("/api/admin/node-restore", "POST", { node_id });
  if (status !== 200) return showToast(data.error, "error");
  showToast(`Nodo ${node_id} restablecido a Telemetría Directa MQTT.`, "success");
  await refreshDashboardState();
}

async function resetDemoData() {
  await apiCall("/api/demo/reset", "POST");
  activeSimProjection = null;
  closePtzOverlay();
  showToast("Base de datos de demostración restaurada al estado inicial.", "success");
  await refreshDashboardState();
}

async function refreshDashboardState() {
  const { status, data } = await apiCall("/api/state");
  if (status !== 200 || !data.ok) return;
  appState = data;

  document.getElementById("metric-sla").textContent = `${data.metrics.sla_availability_pct}%`;
  document.getElementById("metric-coverage").textContent = `${data.metrics.effective_territorial_coverage_pct}%`;
  document.getElementById("metric-incidents").textContent = String(data.metrics.active_incidents_count);

  const optionsHtml = data.incidents
    .map((inc) => `<option value="${inc.incident_id}">${inc.incident_id} - ${inc.sector} (${inc.status})</option>`)
    .join("");
  document.getElementById("dispatch-incident-select").innerHTML = optionsHtml;
  document.getElementById("sim-incident-select").innerHTML = optionsHtml;

  // Brigadas CONAF para vista Coordinador Táctico
  const brigadesEl = document.getElementById("brigades-list");
  if (brigadesEl) {
    brigadesEl.innerHTML = [
      { id: "BRG-PALMA-1", zone: "Reserva Lago Peñuelas", status: "En Línea de Defensa" },
      { id: "BRG-ROBLE-4", zone: "Santa Juana / Nahuelbuta", status: "Apertura Cortafuego" },
      { id: "HEL-PUMA-02", zone: "Helitransportada Valparaíso", status: "Descarga Retardante" },
    ]
      .map(
        (b) => `
        <div class="node-row">
          <div><strong>${b.id}</strong> &bull; ${b.zone}</div>
          <span class="badge-status badge-ok">${b.status}</span>
        </div>`
      )
      .join("");
  }

  // Nodos IoT para Administrador
  document.getElementById("iot-nodes-table").innerHTML = data.iot_nodes
    .map(
      (n) => `
      <div class="node-row">
        <div>
          <strong>${n.node_id}</strong> &bull; ${n.name}<br/>
          <small class="muted">${n.temperature_c}&deg;C | ${n.status} | ${n.failover_source}</small>
        </div>
        <div>
          ${
            n.status === "Activo"
              ? `<button class="btn btn-warning-outline btn-sm" onclick="triggerNodeFailover('${n.node_id}')">Simular Caída (&gt;5m)</button>`
              : `<button class="btn btn-primary btn-sm" onclick="restoreNode('${n.node_id}')">Restaurar</button>`
          }
        </div>
      </div>
    `
    )
    .join("");

  // Tickets de mantenimiento preventivo
  const ticketsEl = document.getElementById("tickets-list");
  if (ticketsEl) {
    ticketsEl.innerHTML = data.maintenance_tickets.length
      ? data.maintenance_tickets
          .map(
            (t) => `
            <div class="feed-item">
              <div class="feed-item-header"><span>${t.ticket_id} (${t.node_id})</span><span class="badge-status badge-crit">${t.status}</span></div>
              <div>${t.issue}</div>
              <div class="muted">${t.failover_action}</div>
            </div>`
          )
          .join("")
      : `<div class="muted">Sin tickets abiertos. Todos los enlaces MQTT nominales.</div>`;
  }

  document.getElementById("incidents-list").innerHTML = data.incidents
    .map(
      (inc) => `
      <div class="feed-item">
        <div class="feed-item-header">
          <span>${inc.incident_id}: ${inc.title}</span>
          <span class="badge-status ${inc.severity === "Crítico" ? "badge-crit" : ""}">${inc.status}</span>
        </div>
        <div class="muted">${inc.sector} &bull; Fuente: ${inc.source} &bull; Pob. expuesta: ${inc.estimated_population}</div>
      </div>
    `
    )
    .join("");

  document.getElementById("reports-list").innerHTML = data.citizen_reports
    .map(
      (r) => `
      <div class="feed-item">
        <div class="feed-item-header">
          <span>${r.report_id} (${r.anon_citizen_hash})</span>
          <span class="badge-status ${r.status === "Validado por la comunidad" ? "badge-ok" : ""}">${r.status}</span>
        </div>
        <div>${r.description}</div>
        <div class="muted">${r.sector} &bull; Zona: ${r.zone_type} ${r.synced_from_offline ? "&bull; Sincronizado Offline" : ""}</div>
      </div>
    `
    )
    .join("");

  document.getElementById("citizen-alerts-feed").innerHTML = data.mass_alerts
    .map(
      (a) => `
      <div class="feed-item">
        <div class="feed-item-header">
          <span>${a.alert_id} &bull; ${a.sector}</span>
          <span class="badge-status badge-crit">${a.latency_seconds}s</span>
        </div>
        <div>${a.message}</div>
        <div class="muted">Organismos: ${a.official_agencies_notified}</div>
      </div>
    `
    )
    .join("");

  document.getElementById("audit-logs-list").innerHTML = data.audit_logs
    .map(
      (l) => `
      <div class="audit-item">
        <div><strong>[${l.timestamp_utc}] ${l.action}</strong> (${l.actor_role})</div>
        <div>${l.details}</div>
        <code>SHA-256: ${l.entry_hash.slice(0, 28)}...</code>
      </div>
    `
    )
    .join("");

  renderGisMap();
}

window.addEventListener("DOMContentLoaded", async () => {
  initInteractiveMap();
  saveOfflineQueue(getOfflineQueue());
  await fetchTotpHint();
  await refreshDashboardState();
});
