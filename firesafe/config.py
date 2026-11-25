"""
Configuración central y umbrales operativos / RNF del sistema FireSafe.
Trazabilidad: RNF-PER-01..04, RNF-SEG-01..03, RNF-INT-01, RNF-USA-01, RNF-POR-01.
"""

import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "firesafe_mvp.db")

# Umbrales operativos (Reglas de Negocio y RNF)
TEMP_SEVERE_THRESHOLD_C = 50.0          # HU-MON-02: >50 °C -> Riesgo Severo
TEMP_PHYSICAL_MIN_C = -60.0             # HU-MON-02 Escenario 2: filtro físico
TEMP_PHYSICAL_MAX_C = 1500.0            # HU-MON-02 Escenario 2: filtro físico

AI_HIGH_CONFIDENCE_THRESHOLD = 0.85     # HU-MON-01 Escenario 1: >= 85% alarma sonora + GIS
AI_DOUBTFUL_MIN_THRESHOLD = 0.60        # HU-MON-01 Escenario 2: 60% - 84% anomalías pendientes

CROWD_CLUSTER_RADIUS_METERS = 500.0     # HU-CRO-02 Escenario 1: radio 500 m
CROWD_CLUSTER_WINDOW_MINUTES = 10       # HU-CRO-02 Escenario 1: ventana < 10 min
CROWD_CLUSTER_MIN_REPORTS = 3           # HU-CRO-02 Escenario 1: >= 3 reportes

ALERT_MAX_LATENCY_SECONDS = 180.0       # RNF-PER-01: < 180 s (3 min)
ALERT_TARGET_DELIVERY_RATIO = 0.95      # RNF-PER-01: >= 95% población afectada
MAX_DISPATCH_CLICKS = 3                 # RNF-USA-01: <= 3 clics para validar y despachar
OPERATOR_DISPATCH_PIN = "2026"          # RN-NOT-01: PIN de autorización de despacho

HEARTBEAT_TIMEOUT_SECONDS = 300         # HU-ADM-01 Escenario 1: > 5 min -> Desconectado
SLA_TARGET_AVAILABILITY = 99.9          # RNF-PER-04: 99.9% disponibilidad operativa

MFA_MAX_ATTEMPTS = 3                    # HU-SEG-01 Escenario 2: bloqueo tras 3 fallos
MFA_LOCKOUT_SECONDS = 900               # HU-SEG-01 Escenario 2: bloqueo por 15 minutos
TOTP_STEP_SECONDS = 300                 # Ventana TOTP amplia (5 min) para estabilidad en demo en vivo

# Roles del sistema (RBAC - RNF-SEG-03)
ROLE_OPERADOR = "operador_central"
ROLE_TACTICO = "coordinador_tactico"
ROLE_CIUDADANO = "ciudadano"
ROLE_ADMIN = "administrador"

ROLE_PERMISSIONS = {
    ROLE_OPERADOR: {
        "view_gis", "validate_incident", "dispatch_mass_alert",
        "sync_satellite", "simulate_ai_camera", "export_geojson", "view_crowdsourcing"
    },
    ROLE_TACTICO: {
        "view_gis", "run_fire_simulation", "generate_tactical_plan", "view_crowdsourcing"
    },
    ROLE_CIUDADANO: {
        "submit_citizen_report", "view_public_alerts"
    },
    ROLE_ADMIN: {
        "view_gis", "manage_iot_nodes", "view_audit_logs", "ingest_iot",
        "trigger_failover", "export_geojson", "view_crowdsourcing"
    }
}
