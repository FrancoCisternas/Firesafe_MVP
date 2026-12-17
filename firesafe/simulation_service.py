"""
Motor de Simulación Predictiva de Propagación del Fuego y Recomendador Táctico.
Genera polígonos envolventes realistas alrededor del foco según velocidad y dirección del viento.
"""

import math
import time
from typing import Tuple

from .config import DEFAULT_DB_PATH
from .database import get_connection, append_audit_log

WIND_AZIMUTH_DEG = {
    "N -> S": 180.0, "S -> N": 0.0, "E -> O": 270.0, "O -> E": 90.0,
    "SO -> NE": 45.0, "NO -> SE": 135.0, "SE -> NO": 315.0, "NE -> SO": 225.0,
}


def _build_wind_propagation_polygon(
    lat0: float,
    lng0: float,
    head_dist_km: float,
    azimuth_deg: float,
    wind_kmh: float,
    num_points: int = 36,
):
    """
    Construye un polígono cerrado (GeoJSON [[lng, lat], ...]) ALREDEDOR del foco (lat0, lng0).
    Modela la envolvente elíptica de propagación de incendios forestales:
      - Frente de avance (head fire) en la dirección del viento (azimuth_deg): head_dist_km.
      - Retroceso (backing fire) en dirección opuesta al viento: proporción menor que disminuye con viento fuerte.
      - Flancos laterales (flanking fire): semi-eje menor dependiente de la relación largo/ancho por viento.
    De esta forma el foco queda siempre envuelto dentro del polígono y la forma se estira según el viento.
    """
    w = max(0.0, float(wind_kmh))
    # Relación largo/ancho realista (1.15 con viento calmo, hasta ~2.8 con viento fuerte)
    length_to_breadth = min(2.8, 1.15 + 0.038 * w)
    # Distancia de retroceso contra el viento (entre 14% y 35% del frente de avance)
    back_ratio = max(0.14, 0.36 - 0.0045 * w)
    back_dist_km = max(0.25, head_dist_km * back_ratio)

    # Elipse orientada a lo largo del eje del viento:
    # semi-eje mayor a = (head + back) / 2, centro desplazado hacia el viento en c = (head - back) / 2
    a = (head_dist_km + back_dist_km) / 2.0
    c = (head_dist_km - back_dist_km) / 2.0
    b = max(0.30, a / length_to_breadth)

    az_rad = math.radians(azimuth_deg)
    cos_az = math.cos(az_rad)  # componente Norte
    sin_az = math.sin(az_rad)  # componente Este
    cos_lat = max(0.2, math.cos(math.radians(lat0)))

    ring = []
    for i in range(num_points):
        theta = (2.0 * math.pi * i) / num_points
        # Coordenadas locales: u = eje del viento (avance), v = eje perpendicular (flancos)
        u = c + a * math.cos(theta)
        v = b * math.sin(theta)

        # Rotar (u, v) a (dnorth_km, deast_km)
        dnorth_km = u * cos_az - v * sin_az
        deast_km = u * sin_az + v * cos_az

        dlat = dnorth_km / 111.0
        dlng = deast_km / (111.0 * cos_lat)
        ring.append([round(lng0 + dlng, 5), round(lat0 + dlat, 5)])

    ring.append(ring[0])
    return ring


def _offset_point(lat0: float, lng0: float, dist_km: float, bearing_deg: float):
    rad = math.radians(bearing_deg)
    dlat = (dist_km * math.cos(rad)) / 111.0
    dlng = (dist_km * math.sin(rad)) / (111.0 * max(0.2, math.cos(math.radians(lat0))))
    return [round(lng0 + dlng, 5), round(lat0 + dlat, 5)]


