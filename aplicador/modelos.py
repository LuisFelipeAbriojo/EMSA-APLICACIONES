from dataclasses import dataclass, field, asdict
from datetime import date


@dataclass
class Movimiento:
    """Una fila de movimiento de una hoja bancaria del Excel."""

    hoja: str
    fila: int
    fecha: date
    concepto: str
    debe: float  # entra dinero a la cuenta
    haber: float  # sale dinero de la cuenta
    codigo: str | None  # número de lote AX (si ya está aplicada)
    azul: bool  # pintada con el color del usuario

    @property
    def monto(self) -> float:
        return self.debe or self.haber

    @property
    def es_entrada(self) -> bool:
        return self.debe > 0


@dataclass
class Linea:
    fecha: str
    empresa: str
    tipo_cuenta: str  # "Banco" o "Contabilidad"
    cuenta: str
    descripcion: str
    debito: float | None = None
    credito: float | None = None
    tipo_tr: str = ""
    nombre: str = ""
    falta_cuenta: bool = False
    falta_empresa: bool = False
    monto_manual: bool = False  # el monto lo pone el usuario (dif. de cambio)
    nota: str = ""


@dataclass
class Asiento:
    tipo: str
    descripcion: str
    lineas: list[Linea]
    origen: list[dict] = field(default_factory=list)  # filas del Excel
    avisos: list[str] = field(default_factory=list)
    manual: str | None = None  # id de la clasificación hecha a mano

    def a_dict(self) -> dict:
        return asdict(self)
