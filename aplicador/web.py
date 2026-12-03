"""Punto de entrada para la página web (Pyodide)."""

import json

from .lector import leer_libro
from .operaciones import desde_lectura, procesar


def procesar_archivo(ruta: str, cfg_json: str, empresa: str, anio: int,
                     mes: int) -> str:
    cfg = json.loads(cfg_json)
    por_hoja, faltantes = leer_libro(
        ruta, cfg["empresas"][empresa], cfg["color_azul"],
        desde_lectura(anio, mes))
    resultado = procesar(por_hoja, cfg, empresa, anio, mes)
    resultado["hojas_faltantes"] = faltantes
    return json.dumps(resultado, ensure_ascii=False)
