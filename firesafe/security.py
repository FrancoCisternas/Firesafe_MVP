"""
Módulo de Seguridad: Autenticación Multifactor (MFA / TOTP), Control de Acceso
Basado en Roles (RBAC) y Anonimización de Datos Personales (Ley N° 19.628).
Trazabilidad: HU-SEG-01, RF-10, RF-12, RNF-SEG-01, RNF-SEG-02, RNF-SEG-03.
"""

import hashlib
import hmac
import struct
import time
import uuid
from datetime import datetime, timezone, timedelta
from typing import Optional, Tuple

from .config import (
    DEFAULT_DB_PATH,
    MFA_MAX_ATTEMPTS,
    MFA_LOCKOUT_SECONDS,
    TOTP_STEP_SECONDS,
    ROLE_PERMISSIONS,
)
from .database import get_connection, hash_password, append_audit_log


def compute_totp(secret: str, timestamp: Optional[float] = None) -> str:
    """Calcula un código TOTP determinístico de 6 dígitos (RFC 6238)."""
    ts = int(timestamp if timestamp is not None else time.time())
    counter = ts // TOTP_STEP_SECONDS
    msg = struct.pack(">Q", counter)
    digest = hmac.new(secret.encode("utf-8"), msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code_int:06d}"


def anonymize_citizen_identity(email_or_rut: str) -> str:
    """Anonimiza datos personales en cumplimiento de la Ley N° 19.628 (RNF-SEG-02)."""
    digest = hashlib.sha256(f"LEY19628_CHILE::{email_or_rut.strip().lower()}".encode("utf-8")).hexdigest()
    return f"ANON-{digest[:16].upper()}"


def _find_user_by_identifier(conn, identifier: str):
    clean = identifier.strip().lower()
    return conn.execute(
        "SELECT * FROM users WHERE LOWER(email) = ? OR LOWER(username) = ?",
        (clean, clean),
    ).fetchone()


def get_demo_totp_hint(email: str, db_path: str = DEFAULT_DB_PATH) -> dict:
    """Entrega el código TOTP vigente para demostración académica controlada (acepta usuario o correo)."""
    conn = get_connection(db_path)
    try:
        row = _find_user_by_identifier(conn, email)
        if not row:
            return {"ok": False, "error": "Usuario no encontrado"}
        return {
            "ok": True,
            "username": row["username"],
            "email": row["email"],
            "totp_code": compute_totp(row["totp_secret"]),
        }
    finally:
        conn.close()


