#!/usr/bin/env python3
"""
FireSafe MVP v3.0 - Servidor Web y API REST (Sin dependencias externas).
Ejecución directa: python3 app.py
Acceso web: http://localhost:8000
"""

import json
import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from firesafe.config import DEFAULT_DB_PATH, APP_VERSION
from firesafe.database import init_db
from firesafe.security import (
    authenticate_user_mfa,
    authorize_request,
    get_demo_totp_hint,
    logout_session,
    reset_user_lockout,
    resolve_session_user,
)
from firesafe.telemetry_service import (
    process_iot_telemetry,
    simulate_ptz_ai_detection,
    sync_satellite_anomalies,
    update_incident_status,
)
from firesafe.crowdsourcing_service import submit_citizen_report, review_citizen_report
from firesafe.simulation_service import run_fire_propagation_and_tactics
from firesafe.notification_service import (
    dispatch_mass_evacuation_alert,
    export_active_incidents_geojson,
)
from firesafe.admin_service import (
    simulate_node_heartbeat_loss_and_failover,
    restore_iot_node,
    verify_audit_chain,
    get_system_dashboard_state,
)

STATIC_DIR = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static"))


class FireSafeRequestHandler(BaseHTTPRequestHandler):
    db_path = DEFAULT_DB_PATH

    def log_message(self, format: str, *args) -> None:
        sys.stdout.write(f"[FireSafe API] {self.address_string()} - {format % args}\n")

    def _send_security_headers(self) -> None:
        self.send_header("X-Transport-Security", "TLS-1.3-Ready; HSTS")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")

    def _send_json(self, status_code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict:
        content_len = int(self.headers.get("Content-Length", 0))
        if content_len <= 0:
            return {}
        raw = self.rfile.read(content_len).decode("utf-8")
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"__invalid_json__": True, "raw": raw}

    def _get_bearer_token(self) -> str:
        auth_header = self.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            return auth_header[7:].strip()
        return self.headers.get("X-Session-Token", "").strip()

    def _serve_static(self, rel_path: str) -> None:
        if rel_path in ("", "/"):
            rel_path = "/index.html"
        safe_rel = rel_path.lstrip("/")
        full_path = os.path.realpath(os.path.join(STATIC_DIR, safe_rel))
        if not full_path.startswith(STATIC_DIR) or not os.path.isfile(full_path):
            self.send_error(404, "Recurso no encontrado")
            return
        mime_type, _ = mimetypes.guess_type(full_path)
        mime_type = mime_type or "application/octet-stream"
        with open(full_path, "rb") as f:
            content = f.read()
        self.send_response(200)
        self.send_header("Content-Type", f"{mime_type}; charset=utf-8" if mime_type.startswith("text/") or mime_type == "application/javascript" else mime_type)
        self.send_header("Content-Length", str(len(content)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/health":
            self._send_json(200, {"ok": True, "service": "FireSafe MVP", "version": APP_VERSION, "sla_target": 99.9})
            return

        if path == "/api/state":
            token = self._get_bearer_token()
            user = resolve_session_user(token, self.db_path) if token else None
            state = get_system_dashboard_state(self.db_path, viewer_role=user["role"] if user else None)
            self._send_json(200, state)
            return

        if path == "/api/auth/totp-hint":
            email = qs.get("email", [""])[0]
            self._send_json(200, get_demo_totp_hint(email, self.db_path))
            return

        if path == "/api/admin/audit-verify":
            token = self._get_bearer_token()
            allowed, code, info = authorize_request(token, "verify_audit_chain", self.db_path)
            if not allowed:
                self._send_json(code, info)
                return
            status, res = verify_audit_chain(self.db_path)
            self._send_json(status, res)
            return

        if path == "/api/gis/export":
            token = self._get_bearer_token()
            allowed, code, info = authorize_request(token, "export_geojson", self.db_path)
            if not allowed:
                self._send_json(code, info)
                return
            empty_test = qs.get("empty", ["false"])[0].lower() == "true"
            status, res = export_active_incidents_geojson(empty_area_test=empty_test, db_path=self.db_path)
            self._send_json(status, res)
            return

        self._serve_static(path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        data = self._read_json_body()

        try:
            if path == "/api/auth/login":
                status, res = authenticate_user_mfa(
                    email=data.get("email", ""), password=data.get("password", ""),
                    totp_code=data.get("totp_code", ""), db_path=self.db_path,
                )
                self._send_json(status, res)
                return

            if path == "/api/auth/logout":
                status, res = logout_session(self._get_bearer_token(), self.db_path)
                self._send_json(status, res)
                return

            if path == "/api/auth/reset-lockout":
                self._send_json(200, reset_user_lockout(data.get("email", ""), self.db_path))
                return

            if path == "/api/demo/reset":
                init_db(self.db_path, reset=True)
                self._send_json(200, {"ok": True, "message": "Datos de prueba reiniciados al estado inicial."})
                return

            token = self._get_bearer_token()

            if path == "/api/ai/ptz-detect":
                allowed, code, user = authorize_request(token, "simulate_ai_camera", self.db_path)
                if not allowed:
                    self._send_json(code, user)
                    return
                status, res = simulate_ptz_ai_detection(
                    camera_id=data.get("camera_id", "PTZ-04"), sector=data.get("sector", "Reserva Lago Peñuelas, Valparaíso"),
                    lat=float(data.get("lat", -33.1780)), lng=float(data.get("lng", -71.5290)),
                    confidence=float(data.get("confidence", 0.92)), actor_email=user["email"], actor_role=user["role"], db_path=self.db_path,
                )
                self._send_json(status, res)
                return

            if path == "/api/incidents/update-status":
                user = resolve_session_user(token, self.db_path)
                if not user:
                    self._send_json(401, {"ok": False, "error": "Sesión expirada o inválida"})
                    return
                req_perm = "validate_incident" if user["role"] == "operador_central" else "update_combat_status"
                allowed, code, info = authorize_request(token, req_perm, self.db_path)
                if not allowed:
                    self._send_json(code, info)
                    return
                status, res = update_incident_status(
                    incident_id=data.get("incident_id", ""), new_status=data.get("status", ""),
                    actor_email=user["email"], actor_role=user["role"], db_path=self.db_path,
                )
                self._send_json(status, res)
                return

            if path == "/api/iot/telemetry":
                allowed, code, user = authorize_request(token, "ingest_iot", self.db_path)
                if not allowed:
                    self._send_json(code, user)
                    return
                payload = {} if data.get("__invalid_json__") else data
                status, res = process_iot_telemetry(payload, user["email"], user["role"], self.db_path)
                self._send_json(status, res)
                return

            if path == "/api/satellite/sync":
                allowed, code, user = authorize_request(token, "sync_satellite", self.db_path)
                if not allowed:
                    self._send_json(code, user)
                    return
                status, res = sync_satellite_anomalies(
                    simulate_timeout=bool(data.get("simulate_timeout", False)),
                    actor_email=user["email"], actor_role=user["role"], db_path=self.db_path,
                )
                self._send_json(status, res)
                return

            if path == "/api/crowdsourcing/review":
                allowed, code, user = authorize_request(token, "validate_incident", self.db_path)
                if not allowed:
                    self._send_json(code, user)
                    return
                status, res = review_citizen_report(
                    report_id=data.get("report_id", ""),
                    action=data.get("action", ""),
                    actor_email=user["email"],
                    actor_role=user["role"],
                    db_path=self.db_path,
                )
                self._send_json(status, res)
                return

            if path == "/api/crowdsourcing/report":
                allowed, code, user = authorize_request(token, "submit_citizen_report", self.db_path)
                if not allowed:
                    self._send_json(code, user)
                    return
                status, res = submit_citizen_report(
                    citizen_identifier=data.get("citizen_identifier", user["email"]),
                    sector=data.get("sector", "Melipilla - Sector Parcelas"),
                    lat=float(data.get("lat", -33.6350)), lng=float(data.get("lng", -71.1830)),
                    description=data.get("description", "Avistamiento de humo en cerro cercano."),
                    photo_label=data.get("photo_label", "foto_terreno.jpg"),
                    zone_type=data.get("zone_type", "forestal"),
                    synced_from_offline=bool(data.get("synced_from_offline", False)),
                    db_path=self.db_path,
                )
                self._send_json(status, res)
                return

            if path == "/api/tactical/simulate":
                allowed, code, user = authorize_request(token, "run_fire_simulation", self.db_path)
                if not allowed:
                    self._send_json(code, user)
                    return
                status, res = run_fire_propagation_and_tactics(
                    incident_id=data.get("incident_id", "INC-2026-001"),
                    wind_kmh=data.get("wind_kmh"), wind_dir=data.get("wind_dir"),
                    slope_deg=data.get("slope_deg"), fuel_moisture=data.get("fuel_moisture"),
                    weather_station_offline=bool(data.get("weather_station_offline", False)),
                    missing_vegetation_map=bool(data.get("missing_vegetation_map", False)),
                    actor_email=user["email"], actor_role=user["role"], db_path=self.db_path,
                )
                self._send_json(status, res)
                return

            if path == "/api/alerts/dispatch":
                allowed, code, user = authorize_request(token, "dispatch_mass_alert", self.db_path)
                if not allowed:
                    self._send_json(code, user)
                    return
                status, res = dispatch_mass_evacuation_alert(
                    incident_id=data.get("incident_id", "INC-2026-001"), pin=data.get("pin", ""),
                    clicks_used=int(data.get("clicks_used", 3)), custom_message=data.get("custom_message", ""),
                    uninhabited_zone=bool(data.get("uninhabited_zone", False)),
                    simulate_primary_gateway_503=bool(data.get("simulate_primary_gateway_503", False)),
                    actor_email=user["email"], actor_role=user["role"], db_path=self.db_path,
                )
                self._send_json(status, res)
                return

            if path == "/api/admin/node-failover":
                allowed, code, user = authorize_request(token, "trigger_failover", self.db_path)
                if not allowed:
                    self._send_json(code, user)
                    return
                status, res = simulate_node_heartbeat_loss_and_failover(
                    node_id=data.get("node_id", "IOT-VAL-01"), actor_email=user["email"], actor_role=user["role"], db_path=self.db_path,
                )
                self._send_json(status, res)
                return

            if path == "/api/admin/node-restore":
                allowed, code, user = authorize_request(token, "manage_iot_nodes", self.db_path)
                if not allowed:
                    self._send_json(code, user)
                    return
                status, res = restore_iot_node(
                    node_id=data.get("node_id", "IOT-VAL-01"), actor_email=user["email"], actor_role=user["role"], db_path=self.db_path,
                )
                self._send_json(status, res)
                return

            self._send_json(404, {"ok": False, "error": f"Endpoint '{path}' no encontrado"})
        except (ValueError, TypeError) as exc:
            self._send_json(400, {"ok": False, "error": f"Parámetros inválidos en la solicitud: {exc}"})


def run_server(host: str = "0.0.0.0", port: int = 8000, db_path: str = DEFAULT_DB_PATH) -> None:
    init_db(db_path, reset=False)
    FireSafeRequestHandler.db_path = db_path
    server = ThreadingHTTPServer((host, port), FireSafeRequestHandler)
    print("=" * 72)
    print(f"  FIRESAFE MVP v{APP_VERSION} - Detección Temprana y Alerta Comunitaria")
    print(f"  Servidor activo en: http://localhost:{port}")
    print("  Perfiles: Operador (cmendoza) | Táctico (msilva) | Ciudadano (raraya) | Admin (vrios)")
    print("=" * 72)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDeteniendo servidor FireSafe MVP...")
        server.server_close()


if __name__ == "__main__":
    run_server(port=int(os.environ.get("PORT", "8000")))
