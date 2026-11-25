# FireSafe MVP v2.0 — Plataforma Integral de Detección Temprana, Modelamiento Predictivo y Alerta Comunitaria ante Incendios Forestales

Prototipo funcional desplegable construido para **SENAPRED, CONAF, Bomberos de Chile y Municipalidades**, alineado con las normativas vigentes en Chile (**Ley N° 21.364**, **Ley N° 19.628** sobre protección de datos personales y estándar **ISO/IEC 27001**).

## 1. Credenciales de Acceso Multi-Perfil (MFA TOTP + RBAC)

Cada perfil operativo cuenta con su **propio usuario, contraseña individual, rol RBAC y espacio de trabajo personalizado**:

| Perfil / Rol RBAC | Usuario (`username`) | Correo Institucional | Contraseña | Vista y Capacidades Habilitadas |
| :--- | :--- | :--- | :--- | :--- |
| **Operador de Central** | `cmendoza` | `carlos.mendoza@senapred.cl` | `Operador2026!` | Sala Central SENAPRED: Cámaras PTZ + IA, Satélite NASA MODIS/VIIRS, Despacho Masivo SAE ($\le 3$ clics, PIN `2026`) y Exportación OGC GeoJSON. |
| **Coordinador Táctico** | `msilva` | `mauricio.silva@conaf.cl` | `Tactico2026!` | Puesto de Mando CONAF: Simulador de propagación (conos 2h/4h), maniobras priorizadas por vidas humanas y despliegue de brigadas. |
| **Ciudadano / Residente** | `raraya` | `roberto.araya@vecinos.cl` | `Ciudadano2026!` | Portal Comunitario: Mapa vecinal interactivo, reportes con anonimización `SHA-256` (Ley 19.628), cola Offline-First (`RF-11`) y bloqueo RBAC (`HTTP 403`). |
| **Administrador Sistema** | `vrios` | `valentina.rios@senapred.cl` | `Admin2026!` | Centro NOC: Ingesta IoT MQTT (`<2s`), salud de nodos, failover automático satelital (`SLA >= 99.9%`) y bitácora inmutable `SHA-256`. |

> **Nota sobre MFA (`HU-SEG-01`):** El sistema valida contraseña + código **TOTP RFC 6238** de 6 dígitos (o permite usar el botón *"Acceso Directo"* en cada tarjeta de usuario durante la demostración). Tras 3 intentos fallidos consecutivos bloquea la cuenta por 15 minutos (`HTTP 423`).

## 2. Ejecución Rápida (Sin Dependencias Externas)

El servidor utiliza únicamente la librería estándar de Python 3 (`http.server` + `sqlite3`), sin necesidad de instalar paquetes adicionales:

```bash
cd FireSafe_MVP
python3 app.py
```

Abrir en el navegador: **http://localhost:8000**

## 3. Ejecución de Pruebas Automatizadas (Unitarias, Integración y Seguridad)

```bash
cd FireSafe_MVP
python3 -m unittest discover -s tests -v
```


## 4. Trazabilidad con el Product Backlog (Sprint 1)

| ID Historia | Descripción | Módulos / Evidencia |
| :--- | :--- | :--- |
| **HU-SEG-01** | Control de acceso y vistas por perfil | `app.py`, `firesafe/`, `static/` |
| **HU-MON-01** | Monitoreo y telemetría térmica en tiempo real | `app.py`, `firesafe/`, `tests/` |
| **HU-NOT-01** | Generación y despacho de alertas tempranas | `firesafe/`, `tests/` |