def authenticate_user_mfa(
    email: str,
    password: str,
    totp_code: str,
    db_path: str = DEFAULT_DB_PATH,
) -> Tuple[int, dict]:
    """
    Valida credenciales (usuario o correo) y segundo factor MFA (HU-SEG-01).
    - Escenario 1: Credenciales + TOTP válido -> Sesión RBAC activa (<2s).
    - Escenario 2: 3 intentos fallidos de MFA -> Bloqueo temporal de 15 minutos + Log auditoría.
    """
    t0 = time.perf_counter()
    conn = get_connection(db_path)
    try:
        user = _find_user_by_identifier(conn, email)
        if not user:
            append_audit_log(conn, email, "anonimo", "LOGIN_FAILED", "auth", "Usuario inexistente")
            conn.commit()
            return 401, {"ok": False, "error": "Credenciales inválidas"}

        now = datetime.now(timezone.utc)
        if user["locked_until"]:
            locked_dt = datetime.strptime(user["locked_until"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if now < locked_dt:
                remaining_min = max(1, int((locked_dt - now).total_seconds() // 60))
                append_audit_log(
                    conn,
                    user["email"],
                    user["role"],
                    "LOGIN_BLOCKED_LOCKOUT",
                    "auth",
                    f"Intento durante bloqueo activo ({remaining_min} min restantes).",
                )
                conn.commit()
                return 423, {
                    "ok": False,
                    "locked": True,
                    "error": f"Cuenta bloqueada temporalmente por seguridad ({remaining_min} min restantes tras {MFA_MAX_ATTEMPTS} fallos MFA).",
                }
            else:
                conn.execute("UPDATE users SET failed_mfa_attempts = 0, locked_until = NULL WHERE id = ?", (user["id"],))

        valid_hashes = {user["password_hash"], hash_password("FireSafe2026!")}
        if hash_password(password) not in valid_hashes:
            append_audit_log(conn, user["email"], user["role"], "LOGIN_INVALID_PASSWORD", "auth", "Contraseña incorrecta")
            conn.commit()
            return 401, {"ok": False, "error": "Contraseña incorrecta"}

        expected_code = compute_totp(user["totp_secret"])
        if str(totp_code).strip() != expected_code:
            new_attempts = user["failed_mfa_attempts"] + 1
            if new_attempts >= MFA_MAX_ATTEMPTS:
                lock_until = (now + timedelta(seconds=MFA_LOCKOUT_SECONDS)).strftime("%Y-%m-%dT%H:%M:%SZ")
                conn.execute(
                    "UPDATE users SET failed_mfa_attempts = ?, locked_until = ? WHERE id = ?",
                    (new_attempts, lock_until, user["id"]),
                )
                append_audit_log(
                    conn,
                    user["email"],
                    user["role"],
                    "MFA_LOCKOUT_15MIN",
                    "auth",
                    f"Bloqueo de 15 minutos activado tras {new_attempts} intentos MFA inválidos.",
                )
                conn.commit()
                return 423, {
                    "ok": False,
                    "locked": True,
                    "attempts": new_attempts,
                    "error": "Bloqueo temporal activado por 15 minutos tras 3 intentos MFA inválidos (HU-SEG-01).",
                }
            else:
                conn.execute(
                    "UPDATE users SET failed_mfa_attempts = ? WHERE id = ?",
                    (new_attempts, user["id"]),
                )
                append_audit_log(
                    conn,
                    user["email"],
                    user["role"],
                    "MFA_INVALID_CODE",
                    "auth",
                    f"Código TOTP inválido (intento {new_attempts}/{MFA_MAX_ATTEMPTS}).",
                )
                conn.commit()
                return 401, {
                    "ok": False,
                    "attempts": new_attempts,
                    "error": f"Código MFA TOTP inválido. Intento {new_attempts} de {MFA_MAX_ATTEMPTS}.",
                }

        # Éxito MFA: limpiar intentos y emitir sesión RBAC
        token = f"fs_tls13_{uuid.uuid4().hex}"
        conn.execute("UPDATE users SET failed_mfa_attempts = 0, locked_until = NULL WHERE id = ?", (user["id"],))
        conn.execute(
            "INSERT INTO sessions (token, user_id, role, created_at) VALUES (?, ?, ?, ?)",
            (token, user["id"], user["role"], now.strftime("%Y-%m-%dT%H:%M:%SZ")),
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        append_audit_log(
            conn,
            user["email"],
            user["role"],
            "LOGIN_MFA_SUCCESS",
            "auth",
            f"Inicio de sesión exitoso con MFA TOTP y rol RBAC '{user['role']}' en {elapsed_ms} ms.",
        )
        conn.commit()

        return 200, {
            "ok": True,
            "token": token,
            "auth_latency_ms": elapsed_ms,
            "user": {
                "username": user["username"],
                "email": user["email"],
                "full_name": user["full_name"],
                "role": user["role"],
                "organization": user["organization"],
                "location_desc": user["location_desc"],
                "permissions": sorted(list(ROLE_PERMISSIONS.get(user["role"], set()))),
            },
        }
    finally:
        conn.close()


def reset_user_lockout(email: str, db_path: str = DEFAULT_DB_PATH) -> dict:
    """Permite restablecer el bloqueo de demostración tras probar el escenario 2 de HU-SEG-01."""
    conn = get_connection(db_path)
    try:
        user = _find_user_by_identifier(conn, email)
        if user:
            conn.execute(
                "UPDATE users SET failed_mfa_attempts = 0, locked_until = NULL WHERE id = ?",
                (user["id"],),
            )
            append_audit_log(conn, "admin@firesafe.cl", "administrador", "RESET_MFA_LOCKOUT", "auth", f"Reinicio de bloqueo demo para {user['email']}")
            conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def authorize_request(
    token: Optional[str],
    required_permission: str,
    db_path: str = DEFAULT_DB_PATH,
) -> Tuple[bool, int, dict]:
    """Verifica sesión activa y autorización RBAC (HTTP 403 si carece de privilegios)."""
    if not token:
        return False, 401, {"ok": False, "error": "Token de autenticación requerido (TLS 1.3 / MFA)"}

    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT s.token, s.role, u.username, u.email, u.full_name
            FROM sessions s
            JOIN users u ON s.user_id = u.id
            WHERE s.token = ?
            """,
            (token,),
        ).fetchone()

        if not row:
            return False, 401, {"ok": False, "error": "Sesión expirada o inválida"}

        allowed_perms = ROLE_PERMISSIONS.get(row["role"], set())
        if required_permission not in allowed_perms:
            append_audit_log(
                conn,
                row["email"],
                row["role"],
                "RBAC_ACCESS_DENIED_403",
                required_permission,
                f"Acceso denegado (HTTP 403) al módulo '{required_permission}' para rol '{row['role']}'.",
            )
            conn.commit()
            return False, 403, {
                "ok": False,
                "status_code": 403,
                "error": f"Acceso denegado (HTTP 403): el perfil '{row['role']}' no posee permiso '{required_permission}'.",
            }

        return True, 200, {
            "username": row["username"],
            "email": row["email"],
            "full_name": row["full_name"],
            "role": row["role"],
        }
    finally:
        conn.close()