def run_fire_propagation_and_tactics(
    incident_id: str, wind_kmh: float = None, wind_dir: str = None, slope_deg: float = None,
    fuel_moisture: float = None, weather_station_offline: bool = False, missing_vegetation_map: bool = False,
    actor_email: str = "mauricio.silva@conaf.cl", actor_role: str = "coordinador_tactico", db_path: str = DEFAULT_DB_PATH,
) -> Tuple[int, dict]:
    t0 = time.perf_counter()
    conn = get_connection(db_path)
    try:
        inc = conn.execute("SELECT * FROM incidents WHERE incident_id = ?", (incident_id,)).fetchone()
        if not inc:
            return 404, {"ok": False, "error": f"Incidente '{incident_id}' no encontrado"}

        eff_wind = float(wind_kmh) if wind_kmh is not None else float(inc["weather_wind_kmh"])
        eff_dir = (wind_dir or inc["weather_wind_dir"]).strip()
        eff_slope = float(slope_deg) if slope_deg is not None else float(inc["weather_slope_deg"])
        eff_moisture = float(fuel_moisture) if fuel_moisture is not None else float(inc["weather_fuel_moisture"])

        data_warning = "Simulación con datos estimados (última lectura válida < 60 min / ingreso manual)" if weather_station_offline else None
        slope_factor = 1.0 + (eff_slope / 30.0) * 0.65
        moisture_factor = max(0.55, 1.45 - (eff_moisture / 25.0))
        conservative_multiplier = 1.35 if missing_vegetation_map else 1.0

        spread_speed_kmh = round((0.45 + eff_wind * 0.055) * slope_factor * moisture_factor * conservative_multiplier, 2)
        dist_2h_km = round(spread_speed_kmh * 2.0, 2)
        dist_4h_km = round(spread_speed_kmh * 4.0, 2)
        area_2h_ha = round(float(inc["area_ha"]) + (dist_2h_km ** 2) * 18.5, 1)
        area_4h_ha = round(float(inc["area_ha"]) + (dist_4h_km ** 2) * 24.0, 1)

        lat0, lng0 = float(inc["lat"]), float(inc["lng"])
        azimuth = WIND_AZIMUTH_DEG.get(eff_dir, 45.0)

        poly_2h = _build_wind_propagation_polygon(lat0, lng0, dist_2h_km, azimuth, eff_wind)
        poly_4h = _build_wind_propagation_polygon(lat0, lng0, dist_4h_km, azimuth, eff_wind)

        cone_2h = {
            "type": "Feature",
            "properties": {"horizon": "2 horas", "area_ha": area_2h_ha, "speed_kmh": spread_speed_kmh, "wind_dir": eff_dir},
            "geometry": {"type": "Polygon", "coordinates": [poly_2h]},
        }
        cone_4h = {
            "type": "Feature",
            "properties": {"horizon": "4 horas", "area_ha": area_4h_ha, "speed_kmh": spread_speed_kmh, "wind_dir": eff_dir},
            "geometry": {"type": "Polygon", "coordinates": [poly_4h]},
        }

        # Línea de cortafuego sugerida perpendicular al frente de avance de 2h
        fb_center = _offset_point(lat0, lng0, dist_2h_km * 1.06, azimuth)
        fb_half_span_km = max(0.8, dist_2h_km * 0.36)
        fb_left = _offset_point(fb_center[1], fb_center[0], fb_half_span_km, (azimuth - 90.0) % 360.0)
        fb_right = _offset_point(fb_center[1], fb_center[0], fb_half_span_km, (azimuth + 90.0) % 360.0)
        head_tip_4h = _offset_point(lat0, lng0, dist_4h_km, azimuth)

        tactical_actions = [
            {"priority": 1, "category": "Salvaguarda de Vidas Humanas",
             "title": f"Evacuación preventiva de interfaz habitada ({inc['estimated_population']} residentes en zona < 2h)",
             "detail": f"Habilitar ruta de evacuación primaria perpendicular al vector de viento ({eff_dir}) y asegurar perímetro residencial."},
            {"priority": 2, "category": "Línea de Contención / Cortafuego",
             "title": f"Apertura de cortafuego mecanizado a {round(dist_2h_km + 0.6, 1)} km en flanco de avance",
             "detail": f"Desplegar brigadas helitransportadas y maquinaria pesada aprovechando quiebre topográfico (pendiente {eff_slope:.0f}°)."},
            {"priority": 3, "category": "Protección de Infraestructura Crítica",
             "title": "Resguardo de subestación eléctrica, torres de telecomunicaciones y reservorio de agua",
             "detail": f"Aplicar retardante químico preventivo ante velocidad estimada de {spread_speed_kmh} km/h."},
        ]
        tactical_caution = "Nivel de confianza medio: validar líneas de defensa en terreno (escenario conservador de máxima velocidad aplicado)." if missing_vegetation_map else None

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        append_audit_log(conn, actor_email, actor_role, "FIRE_SIMULATION_AND_TACTICS", incident_id, f"Proyección ({eff_dir}) 2h={area_2h_ha}ha / 4h={area_4h_ha}ha en {elapsed_ms} ms.")
        conn.commit()
        return 200, {
            "ok": True, "incident_id": incident_id, "sector": inc["sector"], "render_latency_ms": elapsed_ms,
            "origin": {"lat": lat0, "lng": lng0},
            "inputs": {"wind_kmh": eff_wind, "wind_dir": eff_dir, "slope_deg": eff_slope, "fuel_moisture_pct": eff_moisture, "azimuth_deg": azimuth},
            "projection": {
                "spread_speed_kmh": spread_speed_kmh, "distance_2h_km": dist_2h_km, "distance_4h_km": dist_4h_km,
                "area_2h_ha": area_2h_ha, "area_4h_ha": area_4h_ha, "population_at_risk": inc["estimated_population"],
                "cone_2h_geojson": cone_2h, "cone_4h_geojson": cone_4h,
                "firebreak_line": [fb_left, fb_center, fb_right],
                "wind_vector": [[round(lng0, 5), round(lat0, 5)], head_tip_4h],
            },
            "data_warning": data_warning, "tactical_caution": tactical_caution, "tactical_actions": tactical_actions,
        }
    finally:
        conn.close()
