"""
Capa de persistencia SQLite con datos de prueba precargados para los 4 perfiles
de usuario y escenarios chilenos (Valparaíso, Melipilla, Olmué, Santa Juana, Biobío).
Trazabilidad: IE 3.2.1 (datos de prueba preparados para cada perfil) y RF-12 (Auditoría).
"""

import os
import sqlite3
import hashlib
import json
from datetime import datetime, timezone, timedelta

from .config import (
    DEFAULT_DB_PATH,
    ROLE_OPERADOR,
    ROLE_TACTICO,
    ROLE_CIUDADANO,
    ROLE_ADMIN,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_password(password: str) -> str:
    return hashlib.sha256(f"firesafe_salt::{password}".encode("utf-8")).hexdigest()


def get_connection(db_path: str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str = DEFAULT_DB_PATH, reset: bool = False) -> None:
    if reset and os.path.exists(db_path):
        os.remove(db_path)

    conn = get_connection(db_path)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            role TEXT NOT NULL,
            organization TEXT NOT NULL,
            location_desc TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            totp_secret TEXT NOT NULL,
            failed_mfa_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS iot_nodes (
            node_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            sector TEXT NOT NULL,
            lat REAL NOT NULL,
            lng REAL NOT NULL,
            temperature_c REAL NOT NULL,
            humidity_pct REAL NOT NULL,
            gas_ppm REAL NOT NULL,
            battery_pct INTEGER NOT NULL,
            status TEXT NOT NULL,
            risk_level TEXT NOT NULL,
            failover_source TEXT NOT NULL DEFAULT 'Telemetría Directa MQTT',
            last_heartbeat TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS incidents (
            incident_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            sector TEXT NOT NULL,
            lat REAL NOT NULL,
            lng REAL NOT NULL,
            source TEXT NOT NULL,
            confidence REAL NOT NULL,
            status TEXT NOT NULL,
            severity TEXT NOT NULL,
            area_ha REAL NOT NULL,
            estimated_population INTEGER NOT NULL,
            weather_wind_kmh REAL NOT NULL DEFAULT 28.0,
            weather_wind_dir TEXT NOT NULL DEFAULT 'SO -> NE',
            weather_slope_deg REAL NOT NULL DEFAULT 18.0,
            weather_fuel_moisture REAL NOT NULL DEFAULT 11.0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS satellite_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_name TEXT NOT NULL,
            sector TEXT NOT NULL,
            lat REAL NOT NULL,
            lng REAL NOT NULL,
            brightness_k REAL NOT NULL,
            confidence TEXT NOT NULL,
            synced_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS citizen_reports (
            report_id TEXT PRIMARY KEY,
            anon_citizen_hash TEXT NOT NULL,
            sector TEXT NOT NULL,
            lat REAL NOT NULL,
            lng REAL NOT NULL,
            description TEXT NOT NULL,
            photo_label TEXT NOT NULL,
            status TEXT NOT NULL,
            zone_type TEXT NOT NULL DEFAULT 'forestal',
            synced_from_offline INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mass_alerts (
            alert_id TEXT PRIMARY KEY,
            incident_id TEXT NOT NULL,
            sector TEXT NOT NULL,
            polygon_geojson TEXT NOT NULL,
            message TEXT NOT NULL,
            target_citizens INTEGER NOT NULL,
            delivered_citizens INTEGER NOT NULL,
            delivery_ratio REAL NOT NULL,
            latency_seconds REAL NOT NULL,
            clicks_used INTEGER NOT NULL,
            gateway_used TEXT NOT NULL,
            failover_triggered INTEGER NOT NULL DEFAULT 0,
            official_agencies_notified TEXT NOT NULL,
            issued_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS maintenance_tickets (
            ticket_id TEXT PRIMARY KEY,
            node_id TEXT NOT NULL,
            issue TEXT NOT NULL,
            failover_action TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp_utc TEXT NOT NULL,
            actor_email TEXT NOT NULL,
            actor_role TEXT NOT NULL,
            action TEXT NOT NULL,
            resource TEXT NOT NULL,
            details TEXT NOT NULL,
            prev_hash TEXT NOT NULL,
            entry_hash TEXT NOT NULL
        );
        """
    )

    existing_users = cur.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if existing_users == 0:
        seed_initial_data(conn)

    conn.commit()
    conn.close()


def append_audit_log(
    conn: sqlite3.Connection,
    actor_email: str,
    actor_role: str,
    action: str,
    resource: str,
    details: str,
) -> dict:
    """Registra una entrada inalterable encadenada por SHA-256 (RF-12, HU-ADM-01)."""
    ts = utc_now_iso()
    last_row = conn.execute(
        "SELECT entry_hash FROM audit_logs ORDER BY id DESC LIMIT 1"
    ).fetchone()
    prev_hash = last_row["entry_hash"] if last_row else "0" * 64
    raw_payload = f"{ts}|{actor_email}|{actor_role}|{action}|{resource}|{details}|{prev_hash}"
    entry_hash = hashlib.sha256(raw_payload.encode("utf-8")).hexdigest()

    conn.execute(
        """
        INSERT INTO audit_logs (timestamp_utc, actor_email, actor_role, action, resource, details, prev_hash, entry_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (ts, actor_email, actor_role, action, resource, details, prev_hash, entry_hash),
    )
    return {
        "timestamp_utc": ts,
        "actor_email": actor_email,
        "actor_role": actor_role,
        "action": action,
        "resource": resource,
        "details": details,
        "entry_hash": entry_hash,
    }


def seed_initial_data(conn: sqlite3.Connection) -> None:
    now = datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    recent_iso = (now - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. Los 4 Buyer Personas con usuario único y clave propia cada uno
    users = [
        (
            "cmendoza",
            "carlos.mendoza@senapred.cl",
            "Carlos Mendoza",
            ROLE_OPERADOR,
            "SENAPRED / CONAF - Central Regional Valparaíso",
            "Central Regional de Monitoreo de Emergencias, Valparaíso",
            hash_password("Operador2026!"),
            "JBSWY3DPEHPK3PXP",
        ),
        (
            "msilva",
            "mauricio.silva@conaf.cl",
            "Mauricio Silva",
            ROLE_TACTICO,
            "CONAF - Comandante de Brigada Forestal",
            "Interfaz Urbano-Forestal Zona Centro-Sur",
            hash_password("Tactico2026!"),
            "KRSXG5CTMVRXEZLU",
        ),
        (
            "raraya",
            "roberto.araya@vecinos.cl",
            "Roberto Araya",
            ROLE_CIUDADANO,
            "Comunidad Residente Interfaz Rural",
            "Sector Agrícola / Forestal, Melipilla - Olmué",
            hash_password("Ciudadano2026!"),
            "MZXW6YTBOI6Q2222",
        ),
        (
            "vrios",
            "valentina.rios@senapred.cl",
            "Valentina Ríos",
            ROLE_ADMIN,
            "SENAPRED - Data Center Principal",
            "Casa Matriz SENAPRED, Santiago",
            hash_password("Admin2026!"),
            "NBSWY3DPFQQHO33S",
        ),
    ]
    conn.executemany(
        """
        INSERT INTO users (username, email, full_name, role, organization, location_desc, password_hash, totp_secret)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        users,
    )

    # 2. Red de Nodos IoT en zonas críticas forestales de Chile
    iot_nodes = [
        ("IOT-VAL-01", "Estación Peñuelas Norte", "Reserva Lago Peñuelas, Valparaíso", -33.1750, -71.5320, 54.2, 14.0, 410.0, 92, "Activo", "Riesgo Severo", "Telemetría Directa MQTT", now_iso),
        ("IOT-OLM-02", "Estación Cerro La Campana", "Olmué / Parque Nacional", -32.9780, -71.1180, 31.5, 29.0, 85.0, 88, "Activo", "Normal", "Telemetría Directa MQTT", now_iso),
        ("IOT-MEL-03", "Estación Cuesta Mallarauco", "Melipilla Interfaz Rural", -33.6340, -71.1820, 42.8, 19.5, 165.0, 76, "Activo", "Alerta Preventiva", "Telemetría Directa MQTT", recent_iso),
        ("IOT-STJ-04", "Estación Cordillera Nahuelbuta", "Santa Juana, Biobío", -37.1850, -72.9420, 57.6, 12.0, 485.0, 64, "Activo", "Riesgo Severo", "Telemetría Directa MQTT", now_iso),
        ("IOT-QUL-05", "Estación Quebrada Escobares", "Villa Alemana / Quilpué", -33.0680, -71.3750, 29.4, 34.0, 60.0, 95, "Activo", "Normal", "Telemetría Directa MQTT", now_iso),
    ]
    conn.executemany(
        """
        INSERT INTO iot_nodes (node_id, name, sector, lat, lng, temperature_c, humidity_pct, gas_ppm, battery_pct, status, risk_level, failover_source, last_heartbeat)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        iot_nodes,
    )

    # 3. Focos / Incidentes activos precargados para demostración en vivo
    incidents = [
        (
            "INC-2026-001",
            "Columna de Humo PTZ-04 + Alerta Térmica Peñuelas",
            "Reserva Lago Peñuelas, Valparaíso",
            -33.1750,
            -71.5320,
            "Cámara PTZ-04 (IA 94%) + Sensor IOT-VAL-01",
            0.94,
            "Confirmado",
            "Crítico",
            3.8,
            4250,
            34.0,
            "SO -> NE",
            22.0,
            9.5,
            now_iso,
        ),
        (
            "INC-2026-002",
            "Foco Interfaz Urbano-Forestal Santa Juana",
            "Santa Juana, Región del Biobío",
            -37.1850,
            -72.9420,
            "Satélite VIIRS + Sensor IOT-STJ-04",
            0.91,
            "Confirmado",
            "Crítico",
            4.5,
            3180,
            38.0,
            "S -> N",
            26.0,
            8.0,
            recent_iso,
        ),
        (
            "INC-2026-003",
            "Posible Bruma / Neblina Sector Cuesta Mallarauco",
            "Melipilla, Región Metropolitana",
            -33.6340,
            -71.1820,
            "Cámara PTZ-09 (IA 71%)",
            0.71,
            "Anomalía Pendiente",
            "Moderado",
            0.8,
            920,
            19.0,
            "O -> E",
            14.0,
            18.0,
            recent_iso,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO incidents (
            incident_id, title, sector, lat, lng, source, confidence, status, severity,
            area_ha, estimated_population, weather_wind_kmh, weather_wind_dir,
            weather_slope_deg, weather_fuel_moisture, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        incidents,
    )

    # 4. Caché satelital NASA MODIS / VIIRS inicial
    sat_items = [
        ("NASA VIIRS-SNPP", "Reserva Lago Peñuelas, Valparaíso", -33.1762, -71.5305, 368.4, "Alta (92%)", now_iso),
        ("NASA MODIS-Aqua", "Santa Juana, Región del Biobío", -37.1841, -72.9408, 374.9, "Alta (95%)", now_iso),
    ]
    conn.executemany(
        """
        INSERT INTO satellite_cache (source_name, sector, lat, lng, brightness_k, confidence, synced_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        sat_items,
    )

    # 5. Reportes ciudadanos iniciales (anonimizados bajo Ley N° 19.628)
    anon_hash = hashlib.sha256(b"roberto.araya@vecinos.cl::ley19628").hexdigest()[:16].upper()
    reports = [
        (
            "REP-2026-101",
            f"ANON-{anon_hash}",
            "Melipilla - Sector Parcelas",
            -33.6352,
            -71.1835,
            "Columna de humo gris visible detrás del cerro eucaliptos.",
            "evidencia_humo_melipilla.jpg",
            "Pendiente de verificación",
            "forestal",
            0,
            recent_iso,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO citizen_reports (
            report_id, anon_citizen_hash, sector, lat, lng, description, photo_label,
            status, zone_type, synced_from_offline, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        reports,
    )

    # 6. Alerta preventiva inicial para demostración de ciudadano
    initial_poly = json.dumps({
        "type": "Feature",
        "properties": {"incident_id": "INC-2026-001", "sector": "Reserva Lago Peñuelas"},
        "geometry": {
            "type": "Polygon",
            "coordinates": [[
                [-71.552, -33.190], [-71.512, -33.190],
                [-71.512, -33.160], [-71.552, -33.160], [-71.552, -33.190]
            ]]
        }
    })
    conn.execute(
        """
        INSERT INTO mass_alerts (
            alert_id, incident_id, sector, polygon_geojson, message, target_citizens,
            delivered_citizens, delivery_ratio, latency_seconds, clicks_used,
            gateway_used, failover_triggered, official_agencies_notified, issued_by, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "ALT-2026-001",
            "INC-2026-001",
            "Reserva Lago Peñuelas, Valparaíso",
            initial_poly,
            "ALERTA SAE / FIRESAFE: Evacuación preventiva sector Peñuelas Norte por foco forestal confirmado.",
            4250,
            4195,
            0.987,
            1.38,
            3,
            "Pasarela Primaria SMS/Push SAE-Chile",
            0,
            "SENAPRED Valparaíso, CONAF Región V, Cuerpo de Bomberos Valparaíso, Brigada Palma-1",
            "carlos.mendoza@senapred.cl",
            recent_iso,
        ),
    )

    append_audit_log(
        conn,
        "system@firesafe.cl",
        "sistema",
        "INIT_MVP_ENVIRONMENT",
        "database",
        "Inicialización de datos maestros, 4 perfiles RBAC, nodos IoT y SLA 99.9% activo.",
    )
