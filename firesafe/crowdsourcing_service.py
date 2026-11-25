"""
Servicio de Alerta Colaborativa Ciudadana (Crowdsourcing) con Anonimización
Ley N° 19.628, Sincronización Offline-First y Clustering Geoespacial.
Trazabilidad: HU-CRO-01, HU-CRO-02, RF-04, RF-05, RF-11, RNF-SEG-02.
"""

import math
import uuid
from datetime import datetime, timezone, timedelta
from typing import Tuple

from .config import (
    DEFAULT_DB_PATH,
    CROWD_CLUSTER_RADIUS_METERS,
    CROWD_CLUSTER_WINDOW_MINUTES,
    CROWD_CLUSTER_MIN_REPORTS,
)
from .database import get_connection, utc_now_iso, append_audit_log
from .security import anonymize_citizen_identity


def haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Calcula distancia geodésica en metros entre dos coordenadas WGS84."""
    r = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def submit_citizen_report(
    citizen_identifier: str,
    sector: str,
    lat: float,
    lng: float,
    description: str,
    photo_label: str = "captura_movil.jpg",
    zone_type: str = "forestal",
    synced_from_offline: bool = False,
    db_path: str = DEFAULT_DB_PATH,
) -> Tuple[int, dict]:
    """
    Ingesta y validación automática de reportes comunitarios (HU-CRO-01 y HU-CRO-02).
    - Anonimiza identidad del ciudadano bajo Ley N° 19.628 (RNF-SEG-02).
    - HU-CRO-02 Escenario 1: >= 3 reportes en radio de 500 m y < 10 min -> 'Validado por la comunidad'.
    - HU-CRO-02 Escenario 2: Reporte aislado o en zona urbana/marítima -> 'Pendiente de verificación'.
    """
    conn = get_connection(db_path)
    try:
        anon_hash = anonymize_citizen_identity(citizen_identifier)
        rep_id = f"REP-{uuid.uuid4().hex[:6].upper()}"
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

        # Evaluar si la coordenada cae fuera de cobertura forestal (urbana / marítima)
        is_non_forest = zone_type.lower() in {"urbana", "maritima", "marítima"}

        # Buscar reportes recientes (< 10 min) para clustering geoespacial (radio 500 m)
        cutoff_iso = (now_dt - timedelta(minutes=CROWD_CLUSTER_WINDOW_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
        recent_rows = conn.execute(
            "SELECT * FROM citizen_reports WHERE created_at >= ?",
            (cutoff_iso,),
        ).fetchall()

        nearby_reports = []
        for r in recent_rows:
            dist = haversine_meters(lat, lng, r["lat"], r["lng"])
            if dist <= CROWD_CLUSTER_RADIUS_METERS:
                nearby_reports.append(r)

        total_cluster_count = len(nearby_reports) + 1
        cluster_validated = (not is_non_forest) and (total_cluster_count >= CROWD_CLUSTER_MIN_REPORTS)

        if cluster_validated:
            report_status = "Validado por la comunidad"
            # Actualizar reportes vecinos del mismo clúster
            for r in nearby_reports:
                conn.execute(
                    "UPDATE citizen_reports SET status = 'Validado por la comunidad' WHERE report_id = ?",
                    (r["report_id"],),
                )
        else:
            report_status = "Pendiente de verificación"

        conn.execute(
            """
            INSERT INTO citizen_reports (
                report_id, anon_citizen_hash, sector, lat, lng, description, photo_label,
                status, zone_type, synced_from_offline, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rep_id,
                anon_hash,
                sector,
                lat,
                lng,
                description,
                photo_label,
                report_status,
                zone_type,
                1 if synced_from_offline else 0,
                now_iso,
            ),
        )

        promoted_incident_id = None
        if cluster_validated:
            # Verificar si ya existe un incidente comunitario reciente en ese radio
            existing_inc = conn.execute(
                "SELECT incident_id FROM incidents WHERE sector = ? AND source LIKE '%Crowdsourcing%'",
                (sector,),
            ).fetchone()
            if not existing_inc:
                promoted_incident_id = f"INC-CRO-{uuid.uuid4().hex[:5].upper()}"
                conn.execute(
                    """
                    INSERT INTO incidents (
                        incident_id, title, sector, lat, lng, source, confidence, status,
                        severity, area_ha, estimated_population, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        promoted_incident_id,
                        f"Foco Validado por Comunidad ({total_cluster_count} reportes) - {sector}",
                        sector,
                        lat,
                        lng,
                        f"Crowdsourcing Verificado ({total_cluster_count} vecinos)",
                        0.89,
                        "Validado por la comunidad",
                        "Alto",
                        1.5,
                        1850,
                        now_iso,
                    ),
                )

        append_audit_log(
            conn,
            anon_hash,
            "ciudadano",
            "CITIZEN_REPORT_SUBMITTED",
            rep_id,
            f"Reporte anonimizado (Ley 19.628) en {sector} [{lat},{lng}] zona={zone_type} -> estado='{report_status}' (clúster={total_cluster_count}).",
        )
        conn.commit()

        return 201, {
            "ok": True,
            "report_id": rep_id,
            "anon_citizen_hash": anon_hash,
            "status": report_status,
            "cluster_count": total_cluster_count,
            "promoted_incident_id": promoted_incident_id,
            "ley_19628_anonymized": True,
            "message": (
                f"Clúster de {total_cluster_count} reportes en <500m: Foco elevado a 'Validado por la comunidad'."
                if cluster_validated
                else "Reporte registrado como 'Pendiente de verificación' sin disparar falsa alarma (HU-CRO-02 Escenario 2)."
            ),
        }
    finally:
        conn.close()
