"""Reglas de escritura de la descripción AX: fecha, montos, tasas."""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP


def fecha_corta(d: date) -> str:
    """30/11/2026 -> '301126'."""
    return d.strftime("%d%m%y")


def fecha_linea(d: date) -> str:
    """Fecha como se escribe en la línea de AX."""
    return d.strftime("%d/%m/%Y")


def simbolo(moneda: str) -> str:
    return "$" if moneda == "USD" else "S/"


def _sin_ceros(valor: Decimal) -> str:
    texto = format(valor.normalize(), "f")
    return texto


def monto_corto(monto: float, moneda: str) -> str:
    """Monto abreviado: 73,001.71 -> '$73K'; 1,000,000 -> 'S/1M'."""
    valor = Decimal(str(abs(monto)))
    miles = (valor / 1000).quantize(Decimal("1"), ROUND_HALF_UP)
    if miles >= 1000:
        millones = (valor / 1_000_000).quantize(Decimal("0.01"), ROUND_HALF_UP)
        return f"{simbolo(moneda)}{_sin_ceros(millones)}M"
    if miles == 0:
        miles = (valor / 1000).quantize(Decimal("0.1"), ROUND_HALF_UP)
    return f"{simbolo(moneda)}{_sin_ceros(miles)}K"


def tasa(texto: str) -> str:
    """'4.10' -> '4.1'; '2.98' -> '2.98'."""
    return _sin_ceros(Decimal(texto))


def importe(monto: float | None) -> str:
    """Importe para pegar en AX (sin separador de miles)."""
    return "" if monto is None else f"{monto:.2f}"
