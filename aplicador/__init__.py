"""Genera las líneas de asiento de AX a partir de las operaciones bancarias
marcadas en azul en los Excel de saldos de cada empresa."""

from .lector import leer_libro
from .operaciones import procesar

__all__ = ["leer_libro", "procesar"]
