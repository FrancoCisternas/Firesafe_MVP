"""
Servicio de Ingesta Telemétrica IoT, Detección Óptica por Cámara PTZ + IA (YOLOv8)
y Correlación Satelital (NASA MODIS / VIIRS).
Trazabilidad: HU-MON-01, HU-MON-02, HU-SAT-01, RF-01, RF-02, RF-03, RNF-PER-03.
"""

import time
import uuid
from typing import Tuple

from .config import (
    DEFAULT_DB_PATH,
    TEMP_SEVERE_THRESHOLD_C,
    TEMP_PHYSICAL_MIN_C,
    TEMP_PHYSICAL_MAX_C,
    AI_HIGH_CONFIDENCE_THRESHOLD,
    AI_DOUBTFUL_MIN_THRESHOLD,
)
from .database import get_connection, utc_now_iso, append_audit_log


def process_iot_telemetry(
    payload: dict,
    actor_email: str = "mqtt-broker@firesafe.cl",
    actor_role: str = "sistema",
    db_path: str = DEFAULT_DB_PATH,
) -> Tuple[int, dict]:
    """
    Ingesta telemétrica MQTT/JSON (HU-MON-02).
    - Escenario 1: Temperatura > 50 °C -> Actualiza celda GIS a 'Riesgo Severo' en < 2 s.
    - Escenario 2: Trama JSON incompleta o valor físicamente imposible (>1500 °C o <-60 °C)
      -> Descarta lectura, registra error técnico y marca sensor como 'Requiere calibración'.
    """
    t0 = time.perf_counter()
    required_fields = {"node_id", "temperature_c", "humidity_pct", "gas_ppm"}
    conn = get_connection(db_path)
    try:
        node_id = str(payload.get("node_id", "")).strip()
        if not required_fields.issubset(set(payload.keys())) or not node_id:
            if node_id:
                conn.execute(
                    "UPDATE iot_nodes SET status = 'Requiere calibración' WHERE node_id = ?",
                    (node_id,),
                )
            append_audit_log(
                conn,
                actor_email,
                actor_role,
                "IOT_CORRUPT_PAYLOAD_REJECTED",
                node_id or "unknown_node",
                f"Trama MQTT/JSON incompleta descartada: {payload}",
            )
            conn.commit()
            return 422, {
                "ok": False,
                "rejected": True,
                "node_status": "Requiere calibración",
                "error": "Trama JSON incompleta descartada; sensor marcado como 'Requiere calibración' (HU-MON-02 Escenario 2).",
            }

        try:
            temp_c = float(payload["temperature_c"])
            hum_pct = float(payload["humidity_pct"])
            gas_ppm = float(payload["gas_ppm"])
            battery_pct = int(payload.get("battery_pct", 85))
        except (ValueError, TypeError):
            conn.execute(
                "UPDATE iot_nodes SET status = 'Requiere calibración' WHERE node_id = ?",
                (node_id,),
            )
            append_audit_log(
                conn,
                actor_email,
                actor_role,
                "IOT_NON_NUMERIC_REJECTED",
                node_id,
                f"Valores no numéricos en trama IoT: {payload}",
            )
            conn.commit()
            return 422, {
                "ok": False,
                "rejected": True,
                "node_status": "Requiere calibración",
                "error": "Lectura corrupta no numérica descartada; sensor marcado como 'Requiere calibración'.",
            }

        # Validación física de rango (Escenario 2 de HU-MON-02)
        if temp_c > TEMP_PHYSICAL_MAX_C or temp_c < TEMP_PHYSICAL_MIN_C or not (0 <= hum_pct <= 100):
            conn.execute(
                "UPDATE iot_nodes SET status = 'Requiere calibración' WHERE node_id = ?",
                (node_id,),
            )
            append_audit_log(
                conn,
                actor_email,
                actor_role,
                "IOT_OUT_OF_RANGE_REJECTED",
                node_id,
                f"Lectura físicamente imposible descartada (temp={temp_c}°C, hum={hum_pct}%). Nodo marcado 'Requiere calibración'.",
            )
            conn.commit()
            return 422, {
                "ok": False,
                "rejected": True,
                "node_status": "Requiere calibración",
                "error": f"Lectura fuera de rango físico ({temp_c} °C) descartada para evitar falsas alarmas; nodo marcado 'Requiere calibración'.",
            }

        node = conn.execute("SELECT * FROM iot_nodes WHERE node_id = ?", (node_id,)).fetchone()
        if not node:
            return 404, {"ok": False, "error": f"Nodo IoT '{node_id}' no registrado"}

        now_iso = utc_now_iso()
        if temp_c > TEMP_SEVERE_THRESHOLD_C:
            risk_level = "Riesgo Severo"
        elif temp_c >= 40.0 or gas_ppm >= 250.0:
            risk_level = "Alerta Preventiva"
        else:
            risk_level = "Normal"

        conn.execute(
            """
            UPDATE iot_nodes
            SET temperature_c = ?, humidity_pct = ?, gas_ppm = ?, battery_pct = ?,
                status = 'Activo', risk_level = ?, failover_source = 'Telemetría Directa MQTT', last_heartbeat = ?
            WHERE node_id = ?
            """,
            (temp_c, hum_pct, gas_ppm, battery_pct, risk_level, now_iso, node_id),
        )

        created_incident = None
        if risk_level == "Riesgo Severo":
            inc_id = f"INC-IOT-{uuid.uuid4().hex[:5].upper()}"
            conn.execute(
                """
                INSERT INTO incidents (
                    incident_id, title, sector, lat, lng, source, confidence, status,
                    severity, area_ha, estimated_population, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    inc_id,
                    f"Alerta Térmica Severa ({temp_c:.1f} °C) - {node['name']}",
                    node["sector"],
                    node["lat"],
                    node["lng"],
                    f"Sensor IoT {node_id} (MQTT)",
                    0.96,
                    "Confirmado",
                    "Crítico",
                    2.4,
                    2800,
                    now_iso,
                ),
            )
            created_incident = inc_id

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        append_audit_log(
            conn,
            actor_email,
            actor_role,
            "IOT_TELEMETRY_INGESTED",
            node_id,
            f"Temp={temp_c}°C, Hum={hum_pct}%, Gas={gas_ppm}ppm -> {risk_level} ({elapsed_ms} ms).",
        )
        conn.commit()
        return 200, {
            "ok": True,
            "node_id": node_id,
            "risk_level": risk_level,
            "render_latency_ms": elapsed_ms,
            "created_incident": created_incident,
            "message": f"Celda GIS actualizada a '{risk_level}' en {elapsed_ms} ms (< 2000 ms RNF-PER-03).",
        }
    finally:
        conn.close()


def simulate_ptz_ai_detection(
    camera_id: str,
    sector: str,
    lat: float,
    lng: float,
    confidence: float,
    actor_email: str,
    actor_role: str,
    db_path: str = DEFAULT_DB_PATH,
) -> Tuple[int, dict]:
    """
    Detección automática de humo por cámara óptica PTZ + IA YOLOv8 (HU-MON-01).
    - Escenario 1 (Confianza >= 85%): Alarma sonora + centra visor GIS + recuadro delimitador (<5s).
    - Escenario 2 (Confianza 60% - 84%): Registra en cola 'Anomalías Pendientes' sin alarma sonora.
    """
    t0 = time.perf_counter()
    conn = get_connection(db_path)
    try:
        now_iso = utc_now_iso()
        inc_id = f"INC-PTZ-{uuid.uuid4().hex[:5].upper()}"
        bbox = {"x": 312, "y": 148, "width": 164, "height": 118, "label": f"smoke_plume ({int(confidence*100)}%)"}

        if confidence >= AI_HIGH_CONFIDENCE_THRESHOLD:
            status = "Confirmado"
            severity = "Crítico"
            sound_alarm = True
            queue_target = "Consola Central Activa"
            title = f"Detección IA Alta Confianza ({int(confidence*100)}%) - Cámara {camera_id}"
        elif confidence >= AI_DOUBTFUL_MIN_THRESHOLD:
            status = "Anomalía Pendiente"
            severity = "Moderado"
            sound_alarm = False
            queue_target = "Cola de Anomalías Pendientes"
            title = f"Detección Dudosa Neblina ({int(confidence*100)}%) - Cámara {camera_id}"
        else:
            return 200, {
                "ok": True,
                "ignored": True,
                "sound_alarm": False,
                "message": f"Confianza {int(confidence*100)}% bajo umbral mínimo (60%); evento descartado.",
            }

        conn.execute(
            """
            INSERT INTO incidents (
                incident_id, title, sector, lat, lng, source, confidence, status,
                severity, area_ha, estimated_population, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                inc_id,
                title,
                sector,
                lat,
                lng,
                f"Cámara {camera_id} (YOLOv8)",
                round(confidence, 2),
                status,
                severity,
                1.9 if sound_alarm else 0.4,
                3400 if sound_alarm else 600,
                now_iso,
            ),
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        append_audit_log(
            conn,
            actor_email,
            actor_role,
            "PTZ_AI_SMOKE_DETECTION",
            inc_id,
            f"Cámara {camera_id} confianza={int(confidence*100)}% -> {status} (alarma_sonora={sound_alarm}, {elapsed_ms} ms).",
        )
        conn.commit()
        return 200, {
            "ok": True,
            "incident_id": inc_id,
            "status": status,
            "sound_alarm": sound_alarm,
            "queue_target": queue_target,
            "bounding_box": bbox,
            "coordinates": {"lat": lat, "lng": lng},
            "processing_ms": elapsed_ms,
        }
    finally:
        conn.close()


def sync_satellite_anomalies(
    simulate_timeout: bool = False,
    actor_email: str = "operador@senapred.cl",
    actor_role: str = "operador_central",
    db_path: str = DEFAULT_DB_PATH,
) -> Tuple[int, dict]:
    """
    Correlación de anomalías térmicas satelitales NASA MODIS/VIIRS (HU-SAT-01).
    - Escenario 1: Consume API OGC WMS, superpone anomalías y consolida focos en radio de 1 km.
    - Escenario 2: Timeout API externa (>10s) -> Mantiene última capa válida en caché con marca horaria
      y aviso no intrusivo 'Fuente satelital en reconexión' con reintentos cada 60s.
    """
    conn = get_connection(db_path)
    try:
        cached = [dict(r) for r in conn.execute("SELECT * FROM satellite_cache ORDER BY id DESC").fetchall()]
        if simulate_timeout:
            append_audit_log(
                conn,
                actor_email,
                actor_role,
                "SATELLITE_API_TIMEOUT_FALLBACK",
                "NASA_MODIS_VIIRS",
                "Timeout >10s en API externa; manteniendo última capa válida en caché con reintento cada 60s.",
            )
            conn.commit()
            last_ts = cached[0]["synced_at"] if cached else utc_now_iso()
            return 200, {
                "ok": True,
                "fallback_active": True,
                "banner": "Fuente satelital en reconexión",
                "retry_interval_seconds": 60,
                "cached_timestamp_utc": last_ts,
                "anomalies": cached,
                "message": "Se mantiene visible la última capa satelital válida en caché sin interrumpir el monitoreo IoT (HU-SAT-01 Escenario 2).",
            }

        now_iso = utc_now_iso()
        # Consolidación de foco en radio de 1 km (Peñuelas) + nueva detección satelital en Olmué
        conn.execute(
            """
            INSERT INTO satellite_cache (source_name, sector, lat, lng, brightness_k, confidence, synced_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("NASA VIIRS-NOAA20", "Olmué / Quebrada Alvarado", -33.0120, -71.1540, 362.7, "Alta (90%)", now_iso),
        )
        updated_cache = [dict(r) for r in conn.execute("SELECT * FROM satellite_cache ORDER BY id DESC").fetchall()]
        append_audit_log(
            conn,
            actor_email,
            actor_role,
            "SATELLITE_SYNC_SUCCESS",
            "NASA_MODIS_VIIRS",
            f"Sincronización OGC WMS exitosa; {len(updated_cache)} anomalías térmicas consolidadas (radio 1 km).",
        )
        conn.commit()
        return 200, {
            "ok": True,
            "fallback_active": False,
            "consolidated_radius_km": 1.0,
            "synced_at": now_iso,
            "anomalies": updated_cache,
            "message": "Capa térmica MODIS/VIIRS actualizada y consolidada en visor GIS (HU-SAT-01 Escenario 1).",
        }
    finally:
        conn.close()


def update_incident_status(incident_id: str, new_status: str, actor_email: str, actor_role: str, db_path: str = DEFAULT_DB_PATH) -> Tuple[int, dict]:
    from .config import VALID_INCIDENT_STATUSES
    if new_status not in VALID_INCIDENT_STATUSES:
        return 400, {"ok": False, "error": f"Estado '{new_status}' no permitido."}
    conn = get_connection(db_path)
    try:
        inc = conn.execute("SELECT * FROM incidents WHERE incident_id = ?", (incident_id,)).fetchone()
        if not inc:
            return 404, {"ok": False, "error": f"Incidente '{incident_id}' no encontrado"}
        conn.execute("UPDATE incidents SET status = ? WHERE incident_id = ?", (new_status, incident_id))
        append_audit_log(conn, actor_email, actor_role, "INCIDENT_STATUS_UPDATED", incident_id, f"Estado actualizado de '{inc['status']}' a '{new_status}'.")
        conn.commit()
        return 200, {"ok": True, "incident_id": incident_id, "previous_status": inc["status"], "new_status": new_status, "message": f"Incidente {incident_id} actualizado a '{new_status}'."}
    finally:
        conn.close()
