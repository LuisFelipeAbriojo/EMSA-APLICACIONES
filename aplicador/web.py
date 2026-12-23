"""Punto de entrada para la página web (Pyodide)."""

import json

from .lector import leer_libro
from .operaciones import desde_lectura, procesar


# Lo último leído de cada Excel, para recalcular al clasificar una fila a mano
# sin volver a leer el archivo.
_leidos: dict[tuple[str, int, int], tuple] = {}


def procesar_archivo(ruta: str, cfg_json: str, empresa: str, anio: int,
                     mes: int, manuales_json: str = "[]") -> str:
    cfg = json.loads(cfg_json)
    _leidos[(empresa, anio, mes)] = leer_libro(
        ruta, cfg["empresas"][empresa], cfg["color_azul"],
        desde_lectura(anio, mes))
    return recalcular(cfg_json, empresa, anio, mes, manuales_json)


def recalcular(cfg_json: str, empresa: str, anio: int, mes: int,
               manuales_json: str = "[]") -> str:
    por_hoja, faltantes = _leidos[(empresa, anio, mes)]
    resultado = procesar(por_hoja, json.loads(cfg_json), empresa, anio, mes,
                         json.loads(manuales_json))
    resultado["hojas_faltantes"] = faltantes
    return json.dumps(resultado, ensure_ascii=False)


def registro_excel(filas_json: str) -> bytes:
    """Registro de overnights (lista de filas) como archivo .xlsx."""
    from .xlsx_escritor import registro_xlsx
    return registro_xlsx(json.loads(filas_json))
