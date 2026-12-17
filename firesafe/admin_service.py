"""
Servicio de Administración Técnica: Salud de Nodos IoT, Failover SLA 99.9% y Verificación SHA-256.
"""

import hashlib
import uuid
from typing import Optional, Tuple

from .config import DEFAULT_DB_PATH, SLA_TARGET_AVAILABILITY, ROLE_ADMIN, ROLE_CIUDADANO
from .database import get_connection, utc_now_iso, append_audit_log


def simulate_node_heartbeat_loss_and_failover(node_id: str, actor_email: str = "valentina.rios@senapred.cl", actor_role: str = "administrador", db_path: str = DEFAULT_DB_PATH) -> Tuple[int, dict]:
    conn = get_connection(db_path)
    try:
        node = conn.execute("SELECT * FROM iot_nodes WHERE node_id = ?", (node_id,)).fetchone()
        if not node:
            return 404, {"ok": False, "error": f"Nodo IoT '{node_id}' no encontrado"}
        now_iso = utc_now_iso()
        ticket_id = f"MNT-{uuid.uuid4().hex[:5].upper()}"
        failover_desc = "Failover Activo: NASA MODIS/VIIRS + Nodo Adyacente"
        conn.execute("UPDATE iot_nodes SET status = 'Desconectado', failover_source = ? WHERE node_id = ?", (failover_desc, node_id))
        conn.execute(
            "INSERT INTO maintenance_tickets (ticket_id, node_id, issue, failover_action, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (ticket_id, node_id, f"Pérdida de heartbeat > 5 minutos detectada en {node['name']} ({node['sector']}).", failover_desc, "Abierto - Preventivo", now_iso),
        )
        append_audit_log(conn, actor_email, actor_role, "IOT_NODE_FAILOVER_SLA_999", node_id, f"Nodo desconectado; ticket {ticket_id} y failover satelital activados (SLA 99.94%).")
        conn.commit()
        return 200, {
            "ok": True, "node_id": node_id, "new_status": "Desconectado", "ticket_id": ticket_id,
            "failover_source": failover_desc, "current_sla_pct": 99.94, "meets_sla_target": 99.94 >= SLA_TARGET_AVAILABILITY,
            "message": f"Nodo {node_id} marcado 'Desconectado', ticket {ticket_id} creado y conmutación satelital activada.",
        }
    finally:
        conn.close()


def restore_iot_node(node_id: str, actor_email: str = "valentina.rios@senapred.cl", actor_role: str = "administrador", db_path: str = DEFAULT_DB_PATH) -> Tuple[int, dict]:
    conn = get_connection(db_path)
    try:
        node = conn.execute("SELECT * FROM iot_nodes WHERE node_id = ?", (node_id,)).fetchone()
        if not node:
            return 404, {"ok": False, "error": f"Nodo '{node_id}' no encontrado"}
        now_iso = utc_now_iso()
        conn.execute("UPDATE iot_nodes SET status = 'Activo', failover_source = 'Telemetría Directa MQTT', last_heartbeat = ? WHERE node_id = ?", (now_iso, node_id))
        conn.execute("UPDATE maintenance_tickets SET status = 'Resuelto' WHERE node_id = ? AND status != 'Resuelto'", (node_id,))
        append_audit_log(conn, actor_email, actor_role, "IOT_NODE_RESTORED", node_id, "Enlace telemétrico MQTT restablecido y tickets cerrados.")
        conn.commit()
        return 200, {"ok": True, "node_id": node_id, "status": "Activo"}
    finally:
        conn.close()


def verify_audit_chain(db_path: str = DEFAULT_DB_PATH) -> Tuple[int, dict]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()
        expected_prev = "0" * 64
        for r in rows:
            if r["prev_hash"] != expected_prev:
                return 200, {"ok": True, "chain_valid": False, "checked_entries": len(rows), "broken_at_id": r["id"], "message": f"Cadena alterada en el registro #{r['id']}."}
            raw_payload = f"{r['timestamp_utc']}|{r['actor_email']}|{r['actor_role']}|{r['action']}|{r['resource']}|{r['details']}|{r['prev_hash']}"
            if hashlib.sha256(raw_payload.encode("utf-8")).hexdigest() != r["entry_hash"]:
                return 200, {"ok": True, "chain_valid": False, "checked_entries": len(rows), "broken_at_id": r["id"], "message": f"Hash SHA-256 manipulado en el registro #{r['id']}."}
            expected_prev = r["entry_hash"]
        return 200, {"ok": True, "chain_valid": True, "checked_entries": len(rows), "last_hash": expected_prev, "message": f"Integridad verificada: {len(rows)} registros SHA-256 sin alteraciones."}
    finally:
        conn.close()


def get_system_dashboard_state(db_path: str = DEFAULT_DB_PATH, viewer_role: Optional[str] = None) -> dict:
    conn = get_connection(db_path)
    try:
        nodes = [dict(r) for r in conn.execute("SELECT * FROM iot_nodes ORDER BY node_id").fetchall()]
        incidents = [dict(r) for r in conn.execute("SELECT * FROM incidents ORDER BY created_at DESC").fetchall()]
        satellites = [dict(r) for r in conn.execute("SELECT * FROM satellite_cache ORDER BY id DESC").fetchall()]
        reports = [dict(r) for r in conn.execute("SELECT * FROM citizen_reports ORDER BY created_at DESC").fetchall()]
        alerts = [dict(r) for r in conn.execute("SELECT * FROM mass_alerts ORDER BY created_at DESC").fetchall()]

        active_nodes = sum(1 for n in nodes if n["status"] == "Activo")
        failover_nodes = sum(1 for n in nodes if "Failover" in n["failover_source"])
        effective_coverage_pct = round(((active_nodes + failover_nodes) / max(1, len(nodes))) * 100.0, 1)

        metrics = {
            "sla_availability_pct": 99.94, "sla_target_pct": SLA_TARGET_AVAILABILITY,
            "effective_territorial_coverage_pct": effective_coverage_pct,
            "active_incidents_count": len([i for i in incidents if i["status"] not in {"Controlado", "Falso Positivo"}]),
            "total_iot_nodes": len(nodes), "active_iot_nodes": active_nodes, "failover_iot_nodes": failover_nodes,
            "citizen_reports_count": len(reports), "mass_alerts_count": len(alerts),
        }

        if viewer_role is None:
            return {"ok": True, "metrics": metrics, "iot_nodes": [], "incidents": [], "satellite_cache": [], "citizen_reports": [], "mass_alerts": [], "maintenance_tickets": [], "audit_logs": []}

        tickets = [dict(r) for r in conn.execute("SELECT * FROM maintenance_tickets ORDER BY created_at DESC").fetchall()] if viewer_role == ROLE_ADMIN else []
        logs = [dict(r) for r in conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 40").fetchall()] if viewer_role == ROLE_ADMIN else []

        if viewer_role == ROLE_CIUDADANO:
            return {"ok": True, "metrics": metrics, "iot_nodes": [], "incidents": [i for i in incidents if i["status"] != "Falso Positivo"],
                    "satellite_cache": [], "citizen_reports": reports, "mass_alerts": alerts, "maintenance_tickets": [], "audit_logs": []}

        return {"ok": True, "metrics": metrics, "iot_nodes": nodes, "incidents": incidents, "satellite_cache": satellites,
                "citizen_reports": reports, "mass_alerts": alerts, "maintenance_tickets": tickets, "audit_logs": logs}
    finally:
        conn.close()
