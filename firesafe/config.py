"""
Configuración central y umbrales operativos / RNF del sistema FireSafe MVP v3.0.
Trazabilidad: RNF-PER-01..04, RNF-SEG-01..03, RNF-INT-01, RNF-USA-01, RNF-POR-01.
"""

import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "firesafe_mvp.db")
APP_VERSION = "3.0.0"

TEMP_SEVERE_THRESHOLD_C = 50.0
TEMP_PHYSICAL_MIN_C = -60.0
TEMP_PHYSICAL_MAX_C = 1500.0

AI_HIGH_CONFIDENCE_THRESHOLD = 0.85
AI_DOUBTFUL_MIN_THRESHOLD = 0.60

CROWD_CLUSTER_RADIUS_METERS = 500.0
CROWD_CLUSTER_WINDOW_MINUTES = 10
CROWD_CLUSTER_MIN_REPORTS = 3

ALERT_MAX_LATENCY_SECONDS = 180.0
ALERT_TARGET_DELIVERY_RATIO = 0.95
MAX_DISPATCH_CLICKS = 3
OPERATOR_DISPATCH_PIN = "2026"

HEARTBEAT_TIMEOUT_SECONDS = 300
SLA_TARGET_AVAILABILITY = 99.9

MFA_MAX_ATTEMPTS = 3
MFA_LOCKOUT_SECONDS = 900
TOTP_STEP_SECONDS = 300
SESSION_TTL_SECONDS = 28800

VALID_INCIDENT_STATUSES = {
    "Anomalía Pendiente",
    "Confirmado",
    "Validado por la comunidad",
    "Alerta Despachada",
    "En Combate",
    "Controlado",
    "Falso Positivo",
}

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
        "view_gis", "run_fire_simulation", "generate_tactical_plan",
        "view_crowdsourcing", "update_combat_status"
    },
    ROLE_CIUDADANO: {
        "submit_citizen_report", "view_public_alerts"
    },
    ROLE_ADMIN: {
        "view_gis", "manage_iot_nodes", "view_audit_logs", "verify_audit_chain",
        "ingest_iot", "trigger_failover", "export_geojson", "view_crowdsourcing"
    }
}
