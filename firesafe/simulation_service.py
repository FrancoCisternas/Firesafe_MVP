"""
Motor de Simulación Predictiva de Propagación del Fuego y Recomendador Táctico.
Trazabilidad: HU-SIM-01, HU-SIM-02, RF-07, RF-08, RNF-POR-01.
"""

import math
import time
from typing import Tuple

from .config import DEFAULT_DB_PATH
from .database import get_connection, append_audit_log


def run_fire_propagation_and_tactics(
    incident_id: str,
    wind_kmh: float = None,
    wind_dir: str = None,
    slope_deg: float = None,
    fuel_moisture: float = None,
    weather_station_offline: bool = False,
    missing_vegetation_map: bool = False,
    actor_email: str = "mauricio.silva@conaf.cl",
    actor_role: str = "coordinador_tactico",
    db_path: str = DEFAULT_DB_PATH,
) -> Tuple[int, dict]:
    """
    Calcula la proyección predictiva a 2 y 4 horas (HU-SIM-01) y genera las
    3 acciones tácticas priorizadas por salvaguarda de vidas humanas (HU-SIM-02).
    """
    t0 = time.perf_counter()
    conn = get_connection(db_path)
    try:
        inc = conn.execute("SELECT * FROM incidents WHERE incident_id = ?", (incident_id,)).fetchone()
        if not inc:
            return 404, {"ok": False, "error": f"Incidente '{incident_id}' no encontrado"}

        # HU-SIM-01 Escenario 2: Si estación meteorológica está fuera de línea, usa últimos datos válidos (<60 min) o estimados
        eff_wind = float(wind_kmh) if wind_kmh is not None else float(inc["weather_wind_kmh"])
        eff_dir = wind_dir or inc["weather_wind_dir"]
        eff_slope = float(slope_deg) if slope_deg is not None else float(inc["weather_slope_deg"])
        eff_moisture = float(fuel_moisture) if fuel_moisture is not None else float(inc["weather_fuel_moisture"])

        data_warning = None
        if weather_station_offline:
            data_warning = "Simulación con datos estimados (última lectura válida < 60 min / ingreso manual)"

        # Modelo físico simplificado de propagación (Rothermel adaptado a viento y pendiente)
        slope_factor = 1.0 + (eff_slope / 30.0) * 0.65
        moisture_factor = max(0.55, 1.45 - (eff_moisture / 25.0))
        conservative_multiplier = 1.35 if missing_vegetation_map else 1.0

        spread_speed_kmh = round(
            (0.45 + eff_wind * 0.055) * slope_factor * moisture_factor * conservative_multiplier,
            2,
        )
        dist_2h_km = round(spread_speed_kmh * 2.0, 2)
        dist_4h_km = round(spread_speed_kmh * 4.0, 2)

        area_2h_ha = round(float(inc["area_ha"]) + (dist_2h_km ** 2) * 18.5, 1)
        area_4h_ha = round(float(inc["area_ha"]) + (dist_4h_km ** 2) * 24.0, 1)

        # Generar polígonos GeoJSON de cono de avance a 2h y 4h
        lat0, lng0 = float(inc["lat"]), float(inc["lng"])
        dlat_2h = dist_2h_km * 0.009
        dlng_2h = dist_2h_km * 0.011
        dlat_4h = dist_4h_km * 0.009
        dlng_4h = dist_4h_km * 0.011

        cone_2h = {
            "type": "Feature",
            "properties": {"horizon": "2 horas", "area_ha": area_2h_ha, "speed_kmh": spread_speed_kmh},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[
                    [lng0, lat0],
                    [lng0 + dlng_2h * 0.5, lat0 + dlat_2h],
                    [lng0 + dlng_2h * 1.2, lat0 + dlat_2h * 0.6],
                    [lng0, lat0],
                ]],
            },
        }
        cone_4h = {
            "type": "Feature",
            "properties": {"horizon": "4 horas", "area_ha": area_4h_ha, "speed_kmh": spread_speed_kmh},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[
                    [lng0, lat0],
                    [lng0 + dlng_4h * 0.5, lat0 + dlat_4h],
                    [lng0 + dlng_4h * 1.2, lat0 + dlat_4h * 0.6],
                    [lng0, lat0],
                ]],
            },
        }

        # HU-SIM-02: 3 acciones tácticas ordenadas por salvaguarda de vidas humanas
        tactical_actions = [
            {
                "priority": 1,
                "category": "Salvaguarda de Vidas Humanas",
                "title": f"Evacuación preventiva de interfaz habitada ({inc['estimated_population']} residentes en cono < 2h)",
                "detail": f"Habilitar ruta de evacuación primaria perpendicular al vector de viento ({eff_dir}) y asegurar perímetro residencial.",
            },
            {
                "priority": 2,
                "category": "Línea de Contención / Cortafuego",
                "title": f"Apertura de cortafuego mecanizado a {round(dist_2h_km + 0.6, 1)} km en flanco de avance",
                "detail": f"Desplegar brigadas helitransportadas y maquinaria pesada aprovechando quiebre topográfico (pendiente {eff_slope:.0f}°).",
            },
            {
                "priority": 3,
                "category": "Protección de Infraestructura Crítica",
                "title": "Resguardo de subestación eléctrica, torres de telecomunicaciones y reservorio de agua",
                "detail": f"Aplicar retardante químico preventivo ante velocidad estimada de {spread_speed_kmh} km/h.",
            },
        ]

        tactical_caution = None
        if missing_vegetation_map:
            tactical_caution = "Nivel de confianza medio: validar líneas de defensa en terreno (escenario conservador de máxima velocidad aplicado)."

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        append_audit_log(
            conn,
            actor_email,
            actor_role,
            "FIRE_SIMULATION_AND_TACTICS",
            incident_id,
            f"Proyección 2h={area_2h_ha}ha / 4h={area_4h_ha}ha (vel={spread_speed_kmh}km/h) en {elapsed_ms} ms.",
        )
        conn.commit()

        return 200, {
            "ok": True,
            "incident_id": incident_id,
            "sector": inc["sector"],
            "render_latency_ms": elapsed_ms,
            "inputs": {
                "wind_kmh": eff_wind,
                "wind_dir": eff_dir,
                "slope_deg": eff_slope,
                "fuel_moisture_pct": eff_moisture,
            },
            "projection": {
                "spread_speed_kmh": spread_speed_kmh,
                "distance_2h_km": dist_2h_km,
                "distance_4h_km": dist_4h_km,
                "area_2h_ha": area_2h_ha,
                "area_4h_ha": area_4h_ha,
                "population_at_risk": inc["estimated_population"],
                "cone_2h_geojson": cone_2h,
                "cone_4h_geojson": cone_4h,
            },
            "data_warning": data_warning,
            "tactical_caution": tactical_caution,
            "tactical_actions": tactical_actions,
        }
    finally:
        conn.close()
