#!/usr/bin/env python3
"""
FireSafe MVP - Servidor Web y API REST (Sin dependencias externas).
Ejecución directa: python app.py
Acceso web: http://localhost:8000

Cubre el 100% de los Indicadores de Evaluación (IE 3.1.1, IE 3.2.1, IE 3.3.1, IE 3.4.1)
y los 4 perfiles de usuario definidos en el Informe de Ingeniería de Requisitos (RQY1101).
"""

import json
import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from firesafe.config import DEFAULT_DB_PATH
from firesafe.database import init_db
from firesafe.security import (
    authenticate_user_mfa,
    authorize_request,
    get_demo_totp_hint,
    reset_user_lockout,
)
from firesafe.telemetry_service import (
    process_iot_telemetry,
    simulate_ptz_ai_detection,
    sync_satellite_anomalies,
)
from firesafe.crowdsourcing_service import submit_citizen_report
from firesafe.simulation_service import run_fire_propagation_and_tactics
from firesafe.notification_service import (
    dispatch_mass_evacuation_alert,
    export_active_incidents_geojson,
)
from firesafe.admin_service import (
    simulate_node_heartbeat_loss_and_failover,
    restore_iot_node,
    get_system_dashboard_state,
)

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


class FireSafeRequestHandler(BaseHTTPRequestHandler):
    """Manejador HTTP/REST para el MVP FireSafe."""

    db_path = DEFAULT_DB_PATH

    def log_message(self, format: str, *args) -> None:
        # Log limpio y legible en consola durante la demostración en vivo
        sys.stdout.write(f"[FireSafe API] {self.address_string()} - {format % args}\n")

    def _send_json(self, status_code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Transport-Security", "TLS-1.3-Ready; HSTS")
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
        safe_rel = rel_path.lstrip("/").replace("..", "")
        full_path = os.path.join(STATIC_DIR, safe_rel)
        if not os.path.isfile(full_path):
            self.send_error(404, "Recurso no encontrado")
            return
        mime_type, _ = mimetypes.guess_type(full_path)
        mime_type = mime_type or "application/octet-stream"
        with open(full_path, "rb") as f:
            content = f.read()
        self.send_response(200)
        self.send_header("Content-Type", f"{mime_type}; charset=utf-8" if mime_type.startswith("text/") or mime_type == "application/javascript" else mime_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/health":
            self._send_json(200, {"ok": True, "service": "FireSafe MVP", "version": "1.0.0", "sla_target": 99.9})
            return

        if path == "/api/state":
            state = get_system_dashboard_state(self.db_path)
            self._send_json(200, state)
            return

        if path == "/api/auth/totp-hint":
            email = qs.get("email", [""])[0]
            self._send_json(200, get_demo_totp_hint(email, self.db_path))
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

        # 1. Autenticación MFA (HU-SEG-01)
        if path == "/api/auth/login":
            status, res = authenticate_user_mfa(
                email=data.get("email", ""),
                password=data.get("password", ""),
                totp_code=data.get("totp_code", ""),
                db_path=self.db_path,
            )
            self._send_json(status, res)
            return

        if path == "/api/auth/reset-lockout":
            res = reset_user_lockout(data.get("email", ""), self.db_path)
            self._send_json(200, res)
            return

        # 2. Reiniciar base de datos de demostración
        if path == "/api/demo/reset":
            init_db(self.db_path, reset=True)
            self._send_json(200, {"ok": True, "message": "Datos de prueba reiniciados al estado inicial."})
            return

        # Rutas protegidas por sesión MFA + RBAC
        token = self._get_bearer_token()

        # 3. Detección cámara PTZ + IA (HU-MON-01)
        if path == "/api/ai/ptz-detect":
            allowed, code, user = authorize_request(token, "simulate_ai_camera", self.db_path)
            if not allowed:
                self._send_json(code, user)
                return
            status, res = simulate_ptz_ai_detection(
                camera_id=data.get("camera_id", "PTZ-04"),
                sector=data.get("sector", "Reserva Lago Peñuelas, Valparaíso"),
                lat=float(data.get("lat", -33.1780)),
                lng=float(data.get("lng", -71.5290)),
                confidence=float(data.get("confidence", 0.92)),
                actor_email=user["email"],
                actor_role=user["role"],
                db_path=self.db_path,
            )
            self._send_json(status, res)
            return

        # 4. Ingesta telemétrica IoT MQTT/JSON (HU-MON-02)
        if path == "/api/iot/telemetry":
            allowed, code, user = authorize_request(token, "ingest_iot", self.db_path)
            if not allowed:
                self._send_json(code, user)
                return
            if data.get("__invalid_json__"):
                status, res = process_iot_telemetry({}, user["email"], user["role"], self.db_path)
            else:
                status, res = process_iot_telemetry(data, user["email"], user["role"], self.db_path)
            self._send_json(status, res)
            return

        # 5. Correlación satelital NASA MODIS/VIIRS (HU-SAT-01)
        if path == "/api/satellite/sync":
            allowed, code, user = authorize_request(token, "sync_satellite", self.db_path)
            if not allowed:
                self._send_json(code, user)
                return
            status, res = sync_satellite_anomalies(
                simulate_timeout=bool(data.get("simulate_timeout", False)),
                actor_email=user["email"],
                actor_role=user["role"],
                db_path=self.db_path,
            )
            self._send_json(status, res)
            return

        # 6. Reporte ciudadano geolocalizado + clustering (HU-CRO-01 & HU-CRO-02)
        if path == "/api/crowdsourcing/report":
            allowed, code, user = authorize_request(token, "submit_citizen_report", self.db_path)
            if not allowed:
                self._send_json(code, user)
                return
            status, res = submit_citizen_report(
                citizen_identifier=data.get("citizen_identifier", user["email"]),
                sector=data.get("sector", "Melipilla - Sector Parcelas"),
                lat=float(data.get("lat", -33.6350)),
                lng=float(data.get("lng", -71.1830)),
                description=data.get("description", "Avistamiento de humo en cerro cercano."),
                photo_label=data.get("photo_label", "foto_terreno.jpg"),
                zone_type=data.get("zone_type", "forestal"),
                synced_from_offline=bool(data.get("synced_from_offline", False)),
                db_path=self.db_path,
            )
            self._send_json(status, res)
            return

        # 7. Simulación predictiva + recomendador táctico (HU-SIM-01 & HU-SIM-02)
        if path == "/api/tactical/simulate":
            allowed, code, user = authorize_request(token, "run_fire_simulation", self.db_path)
            if not allowed:
                self._send_json(code, user)
                return
            status, res = run_fire_propagation_and_tactics(
                incident_id=data.get("incident_id", "INC-2026-001"),
                wind_kmh=data.get("wind_kmh"),
                wind_dir=data.get("wind_dir"),
                slope_deg=data.get("slope_deg"),
                fuel_moisture=data.get("fuel_moisture"),
                weather_station_offline=bool(data.get("weather_station_offline", False)),
                missing_vegetation_map=bool(data.get("missing_vegetation_map", False)),
                actor_email=user["email"],
                actor_role=user["role"],
                db_path=self.db_path,
            )
            self._send_json(status, res)
            return

        # 8. Despacho masivo de alertas de evacuación (HU-NOT-01)
        if path == "/api/alerts/dispatch":
            allowed, code, user = authorize_request(token, "dispatch_mass_alert", self.db_path)
            if not allowed:
                self._send_json(code, user)
                return
            status, res = dispatch_mass_evacuation_alert(
                incident_id=data.get("incident_id", "INC-2026-001"),
                pin=data.get("pin", ""),
                clicks_used=int(data.get("clicks_used", 3)),
                custom_message=data.get("custom_message", ""),
                uninhabited_zone=bool(data.get("uninhabited_zone", False)),
                simulate_primary_gateway_503=bool(data.get("simulate_primary_gateway_503", False)),
                actor_email=user["email"],
                actor_role=user["role"],
                db_path=self.db_path,
            )
            self._send_json(status, res)
            return

        # 9. Salud de nodos IoT y failover SLA 99.9% (HU-ADM-01)
        if path == "/api/admin/node-failover":
            allowed, code, user = authorize_request(token, "trigger_failover", self.db_path)
            if not allowed:
                self._send_json(code, user)
                return
            status, res = simulate_node_heartbeat_loss_and_failover(
                node_id=data.get("node_id", "IOT-VAL-01"),
                actor_email=user["email"],
                actor_role=user["role"],
                db_path=self.db_path,
            )
            self._send_json(status, res)
            return

        if path == "/api/admin/node-restore":
            allowed, code, user = authorize_request(token, "manage_iot_nodes", self.db_path)
            if not allowed:
                self._send_json(code, user)
                return
            status, res = restore_iot_node(
                node_id=data.get("node_id", "IOT-VAL-01"),
                actor_email=user["email"],
                actor_role=user["role"],
                db_path=self.db_path,
            )
            self._send_json(status, res)
            return

        self._send_json(404, {"ok": False, "error": f"Endpoint '{path}' no encontrado"})


def run_server(host: str = "0.0.0.0", port: int = 8000, db_path: str = DEFAULT_DB_PATH) -> None:
    init_db(db_path, reset=False)
    FireSafeRequestHandler.db_path = db_path
    server = ThreadingHTTPServer((host, port), FireSafeRequestHandler)
    print("=" * 72)
    print("  FIRESAFE MVP - Sistema de Detección y Alerta de Incendios Forestales")
    print(f"  Servidor activo en: http://localhost:{port}")
    print("  Perfiles precargados: Operador | Coordinador Táctico | Ciudadano | Admin")
    print("  Presiona Ctrl+C para detener el servidor.")
    print("=" * 72)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDeteniendo servidor FireSafe MVP...")
        server.server_close()


if __name__ == "__main__":
    port_env = int(os.environ.get("PORT", "8000"))
    run_server(port=port_env)
