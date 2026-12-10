"""Lectura de las hojas bancarias del Excel de una empresa."""

import re
from datetime import date

from .modelos import Movimiento
from .xlsx import Libro, indice_columna, serial_a_fecha

ENCABEZADOS = {"FECHA", "CONCEPTO", "DEBE", "HABER", "SALDO"}
OBLIGATORIOS = {"FECHA", "CONCEPTO", "DEBE", "HABER"}
# Otros títulos que significan lo mismo (p. ej. ELSA).
ALIAS = {"DESCRIPCION DE TRANSACCION": "CONCEPTO", "DESCRIPCIÓN DE TRANSACCIÓN": "CONCEPTO"}
FILAS_BUSQUEDA_ENCABEZADO = 20
# El código AX puede estar en cualquiera de estas columnas a la derecha de
# SALDO: durante unos meses se usó una para el N° de operación del banco.
COLUMNAS_TRAS_SALDO = 3
SERIAL_MIN, SERIAL_MAX = 30000, 80000  # fechas entre 1982 y 2119


def _texto(valor) -> str:
    return str(valor).strip().upper() if valor is not None else ""


def _numero(valor) -> float:
    if valor is None or valor == "":
        return 0.0
    try:
        return round(float(valor), 2)
    except (TypeError, ValueError):
        return 0.0


def patron_codigo(prefijo: str | None):
    """Un código AX es el prefijo del lote seguido de números (OSAC-123,
    RM1129..., T123085605). Sin prefijo, vale cualquier texto."""
    if not prefijo:
        return None
    base = re.escape(prefijo.strip().rstrip("-").upper())
    return re.compile(rf"^{base}\s*-?\s*\d+$")


def leer_hoja(libro: Libro, nombre: str, color_azul: str, desde: date,
              col_codigo: str | None = None,
              prefijo: str | None = None) -> list[Movimiento]:
    movimientos = []
    columnas = None
    cols_codigo: list[int] = []
    es_codigo = patron_codigo(prefijo)
    serial_desde = (desde - date(1899, 12, 30)).days

    for n_fila, celdas in libro.filas(nombre):
        if columnas is None:
            if n_fila > FILAS_BUSQUEDA_ENCABEZADO:
                break
            encontradas = {}
            col_ax = None
            for col, (valor, _) in sorted(celdas.items()):
                titulo = _texto(valor)
                titulo = ALIAS.get(titulo, titulo)
                if titulo in ENCABEZADOS and titulo not in encontradas:
                    encontradas[titulo] = col
                elif col_ax is None and "AX" in titulo.replace("/", " ").split():
                    col_ax = col  # columna titulada "AX" o "SAP / AX"
            if OBLIGATORIOS <= encontradas.keys():
                columnas = encontradas
                if col_codigo:
                    cols_codigo = [indice_columna(col_codigo.upper())]
                else:
                    if col_ax is not None:
                        cols_codigo.append(col_ax)
                    if "SALDO" in columnas:
                        s = columnas["SALDO"]
                        cols_codigo += [c for c in range(s + 1, s + 1 + COLUMNAS_TRAS_SALDO)
                                        if c not in cols_codigo]
                    if es_codigo is None:
                        cols_codigo = cols_codigo[:1]  # sin prefijo, solo la primera
                ultima = max([*columnas.values(), *cols_codigo])
            continue

        fecha = celdas.get(columnas["FECHA"], (None, None))[0]
        if not isinstance(fecha, float) or not SERIAL_MIN < fecha < SERIAL_MAX:
            continue
        if fecha < serial_desde:
            continue

        def valor(i):
            return celdas.get(i, (None, None))[0] if i is not None else None

        debe = _numero(valor(columnas["DEBE"]))
        haber = _numero(valor(columnas["HABER"]))
        if not debe and not haber:
            continue
        codigo = None
        for i in cols_codigo:
            v = valor(i)
            if not isinstance(v, str) or not v.strip():
                continue  # un número suelto (N° de operación) no es un lote AX
            if es_codigo is None or es_codigo.match(v.strip().upper()):
                codigo = v.strip()
                break
        azul = any(color == color_azul for col, (_, color) in celdas.items()
                   if col <= ultima)
        movimientos.append(Movimiento(
            hoja=nombre,
            fila=n_fila,
            fecha=serial_a_fecha(fecha).date(),
            concepto=" ".join(str(valor(columnas["CONCEPTO"]) or "").split()),
            debe=debe,
            haber=haber,
            codigo=codigo,
            azul=azul,
        ))
    return movimientos


def leer_libro(fuente, cfg_empresa: dict, color_azul: str,
               desde: date) -> tuple[dict[str, list[Movimiento]], list[str]]:
    """Lee solo las hojas configuradas para la empresa.

    Devuelve los movimientos por hoja y la lista de hojas configuradas que no
    se encontraron en el archivo.
    """
    libro = Libro(fuente)
    try:
        configuradas = cfg_empresa["hojas"]
        faltantes = [h for h in configuradas if h not in libro.hojas]
        por_hoja = {}  # en el mismo orden que las pestañas del Excel
        for nombre in libro.hojas:
            if nombre in configuradas:
                por_hoja[nombre] = leer_hoja(
                    libro, nombre, color_azul, desde,
                    configuradas[nombre].get("col_codigo"),
                    cfg_empresa.get("prefijo_lote"))
        return por_hoja, faltantes
    finally:
        libro.close()
