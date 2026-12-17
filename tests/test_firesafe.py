import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from app import FireSafeRequestHandler
from firesafe.database import init_db
from firesafe.security import get_demo_totp_hint


class FireSafeMvpTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        tmp.close()
        cls.db_path = tmp.name
        init_db(cls.db_path, reset=True)

        class TestHandler(FireSafeRequestHandler):
            db_path = cls.db_path

            def log_message(self, format, *args):
                pass

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), TestHandler)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        if os.path.exists(cls.db_path):
            os.remove(cls.db_path)

    def setUp(self):
        self._req("POST", "/api/demo/reset", {})

    def _req(self, method, path, payload=None, token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8")
            return e.code, json.loads(raw)

    def _login(self, identifier, password):
        hint = get_demo_totp_hint(identifier, self.db_path)
        code = hint["totp_code"] if hint.get("ok") else "000000"
        return self._req(
            "POST",
            "/api/auth/login",
            {"email": identifier, "password": password, "totp_code": code},
        )

    # --- HU-SEG-01: Autenticación MFA (4 perfiles), bloqueo 15 min y RBAC ---
    def test_01_mfa_4_users_lockout_and_rbac(self):
        users = [
            ("cmendoza", "Operador2026!", "operador_central"),
            ("msilva", "Tactico2026!", "coordinador_tactico"),
            ("raraya", "Ciudadano2026!", "ciudadano"),
            ("vrios", "Admin2026!", "administrador"),
        ]
        tokens = {}
        for uname, pwd, expected_role in users:
            status, body = self._login(uname, pwd)
            self.assertEqual(status, 200)
            self.assertTrue(body["ok"])
            self.assertEqual(body["user"]["username"], uname)
            self.assertEqual(body["user"]["role"], expected_role)
            self.assertLess(body["auth_latency_ms"], 1000)
            tokens[uname] = body["token"]

        # También permite login por correo electrónico institucional
        status_email, _ = self._login("carlos.mendoza@senapred.cl", "Operador2026!")
        self.assertEqual(status_email, 200)

        # 3 intentos fallidos consecutivos bloquean por 15 minutos (HTTP 423)
        bad_status = 200
        for _ in range(3):
            bad_status, _ = self._req(
                "POST",
                "/api/auth/login",
                {"email": "msilva", "password": "Tactico2026!", "totp_code": "000000"},
            )
        self.assertEqual(bad_status, 423)

        # RBAC: Ciudadano (raraya) no puede despachar alertas masivas (HTTP 403)
        forb_status, _ = self._req(
            "POST",
            "/api/alerts/dispatch",
            {"incident_id": "INC-2026-001", "pin": "2026", "clicks_used": 3},
            token=tokens["raraya"],
        )
        self.assertEqual(forb_status, 403)

    # --- HU-MON-02: Ingesta IoT en tiempo real (<2s) y rechazo de tramas corruptas ---
    def test_02_iot_telemetry_threshold_and_corrupt_packet(self):
        _, login_data = self._login("vrios", "Admin2026!")
        token = login_data["token"]

        status_ok, data_ok = self._req(
            "POST",
            "/api/iot/telemetry",
            {"node_id": "IOT-OLM-02", "temperature_c": 58.2, "humidity_pct": 11.5, "gas_ppm": 540.0},
            token=token,
        )
        self.assertEqual(status_ok, 200)
        self.assertEqual(data_ok["risk_level"], "Riesgo Severo")
        self.assertLess(data_ok["render_latency_ms"], 2000)

        status_bad, bad_data = self._req(
            "POST",
            "/api/iot/telemetry",
            {"node_id": "IOT-OLM-02", "temperature_c": 1850.0, "humidity_pct": -10, "gas_ppm": 9999},
            token=token,
        )
        self.assertEqual(status_bad, 422)
        self.assertEqual(bad_data["node_status"], "Requiere calibración")

    # --- HU-MON-01: Visión por Computador PTZ (>=85% vs 60%-84%) ---
    def test_03_ai_ptz_smoke_confidence_routing(self):
        _, login_data = self._login("cmendoza", "Operador2026!")
        token = login_data["token"]

        _, high = self._req(
            "POST",
            "/api/ai/ptz-detect",
            {"camera_id": "PTZ-PEN-01", "sector": "Lago Peñuelas", "lat": -33.175, "lng": -71.532, "confidence": 0.91},
            token=token,
        )
        self.assertTrue(high["sound_alarm"])
        self.assertEqual(high["status"], "Confirmado")

        _, low = self._req(
            "POST",
            "/api/ai/ptz-detect",
            {"camera_id": "PTZ-PEN-01", "sector": "Lago Peñuelas", "lat": -33.176, "lng": -71.533, "confidence": 0.68},
            token=token,
        )
        self.assertFalse(low["sound_alarm"])
        self.assertEqual(low["status"], "Anomalía Pendiente")

    # --- HU-SAT-01: Caché Satelital NASA MODIS/VIIRS ante Timeout ---
    def test_04_satellite_timeout_cache_fallback(self):
        _, login_data = self._login("cmendoza", "Operador2026!")
        token = login_data["token"]
        _, res = self._req(
            "POST",
            "/api/satellite/sync",
            {"simulate_timeout": True},
            token=token,
        )
        self.assertTrue(res["fallback_active"])
        self.assertEqual(res["retry_interval_seconds"], 60)
        self.assertGreaterEqual(len(res["anomalies"]), 1)

    # --- HU-CRO-01 & HU-CRO-02: Crowdsourcing SHA-256 + Clúster >=3 vecinos en <=500m ---
    def test_05_crowdsourcing_anonymization_and_community_validation(self):
        _, login_data = self._login("raraya", "Ciudadano2026!")
        token = login_data["token"]
        body = {}
        for idx in range(2):
            status, body = self._req(
                "POST",
                "/api/crowdsourcing/report",
                {
                    "citizen_identifier": f"vecino{idx}@melipilla.cl",
                    "sector": "Melipilla - Sector Parcelas",
                    "lat": -33.6350 + idx * 0.0002,
                    "lng": -71.1830 + idx * 0.0002,
                    "description": "Columna de humo densa",
                    "zone_type": "forestal",
                },
                token=token,
            )
            self.assertEqual(status, 201)
            self.assertTrue(body["anon_citizen_hash"].startswith("ANON-"))
        self.assertEqual(body["status"], "Validado por la comunidad")
        self.assertIsNotNone(body["promoted_incident_id"])

    # --- HU-NOT-01 & HU-GIS-01: Despacho Masivo <=3 clics + GeoJSON OGC ---
    def test_06_mass_alert_dispatch_and_ogc_geojson(self):
        _, login_data = self._login("cmendoza", "Operador2026!")
        token = login_data["token"]
        _, disp = self._req(
            "POST",
            "/api/alerts/dispatch",
            {
                "incident_id": "INC-2026-001",
                "pin": "2026",
                "clicks_used": 3,
                "simulate_primary_gateway_503": True,
            },
            token=token,
        )
        self.assertTrue(disp["ok"])
        self.assertTrue(disp["meets_rnf_per_01"])
        self.assertGreaterEqual(disp["delivery_pct"], 95.0)
        self.assertIn("Respaldo", disp["gateway_used"])

        _, geo = self._req("GET", "/api/gis/export", token=token)
        self.assertEqual(geo["geojson"]["type"], "FeatureCollection")
        self.assertEqual(geo["geojson"]["crs"]["properties"]["name"], "urn:ogc:def:crs:OGC:1.3:CRS84")

    # --- HU-SIM-01 & HU-SIM-02: Simulación Táctica 2h/4h + Respaldo ante estación offline ---
    def test_07_tactical_simulation_and_weather_fallback(self):
        _, login_data = self._login("msilva", "Tactico2026!")
        token = login_data["token"]
        _, sim = self._req(
            "POST",
            "/api/tactical/simulate",
            {
                "incident_id": "INC-2026-001",
                "wind_kmh": 42,
                "slope_deg": 24,
                "fuel_moisture": 12,
                "weather_station_offline": True,
                "missing_vegetation_map": True,
            },
            token=token,
        )
        self.assertTrue(sim["ok"])
        self.assertIn("cone_2h_geojson", sim["projection"])
        self.assertIn("cone_4h_geojson", sim["projection"])
        self.assertIsNotNone(sim["data_warning"])
        self.assertIsNotNone(sim["tactical_caution"])
        self.assertEqual(len(sim["tactical_actions"]), 3)

    # --- HU-ADM-01 & RF-12: Failover IoT SLA 99.9% y Cadena de Auditoría SHA-256 ---
    def test_08_node_failover_and_immutable_audit_chain(self):
        _, login_data = self._login("vrios", "Admin2026!")
        token = login_data["token"]
        _, fo = self._req(
            "POST",
            "/api/admin/node-failover",
            {"node_id": "IOT-VAL-01"},
            token=token,
        )
        self.assertTrue(fo["ok"])
        self.assertTrue(fo["meets_sla_target"])
        self.assertGreaterEqual(fo["current_sla_pct"], 99.9)

        _, state = self._req("GET", "/api/state", token=token)
        self.assertEqual(state["metrics"]["effective_territorial_coverage_pct"], 100.0)
        self.assertGreaterEqual(len(state["audit_logs"]), 1)
        self.assertIn("entry_hash", state["audit_logs"][0])


    # --- Validación o descarte por Operador (Carlos Mendoza) de reporte ciudadano (Roberto Araya) ---
    def test_09_operator_validate_and_discard_citizen_report(self):
        _, cit_login = self._login("raraya", "Ciudadano2026!")
        cit_token = cit_login["token"]
        _, op_login = self._login("cmendoza", "Operador2026!")
        op_token = op_login["token"]

        # Roberto Araya ingresa 2 reportes
        s1, r1 = self._req(
            "POST",
            "/api/crowdsourcing/report",
            {"sector": "Cerro San Cristóbal", "lat": -33.425, "lng": -70.633, "description": "Fuego visible en ladera"},
            token=cit_token,
        )
        self.assertEqual(s1, 201)
        s2, r2 = self._req(
            "POST",
            "/api/crowdsourcing/report",
            {"sector": "Maipú Poniente", "lat": -33.510, "lng": -70.780, "description": "Falsa alarma de humo"},
            token=cit_token,
        )
        self.assertEqual(s2, 201)

        # Carlos Mendoza confirma el primero -> se promueve a incidente oficial
        sc, rc = self._req(
            "POST",
            "/api/crowdsourcing/review",
            {"report_id": r1["report_id"], "action": "Confirmar"},
            token=op_token,
        )
        self.assertEqual(sc, 200)
        self.assertEqual(rc["status"], "Confirmado por Operador")
        self.assertIsNotNone(rc["promoted_incident_id"])

        # Carlos Mendoza descarta el segundo -> Falso Positivo
        sd, rd = self._req(
            "POST",
            "/api/crowdsourcing/review",
            {"report_id": r2["report_id"], "action": "Descartar"},
            token=op_token,
        )
        self.assertEqual(sd, 200)
        self.assertEqual(rd["status"], "Descartado (Falso Positivo)")
        self.assertIsNone(rd["promoted_incident_id"])


if __name__ == "__main__":
    unittest.main()
