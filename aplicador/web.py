"""Punto de entrada para la página web (Pyodide)."""

import json

from .bancos import actualizar, leer_banco
from .lector import leer_libro
from .operaciones import desde_lectura, procesar
from .xlsx import Libro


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


def registro_excel(filas_json: str, formato: str = "hoja") -> bytes:
    """Registro de overnights (lista de filas) como archivo .xlsx, con las
    columnas de la hoja OVERNIGHT ("hoja") o de la base 2027 ("base")."""
    from .xlsx_escritor import base_xlsx, registro_xlsx
    escribir = base_xlsx if formato == "base" else registro_xlsx
    return escribir(json.loads(filas_json))


# ------------------------------------------------------- actualizar bancos
_cuentas: list = []
_libros: dict = {}


def bancos_limpiar() -> None:
    for libro in _libros.values():
        libro.close()
    _cuentas.clear()
    _libros.clear()


def bancos_agregar(ruta: str, nombre: str, empresa: str | None) -> str:
    """Suma un archivo del banco o el Excel de una empresa (según el contenido).
    `ruta` tiene que seguir existiendo hasta comparar."""
    cuenta = leer_banco(ruta)
    if cuenta:
        cuenta.archivos = [nombre]
        _cuentas.append(cuenta)
        return json.dumps({"tipo": "banco", "movs": len(cuenta.movs)})
    if not empresa:
        return json.dumps({"tipo": None})
    if empresa in _libros:
        _libros[empresa].close()
    _libros[empresa] = Libro(ruta)
    return json.dumps({"tipo": "empresa"})


def bancos_comparar(cfg_json: str, asignadas_json: str = "{}") -> str:
    resultado = actualizar(_cuentas, _libros, json.loads(cfg_json),
                           json.loads(asignadas_json))
    return json.dumps(resultado, ensure_ascii=False)
