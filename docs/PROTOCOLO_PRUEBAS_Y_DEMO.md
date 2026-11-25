# Protocolo de Validación de Requisitos y Guion de Demostración en Vivo (IE 3.1.1 — IE 3.4.1)

## 1. Matriz de Trazabilidad Funcional y No Funcional

| ID | Historia / Requisito | Módulo Backend | Endpoint REST | Escenarios Gherkin Cubiertos |
| :--- | :--- | :--- | :--- | :--- |
| `HU-SEG-01` | Autenticación MFA y RBAC | `firesafe/security.py` | `POST /api/auth/login` | Login MFA exitoso (`200`), bloqueo 15 min tras 3 fallos (`423`), denegación RBAC (`403`) |
| `HU-MON-01` | Detección Cámara PTZ + IA | `firesafe/telemetry_service.py` | `POST /api/ai/ptz-detect` | Confianza $\ge 85\%$ con alarma sonora y bounding box; $60\%-84\%$ a cola pendiente |
| `HU-MON-02` | Telemetría IoT MQTT/JSON | `firesafe/telemetry_service.py` | `POST /api/iot/telemetry` | $>50\,^\circ	ext{C}$ a *Riesgo Severo* en $<2	ext{ s}$; trama $1850\,^\circ	ext{C}$ descartada (`422`) |
| `HU-SAT-01` | Correlación Satelital NASA | `firesafe/telemetry_service.py` | `POST /api/satellite/sync` | Superposición OGC WMS radio $1	ext{ km}$; fallback de caché ante timeout $>10	ext{ s}$ |
| `HU-CRO-01` | Reporte Ciudadano Ley 19.628 | `firesafe/crowdsourcing_service.py` | `POST /api/crowdsourcing/report` | Anonimización `SHA-256`, modo local sin señal (`RF-11`) y sincronización posterior |
| `HU-CRO-02` | Validación por Clúster | `firesafe/crowdsourcing_service.py` | `POST /api/crowdsourcing/report` | $\ge 3$ reportes en $<500	ext{ m}$ y $<10	ext{ min}$ $ightarrow$ *Validado por la comunidad* |
| `HU-SIM-01` | Simulación Propagación 2h/4h | `firesafe/simulation_service.py` | `POST /api/tactical/simulate` | Polígonos `GeoJSON` 2h/4h y contingencia por estación meteorológica offline |
| `HU-SIM-02` | Recomendador Táctico | `firesafe/simulation_service.py` | `POST /api/tactical/simulate` | 3 acciones ordenadas por vidas humanas y advertencia sin capa vegetacional |
| `HU-NOT-01` | Despacho Masivo ($\le 3$ clics) | `firesafe/notification_service.py` | `POST /api/alerts/dispatch` | Entrega $\ge 95\%$ en $<180	ext{ s}$, zona deshabitada y failover pasarela `503` en $<15	ext{ s}$ |
| `HU-GIS-01` | Exportación OGC GeoJSON | `firesafe/notification_service.py` | `GET /api/gis/export` | Descarga `FeatureCollection` `CRS84` y bloqueo de descarga vacía (`404`) |
| `HU-ADM-01` | Salud Nodos IoT y SLA 99,9% | `firesafe/admin_service.py` | `POST /api/admin/node-failover` | Detección caída $>5	ext{ min}$, ticket preventivo y conmutación satelital |
| `RF-12` | Bitácora Inalterable SHA-256 | `firesafe/database.py` | `GET /api/state` | Cadena criptográfica `prev_hash -> entry_hash` en cada operación crítica |
