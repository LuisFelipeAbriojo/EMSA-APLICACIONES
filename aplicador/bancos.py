"""Actualizar bancos: qué movimientos del banco faltan en las hojas.

Lee lo que se descarga del BCP (últimos movimientos e históricos) y del BBVA
(ci00_excel, que en realidad es una página HTML), busca la hoja de cada cuenta
por el número que está arriba en la propia hoja y separa lo que ya está de lo
nuevo.

En cada hoja, una línea roja divide lo real (arriba) de lo pendiente o futuro
(abajo). Lo nuevo va encima de la línea; el saldo de la línea es el que tiene
que coincidir con el del banco.
"""

import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from html.parser import HTMLParser
from itertools import combinations

from .lector import ALIAS, ENCABEZADOS, OBLIGATORIOS, SERIAL_MAX, SERIAL_MIN, _numero, _texto
from .xlsx import Libro, serial_a_fecha

DIAS_FECHA_DISTINTA = 5  # la hoja puede tener otra fecha que el banco
DIAS_PENDIENTE = 20
TOLERANCIA_COMISION = 100.0
CENTAVOS = 0.04  # redondeos de las hojas; menos que el ITF más chico (0.05)
DIAS_OBSERVADO = 10
MAX_BLOQUE = 800  # más que eso es un archivo de hace semanas
MAX_DUDOSOS = 20  # para probar combinaciones contra el saldo


@dataclass
class MovBanco:
    fecha: date
    glosa: str
    debe: float  # entra
    haber: float  # sale (en un abono del BBVA, su ITF)
    operacion: str = ""
    valor: date | None = None  # BBVA: desde cuándo cuenta el dinero

    @property
    def entra(self) -> bool:
        return self.debe > 0

    @property
    def monto(self) -> float:
        return self.debe or self.haber

    @property
    def neto(self) -> float:
        return round(self.debe - self.haber, 2)


@dataclass
class Cuenta:
    banco: str
    numero: str
    empresa: str
    moneda: str  # USD o PEN
    saldo: float | None
    movs: list[MovBanco]
    archivos: list[str] = field(default_factory=list)
    disponible: float | None = None  # BBVA: contable menos lo retenido
    hoy: date | None = None  # día en que se descargó
    historico: bool = False


@dataclass
class FilaHoja:
    fila: int
    fecha: date | None
    concepto: str
    debe: float
    haber: float
    saldo: float | None
    operacion: str = ""
    otras: dict[int, str] = field(default_factory=dict)  # demás columnas con datos
    pintada: bool = False

    entra = MovBanco.entra
    monto = MovBanco.monto


# ------------------------------------------------------ pagos observados (O/B)
# Un cheque de otro banco entra al saldo contable pero no está disponible hasta
# el canje, y puede rechazarse. Mientras tanto, en la hoja el HABER lleva el
# mismo monto que el DEBE para que no sume; al liberarse se borra. El ITF se cobra
# igual, esté disponible o no, y va siempre en su propia fila, la siguiente.
RE_OBSERVADO = re.compile(r"\bO/B\s*$")
RE_RECHAZO = re.compile(r"\bO/B\b|DEVOL|DEVUEL|RECHAZ|EXTORN")
FERIADOS = {(1, 1), (5, 1), (6, 29), (7, 23), (7, 28), (7, 29), (8, 6), (8, 30),
            (10, 8), (11, 1), (12, 8), (12, 9), (12, 25)}  # los de fecha fija


def siguiente_habil(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5 or (d.month, d.day) in FERIADOS:
        d += timedelta(days=1)
    return d


def _es_observable(m) -> bool:
    return m.entra and bool(RE_OBSERVADO.search(_norm(m.glosa if isinstance(m, MovBanco)
                                                     else m.concepto)))


def _neutra(f: "FilaHoja") -> bool:
    """Fila de un observado que en la hoja todavía no suma."""
    return f.debe > 0 and abs(f.debe - f.haber) < 0.005


def _separar_itf(movs: list[MovBanco]) -> list[MovBanco]:
    salida = []
    for m in movs:
        if _es_observable(m) and m.haber:
            salida += [replace(m, haber=0.0),
                       MovBanco(m.fecha, "ITF", 0.0, m.haber, m.operacion)]
        else:
            salida.append(m)
    return salida


def _rechazo(movs: list[MovBanco], monto: float, fecha: date, nombre: str
             ) -> tuple[MovBanco | None, bool]:
    """Un O/B rechazado vuelve como un cargo por el mismo monto, con su ITF
    devuelto. Da ese cargo y si es seguro: un cargo igual también puede ser un
    BCR, así que hace falta otra señal (el ITF en positivo o la glosa)."""
    posible = None
    for i, c in enumerate(movs):
        if (c.entra or abs(c.haber - monto) > 0.005
                or not 0 <= (c.fecha - fecha).days <= DIAS_OBSERVADO):
            continue
        sigue = movs[i + 1] if i + 1 < len(movs) else None
        glosa = _norm(c.glosa)
        if ((sigue and sigue.glosa == "ITF" and sigue.entra and sigue.operacion == c.operacion)
                or RE_RECHAZO.search(glosa) or glosa[:12] == _norm(nombre)[:12]):
            return c, True
        posible = posible or c
    return posible, False


def _observacion(m: MovBanco, cuenta: "Cuenta", fila: "FilaHoja | None",
                 movs: list[MovBanco]) -> dict:
    """¿Sigue observado? Según la fecha y lo que el banco aún retiene."""
    cargo, seguro = _rechazo(movs, m.debe, m.fecha, m.glosa)
    if seguro:
        return {"observado": False, "rechazado": cargo.fecha.strftime("%d/%m/%Y"),
                "libre": cargo.fecha.strftime("%d/%m/%Y"), "nota": ""}
    libre = m.valor if m.valor and m.valor > m.fecha else siguiente_habil(m.fecha)
    hoy = cuenta.hoy or max(x.fecha for x in cuenta.movs)
    retenido = (None if cuenta.saldo is None or cuenta.disponible is None
                else round(cuenta.saldo - cuenta.disponible, 2))
    nota = ""
    if retenido is not None and retenido < m.debe * 0.9999 - CENTAVOS:
        observado = False  # el banco ya no retiene ese monto
    elif libre > hoy:
        observado = True
    elif fila is not None and not _neutra(fila):
        observado = False  # ya lo liberaron en la hoja
    else:
        observado = retenido is not None and (hoy - libre).days <= 3
        if observado:
            nota = "Ya debería estar disponible, pero el banco todavía retiene dinero: confírmalo."
    if cargo:
        nota = (f"{nota} Hay un cargo por el mismo monto el {cargo.fecha:%d/%m/%Y} "
                f"({cargo.glosa}): si es la devolución, marca que ya no está observado.").strip()
    return {"observado": observado, "libre": libre.strftime("%d/%m/%Y"), "nota": nota}


def _digitos(texto) -> str:
    return re.sub(r"\D", "", str(texto))


def _norm(texto: str) -> str:
    return " ".join(texto.upper().split())


def _fecha(valor) -> date | None:
    if isinstance(valor, float) and SERIAL_MIN < valor < SERIAL_MAX:
        return serial_a_fecha(valor).date()
    m = re.fullmatch(r"\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*", str(valor or ""))
    try:
        return date(int(m[3]), int(m[2]), int(m[1])) if m else None
    except ValueError:
        return None


def _celda_texto(valor) -> str:
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return "" if valor is None else str(valor).strip()


def _importe(texto) -> float | None:
    if isinstance(texto, float):
        return round(texto, 2)
    limpio = re.sub(r"[,\s]", "", str(texto or ""))
    try:
        return round(float(limpio), 2)
    except ValueError:
        return None


# ------------------------------------------------------- archivos del banco
def leer_banco(ruta: str) -> Cuenta | None:
    """La cuenta de un archivo descargado del banco, o None si no es uno."""
    with open(ruta, "rb") as f:
        inicio = f.read(4)
    if inicio[:2] == b"PK":
        return _leer_bcp(ruta)
    with open(ruta, "rb") as f:
        return _leer_bbva(f.read().decode("latin-1"))


def _leer_bcp(ruta: str) -> Cuenta | None:
    libro = Libro(ruta)
    try:
        if len(libro.hojas) != 1:
            return None
        filas = {}
        for n, celdas in libro.filas(libro.hojas[0]):
            if n == 1 and _texto(celdas.get(0, ("",))[0]) != "CUENTA":
                return None
            filas[n] = {c: v for c, (v, _) in celdas.items()}
    finally:
        libro.close()
    cab = next((n for n in sorted(filas) if _texto(filas[n].get(0)) == "FECHA"
                and _texto(filas[n].get(3)) == "MONTO"), None)
    if cab is None:
        return None
    titulos = {_texto(v): c for c, v in filas[cab].items()}
    historico = "SALDO" in titulos
    col_op = next((c for t, c in titulos.items()
                   if "OPERACI" in t and re.search(r"N[º°]|MERO", t)), None)
    movs = []
    for n in sorted(k for k in filas if k > cab):
        f = filas[n]
        fecha, monto = _fecha(f.get(0)), _importe(f.get(3))
        if fecha is None or not monto:
            continue
        movs.append(MovBanco(fecha, " ".join(str(f.get(2) or "").split()),
                             monto if monto > 0 else 0.0, -monto if monto < 0 else 0.0,
                             str(f.get(col_op) or "").strip()))
    if historico:  # el más reciente va primero
        saldo = _importe(filas.get(cab + 1, {}).get(titulos["SALDO"]))
    else:
        saldo = _importe(filas.get(cab - 2, {}).get(3))
    # Dentro de cada día, lo que entra y luego lo que sale, de mayor a menor.
    movs.sort(key=lambda m: (m.fecha, not m.entra, -m.monto))
    numero, _, empresa = str(filas[1].get(1, "")).partition(" - ")
    return Cuenta("BCP", _digitos(numero), empresa.strip(),
                  _moneda(filas.get(2, {}).get(1)), saldo, movs, historico=historico)


def _moneda(texto) -> str:
    return "PEN" if _texto(texto).startswith("SOL") else "USD"


class _Celdas(HTMLParser):
    """Filas de las tablas y títulos de la página del BBVA."""

    def __init__(self):
        super().__init__()
        self.filas, self.titulos, self._dentro = [], [], None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.filas.append([])
        elif tag in ("td", "th") and self.filas:
            self.filas[-1].append("")
            self._dentro = self.filas[-1]
        elif tag == "h2":
            self.titulos.append("")
            self._dentro = self.titulos

    def handle_endtag(self, tag):
        if tag in ("td", "th", "h2"):
            self._dentro = None

    def handle_data(self, data):
        if self._dentro:
            self._dentro[-1] += data


def _leer_bbva(html: str) -> Cuenta | None:
    p = _Celdas()
    p.feed(html)
    filas = [[" ".join(c.split()) for c in f] for f in p.filas]
    titulos = [" ".join(t.split()) for t in p.titulos]
    cab = next((i for i, f in enumerate(filas) if f and f[0].startswith("F.Operac")), None)
    numero = next((f[0].partition(":")[2] for f in filas
                   if f and "de la Cuenta:" in f[0]), "")
    if cab is None or not numero:
        return None
    resumen = next((i for i, f in enumerate(filas) if f and f[0] == "Saldo Contable"), None)
    saldo, disponible, moneda = None, None, ""
    if resumen is not None and resumen + 1 < len(filas):
        saldo, disponible, moneda = (_importe(filas[resumen + 1][0]),
                                     _importe(filas[resumen + 1][1]), filas[resumen + 1][2])
    leidos = []
    for f in filas[cab + 1:]:
        if len(f) < 6 or not f[5].isdigit():
            continue
        fecha, importe, cobrado = _fecha(f[0]), _importe(f[3]), -(_importe(f[4]) or 0)
        if fecha is None or not importe:
            continue
        leidos.append((int(f[5]), f[2], fecha, importe, cobrado, _fecha(f[1])))
    movs = []
    for num, glosa, fecha, importe, cobrado, valor in sorted(leidos, key=lambda x: x[0]):
        # El ITF viene en negativo (lo cobran). En positivo lo devuelven: entra.
        devuelto = MovBanco(fecha, "ITF", -cobrado, 0.0, str(num)) if cobrado < 0 else None
        cobrado = max(cobrado, 0.0)
        if importe > 0:  # el ITF de un abono va en su misma fila
            movs.append(MovBanco(fecha, glosa, importe, cobrado, str(num), valor))
            movs += [devuelto] if devuelto else []
            continue
        movs.append(MovBanco(fecha, glosa, 0.0, -importe, str(num)))
        movs += [devuelto] if devuelto else []
        if cobrado:
            movs.append(MovBanco(fecha, "ITF", 0.0, cobrado, str(num)))
    empresa = titulos[1] if len(titulos) > 1 else ""
    dia = re.search(r"id_today_date.{0,80}?(\d{4})/(\d\d)/(\d\d)", html, re.S)
    return Cuenta("BBVA", _digitos(numero.partition(" - ")[0]), empresa,
                  _moneda(moneda), saldo, movs, disponible=disponible,
                  hoy=date(*map(int, dia.groups())) if dia else None)


def _repetidos(a: Cuenta, b: Cuenta) -> list[tuple[MovBanco, MovBanco]]:
    """Movimientos que están en los dos archivos. Los distingue el número de
    operación: dos EFECTIVO iguales son dos, y uno que el banco pasó de un día a
    otro sigue siendo uno. Si los números de los archivos no son comparables, se
    usa fecha, glosa y monto."""
    def cruzar(iguales):
        libres, pares = list(b.movs), []
        for m in a.movs:
            x = next((x for x in libres if abs(x.neto - m.neto) < 0.005 and iguales(m, x)), None)
            if x:
                libres.remove(x)
                pares.append((m, x))
        return pares
    pares = cruzar(lambda m, x: _misma_operacion(m.operacion, x.operacion)
                   and abs((m.fecha - x.fecha).days) <= DIAS_FECHA_DISTINTA)
    return pares or cruzar(lambda m, x: m.fecha == x.fecha and _norm(m.glosa) == _norm(x.glosa))


def juntar(cuentas: list[Cuenta]) -> list[Cuenta]:
    """Une los archivos repetidos de una misma cuenta sin duplicar movimientos."""
    por_cuenta: dict[tuple[str, str], Cuenta] = {}
    for c in cuentas:
        clave = (c.banco, c.numero)
        otra = por_cuenta.get(clave)
        if otra is None:
            por_cuenta[clave] = c
            continue
        # El saldo es el del archivo más reciente.
        def reciente(x):
            return (x.hoy or date.min, max((m.fecha for m in x.movs), default=date.min),
                    not x.historico)
        base, extra = (c, otra) if reciente(c) > reciente(otra) else (otra, c)
        pares = _repetidos(base, extra)
        for m, x in pares:
            if extra.historico and not base.historico:
                m.fecha = x.fecha  # la fecha definitiva es la del histórico
        ya = {id(x) for _, x in pares}
        base.movs += [m for m in extra.movs if id(m) not in ya]
        if c.banco == "BBVA":
            base.movs.sort(key=lambda m: int(m.operacion or 0))
        else:
            base.movs.sort(key=lambda m: (m.fecha, not m.entra, -m.monto))
        base.archivos = otra.archivos + c.archivos
        por_cuenta[clave] = base
    return list(por_cuenta.values())


# ------------------------------------------------------ hojas de la empresa
def numero_de_hoja(libro: Libro, hoja: str) -> str:
    """Los dígitos de las primeras filas, donde está el número de cuenta."""
    textos = []
    for n, celdas in libro.filas(hoja):
        if n > 12:
            break
        for v, _ in celdas.values():
            if v is not None:
                textos.append(_digitos(int(v) if isinstance(v, float) else v))
        if OBLIGATORIOS <= {ALIAS.get(_texto(v), _texto(v)) for v, _ in celdas.values()}:
            break
    return "|".join(textos)


def _es_la_cuenta(numero: str, digitos: str) -> bool:
    """El BBVA escribe la cuenta con dos dígitos de control en medio en unos
    sitios (20 dígitos) y sin ellos en otros (18)."""
    if len(numero) < 8:
        return False
    if numero in digitos:
        return True
    return len(numero) == 18 and bool(
        re.search(rf"{numero[:8]}\d\d{numero[8:]}", digitos))


def leer_hoja_banco(libro: Libro, hoja: str) -> dict | None:
    """Filas de la hoja, sus columnas y dónde está la línea roja."""
    columnas, filas, saldo_fila = None, [], {}
    col_op = col_ch = None
    for n, celdas in libro.filas(hoja):
        if columnas is None:
            if n > 20:
                return None
            halladas = {}
            for col, (v, _) in sorted(celdas.items()):
                titulo = ALIAS.get(_texto(v), _texto(v))
                if titulo in ENCABEZADOS:
                    halladas.setdefault(titulo, col)
                elif re.match(r"N(RO|[°º])?\.?\s*OP", titulo):
                    col_op = col
                elif titulo.startswith("CH"):
                    col_ch = col
            if OBLIGATORIOS <= halladas.keys():
                columnas = halladas
            continue

        def valor(titulo):
            return celdas.get(columnas.get(titulo, -1), (None, None))[0]
        saldo = valor("SALDO")
        if isinstance(saldo, float):
            saldo_fila[n] = round(saldo, 2)
        debe, haber = _numero(valor("DEBE")), _numero(valor("HABER"))
        concepto = " ".join(str(valor("CONCEPTO") or "").split())
        if debe or haber or concepto or valor("FECHA") not in (None, ""):
            conocidas = {*columnas.values(), col_op}
            filas.append(FilaHoja(
                n, _fecha(valor("FECHA")), concepto, debe, haber, saldo_fila.get(n),
                _celda_texto(celdas.get(col_op, (None,))[0]),
                {c: _celda_texto(v) for c, (v, _) in celdas.items()
                 if c not in conocidas and v not in (None, "")},
                any(color not in (None, "FFFFFFFF") for c, (_, color) in celdas.items()
                    if columnas["FECHA"] <= c <= columnas["HABER"])))
    if columnas is None:
        return None
    lineas = libro.lineas_rojas(hoja)
    return {"columnas": columnas, "col_op": col_op, "col_ch": col_ch, "filas": filas,
            "linea": lineas[-1] if lineas else None, "saldos": saldo_fila}


# -------------------------------------------------------------- comparación
# Dos operaciones distintas pueden tener el mismo nombre y monto ("EFECTIVO
# RNAVARRO" dos veces el mismo día). Y lo que cambia de nombre en la hoja son las
# transferencias, los lotes, los overnights...: un depósito en efectivo, una
# comisión o un ITF, nunca por otra cosa.
FAMILIAS = [("EFECTIVO", re.compile(r"^(EFECTIVO|ENTR\.?\s*EFEC|INGRESO EN EFEC)")),
            ("ITF", re.compile(r"^(IMPUESTO )?ITF\b")),
            ("COMISION", re.compile(r"^(COM\b|COMIS|ENVIO\.?\s*EST|PORTE|MANTENIM)"))]


def _familia(glosa: str) -> str | None:
    texto = _norm(glosa).lstrip("* ")
    return next((nombre for nombre, patron in FAMILIAS if patron.search(texto)), None)


def _misma_glosa(m: MovBanco, f: FilaHoja) -> bool:
    """La glosa del banco, tal cual o con algo agregado al final."""
    glosa, concepto = _norm(m.glosa), _norm(f.concepto)
    return glosa == concepto or (len(glosa) >= 8 and concepto.startswith(glosa + " "))


def _pudo_renombrarse(m: MovBanco, f: FilaHoja) -> bool:
    familia = _familia(m.glosa)
    if familia != _familia(f.concepto):
        return False
    return familia != "EFECTIVO"


def _misma_operacion(a: str, b: str) -> bool:
    a, b = a.lstrip("0"), b.lstrip("0")
    return bool(a) and a == b


def _emparejar(movs, filas, abajo=()):
    """Movimientos que ya están en la hoja: {índice: fila}. Aparte van los
    dudosos: {índice: (fila, qué tan probable es que sea la misma)}."""
    libres = {f.fila: f for f in filas if f.monto and f.fecha}
    pares, dudosos = {}, {}

    def dias(m, f):
        return abs((f.fecha - m.fecha).days)

    def buscar(condicion, orden=lambda m, f: 0, probable=None):
        opciones = sorted(
            ((orden(m, f), dias(m, f), f.fila, i) for i, m in enumerate(movs)
             if i not in pares and i not in dudosos
             for f in libres.values()
             if f.entra == m.entra and abs(f.monto - m.monto) < 0.005 and condicion(m, f)))
        for _, _, fila, i in opciones:
            if fila not in libres or i in pares or i in dudosos:
                continue
            f = libres.pop(fila)
            if probable is None:
                pares[i] = f
            else:
                dudosos[i] = (f, probable(movs[i], f))

    # El número de operación manda, si la hoja lo tiene.
    buscar(lambda m, f: _misma_operacion(m.operacion, f.operacion)
           and dias(m, f) <= DIAS_FECHA_DISTINTA)

    # Con números distintos, son dos operaciones aunque lo demás sea igual.
    def compatible(m, f):
        return not (m.operacion and f.operacion and f.operacion.isdigit()
                    and len(f.operacion.lstrip("0")) >= 4)
    buscar(lambda m, f: compatible(m, f) and f.fecha == m.fecha and _misma_glosa(m, f))
    buscar(lambda m, f: compatible(m, f) and f.fecha == m.fecha and _pudo_renombrarse(m, f),
           lambda m, f: _familia(m.glosa) is not None)
    # Un observado puede estar en la hoja con la fecha en que se libera.
    buscar(lambda m, f: _es_observable(m) and _norm(f.concepto) == _norm(m.glosa)
           and dias(m, f) <= DIAS_OBSERVADO)

    # Lo demás no es seguro: lo decide el saldo. El banco a veces cambia de día
    # lo que se hace de noche, después de cobrar el ITF.
    pendientes = Counter((f.entra, round(f.monto, 2)) for f in abajo)

    def probabilidad(m, f):
        if pendientes[(m.entra, round(m.monto, 2))]:
            return 0.1  # sigue anotado como pendiente: aún no se había puesto
        if _misma_glosa(m, f):
            base = 0.4 if _familia(m.glosa) else 0.8
        else:
            base = 0.5
        return base if dias(m, f) <= 1 else base * 0.6
    buscar(lambda m, f: compatible(m, f) and dias(m, f) <= DIAS_FECHA_DISTINTA
           and (_misma_glosa(m, f) or _pudo_renombrarse(m, f)),
           lambda m, f: (not _misma_glosa(m, f)), probabilidad)
    buscar(lambda m, f: compatible(m, f) and f.fecha == m.fecha, probable=lambda m, f: 0.1)
    return pares, dudosos, libres


def _resolver_dudosos(movs, dudosos: dict[int, tuple], falta: float) -> tuple[set[int], bool]:
    """Cuáles de los dudosos son nuevos. `falta` es lo que tendrían que sumar
    para llegar al saldo: entre las combinaciones que cuadran, la más probable.
    Es segura si es la única. Si ninguna cuadra, cada uno por su cuenta."""
    solos = {i for i, (_, p) in dudosos.items() if p < 0.6}
    if len(dudosos) > MAX_DUDOSOS:
        return solos, False

    # Se parte en dos mitades para poder probar todas las combinaciones.
    def mitad(indices):
        sumas = {}
        for n in range(len(indices) + 1):
            for combo in combinations(indices, n):
                peso = 1.0
                for i in indices:
                    p = dudosos[i][1]
                    peso *= (1 - p) if i in combo else p
                centavos = round(sum(movs[i].neto for i in combo) * 100)
                sumas.setdefault(centavos, []).append((peso, combo))
        return sumas
    indices = list(dudosos)
    corte = len(indices) // 2
    una, otra = mitad(indices[:corte]), mitad(indices[corte:])
    meta, margen = round(falta * 100), round(CENTAVOS * 100)
    exactas = {}
    for suma, lista in una.items():
        for resto in range(meta - suma - margen, meta - suma + margen + 1):
            for peso_b, combo_b in otra.get(resto, ()):
                for peso_a, combo_a in lista:
                    combo = combo_a + combo_b
                    # Dos movimientos idénticos son intercambiables: no son otra opción.
                    firma = tuple(sorted((movs[i].fecha, movs[i].neto, movs[i].glosa) for i in combo))
                    exactas[firma] = max(exactas.get(firma, (0, ())), (peso_a * peso_b, combo))
    if not exactas:
        return solos, False
    return set(max(exactas.values())[1]), len(exactas) == 1


def _bloque_del_dia(arriba: list[FilaHoja], dia: date, ultima: int) -> dict | None:
    """BCP: cada día va completo, primero los abonos y luego los cargos, de
    mayor a menor, sin importar qué ya estaba. Devuelve las filas de la hoja que
    hay que volver a pegar junto con lo nuevo, desde el primer día con novedades.
    None si en medio hay algo que no es un movimiento y se perdería."""
    inicio = max((f.fila for f in arriba if f.fecha and f.fecha < dia), default=None)
    if inicio is None:
        return None
    filas = [f for f in arriba if f.fila > inicio]
    if len(filas) > MAX_BLOQUE or any(f.fecha is None or not f.monto for f in filas):
        return None
    return {"inicio": inicio + 1, "ultima": max(ultima, inicio), "filas": [
        {"fila": f.fila, "fecha": f.fecha.strftime("%d/%m/%Y"), "glosa": f.concepto,
         "debe": f.debe, "haber": f.haber, "operacion": f.operacion, "otras": f.otras,
         "pintada": f.pintada} for f in filas]}


def comparar(cuenta: Cuenta, hoja: dict) -> dict:
    linea = hoja["linea"]
    movs = _separar_itf(cuenta.movs)
    if linea is None:
        return {"estado": "sin_linea", "movs": [], "pendientes": []}
    arriba = [f for f in hoja["filas"] if f.fila <= linea]
    abajo = [f for f in hoja["filas"] if f.fila > linea and f.monto]
    desde = min((m.fecha for m in movs), default=date.max)
    hasta = max((m.fecha for m in movs), default=date.min)
    cerca = [f for f in arriba if f.fecha
             and abs((f.fecha - desde).days) <= DIAS_OBSERVADO
             or f.fecha and desde <= f.fecha]
    pares, inciertos, sobran = _emparejar(movs, cerca, abajo)
    otra_fecha = {i: f for i, (f, _) in inciertos.items()}
    # En filas de antes, el ITF de un O/B puede estar en la misma del depósito.
    for i, f in list(pares.items()):
        if (_es_observable(movs[i]) and f.haber and not _neutra(f) and i + 1 < len(movs)
                and movs[i + 1].glosa == "ITF" and i + 1 not in pares
                and abs(movs[i + 1].haber - f.haber) < 0.005):
            otra_fecha.pop(i + 1, None)
            inciertos.pop(i + 1, None)
            pares[i + 1] = f

    # Si la hoja ya tiene días posteriores al archivo, se compara hasta ahí.
    # Una fecha mal escrita más arriba no cuenta: tiene que ser el final de la hoja.
    corte = max((f.fila for f in arriba if f.fecha and f.fecha <= hasta), default=0)
    # Tampoco lo que el archivo sí trae (un observado con su fecha de liberación).
    emparejadas = {f.fila for f in [*pares.values(), *otra_fecha.values()]}
    posteriores = [f for f in arriba if f.fecha and f.fecha > hasta and f.fila > corte
                   and f.fila not in emparejadas
                   and not (_neutra(f) and _es_observable(f))]
    antiguo = bool(movs) and len(posteriores) > 0
    saldo_hoja = hoja["saldos"].get(linea)
    # Observados que en la hoja no suman pero sí están en el saldo contable.
    neutros = {i: f for i, f in pares.items() if _es_observable(movs[i]) and _neutra(f)}
    viejos = [f for f in arriba if f.fecha and _neutra(f) and _es_observable(f)
              and f.fila not in emparejadas and (hasta - f.fecha).days <= 30]
    ajuste = round(sum(movs[i].neto for i in neutros)
                   + sum(f.debe for f in viejos)
                   - sum(f.debe - f.haber for f in posteriores), 2)
    nuevos = [i for i in range(len(movs)) if i not in pares and i not in otra_fecha]
    diferencia, dudosos = None, set(otra_fecha)
    if cuenta.saldo is not None and saldo_hoja is not None and (nuevos or inciertos or not antiguo):
        falta = round(cuenta.saldo - saldo_hoja - ajuste - sum(movs[i].neto for i in nuevos), 2)
        elegidos, seguro = _resolver_dudosos(movs, inciertos, falta)
        diferencia = round(falta - sum(movs[i].neto for i in elegidos), 2) + 0.0
        # Un ITF o una comisión puede estar sumado en otra fila de la hoja.
        if abs(diferencia) > CENTAVOS and inciertos:
            for i in [i for i in nuevos if _familia(movs[i].glosa) in ("ITF", "COMISION")]:
                otros, _ = _resolver_dudosos(movs, inciertos, falta + movs[i].neto)
                resto = falta + movs[i].neto - sum(movs[k].neto for k in otros)
                if abs(resto) <= CENTAVOS:
                    elegidos, seguro, diferencia = otros, False, round(resto, 2) + 0.0
                    nuevos.remove(i)
                    dudosos.add(i)
                    break
        nuevos = sorted([*nuevos, *elegidos])
        if seguro:
            dudosos = set()
        # Si sobra justo un movimiento, puede que ya esté sumado en otra fila.
        if abs(diferencia) > CENTAVOS:
            sobra = [i for i in nuevos if abs(diferencia + movs[i].neto) <= CENTAVOS]
            if len(sobra) == 1:
                nuevos.remove(sobra[0])
                dudosos.add(sobra[0])
                diferencia = round(diferencia + movs[sobra[0]].neto, 2) + 0.0
    else:
        nuevos = sorted([*nuevos, *(i for i, (_, p) in inciertos.items() if p < 0.6)])

    ultima = max((f.fila for f in arriba), default=linea)
    # BCP: el día completo, también si ya estaba todo (para poder reordenarlo).
    fechas = [movs[i].fecha for i in {*nuevos, *dudosos}] or ([] if antiguo else [hasta])
    salida, usadas = [], set()
    for i, m in enumerate(movs):
        estado = "nuevo" if i in nuevos else "ya"
        fila = pares.get(i) or otra_fecha.get(i)
        d = {"fecha": m.fecha.strftime("%d/%m/%Y"), "glosa": m.glosa, "debe": m.debe,
             "haber": m.haber, "operacion": m.operacion, "estado": estado,
             "fila": fila.fila if fila and (estado == "ya" or i in dudosos) else None,
             "concepto_hoja": fila.concepto if fila and (estado == "ya" or i in dudosos) else "",
             "fecha_hoja": (fila.fecha.strftime("%d/%m/%Y") if fila and fila.fecha
                            and (i in dudosos or fila.fecha != m.fecha) else ""),
             "dudoso": i in dudosos}
        if _es_observable(m):
            d.update(_observacion(m, cuenta, pares.get(i), movs), neutra=i in neutros)
        if estado == "nuevo":  # ¿estaba anotado como pendiente debajo de la línea?
            opciones = [f for f in abajo if f.fila not in usadas and f.entra == m.entra
                        and abs(f.monto - m.monto) < 0.005
                        and (f.fecha is None or abs((f.fecha - m.fecha).days) <= DIAS_PENDIENTE)]
            if opciones:
                f = min(opciones, key=lambda f: (abs((f.fecha - m.fecha).days) if f.fecha else 99,
                                                 f.fila))
                usadas.add(f.fila)
                d["pendiente"] = {"fila": f.fila, "concepto": f.concepto}
        salida.append(d)
    # Filas de la hoja en los días del archivo que el banco no trae. El primer
    # día puede venir cortado (el BBVA solo da los últimos 25), así que no cuenta.
    sin_banco = [{"fila": f.fila, "fecha": f.fecha.strftime("%d/%m/%Y"),
                  "concepto": f.concepto, "debe": f.debe, "haber": f.haber}
                 for f in sobran.values()
                 if desde < f.fecha and (f.fecha < hasta or (f.fecha == hasta and not antiguo))]
    return {
        "estado": "antiguo" if antiguo and not nuevos else "ok",
        "movs": salida, "sin_banco": sin_banco,
        "disponible": cuenta.disponible, "ajuste": ajuste, "empalma": bool(emparejadas),
        "observados_viejos": [
            {"fila": f.fila, "fecha": f.fecha.strftime("%d/%m/%Y"), "concepto": f.concepto,
             "debe": f.debe, "rechazado": _rechazo(movs, f.debe, f.fecha, f.concepto)[1]}
            for f in viejos],
        "saldo_banco": cuenta.saldo, "saldo_hoja": saldo_hoja, "diferencia": diferencia,
        "posterior": max(f.fecha for f in posteriores).strftime("%d/%m/%Y") if antiguo else None,
        "fila_posterior": min(f.fila for f in posteriores) if antiguo else None,
        "bloque": (_bloque_del_dia(arriba, min(fechas), ultima)
                   if cuenta.banco == "BCP" and movs and fechas else None),
        "linea": linea, "ultima_fila": ultima, "libres": linea - ultima,
        "columnas": hoja["columnas"], "col_op": hoja["col_op"], "col_ch": hoja["col_ch"],
    }


# ---------------------------------------------------------- glosas sugeridas
RE_TRANSFERENCIA = re.compile(r"TRANSF|TRAN\.|^TIN\d|^DE |^A \d|INTERBANC")
RE_LOTE = re.compile(r"\bLOTE\b")
RE_HABER = re.compile(r"\b(HABER(ES)?|CTS)\s+TLC\s*\d+")
RE_TLC = re.compile(r"\bTLC\s*\d+")
RE_NUM_CCE = re.compile(r"CCE\s+(\d+)")


def _glosa_pendiente(concepto: str, glosa: str) -> str:
    """La glosa que ya tenía el pendiente. En los lotes, haberes y CTS del
    BCP va junto a la del banco, que trae el número: "LOTE PROV TLC 6884",
    "PLANILLA / HABER TLC 1234"."""
    if RE_TLC.search(_norm(concepto)):
        return concepto  # ya trae el número
    if RE_HABER.search(_norm(glosa)):
        if _norm(glosa).startswith(_norm(concepto) + " "):
            return glosa  # "CTS" y "CTS TLC 12": no se repite
        return f"{concepto} / {glosa}"
    if RE_LOTE.search(_norm(concepto)) and RE_TLC.search(_norm(glosa)):
        return f"{concepto} {glosa}"
    return concepto


def sugerir_glosas(resultados: list[dict]) -> None:
    """BCR entre cuentas de la misma empresa: una sale y otra entra el mismo
    día, por lo mismo (o hasta la comisión). Solo si hay una única pareja y las
    glosas parecen transferencias. Lo pendiente que ya tenía glosa la conserva."""
    todos = [(r, m) for r in resultados for m in r["movs"]
             if m["estado"] in ("nuevo", "ya") and r.get("hoja")]

    def parejas(r, m):
        entra = m["debe"] > 0
        res = []
        for r2, m2 in todos:
            if (r2 is r or r2["empresa"] != r["empresa"] or r2["moneda"] != r["moneda"]
                    or m2["fecha"] != m["fecha"] or (m2["debe"] > 0) == entra):
                continue
            sale, llega = (m2["haber"], m["debe"]) if entra else (m["haber"], m2["debe"])
            if 0 <= round(sale - llega, 2) <= min(TOLERANCIA_COMISION, llega * 0.01):
                res.append((r2, m2))
        return res

    cce = {}
    for r, m in todos:
        if m["estado"] != "nuevo":
            continue
        if m.get("pendiente") and m["pendiente"]["concepto"]:
            m["sugerida"], m["por"] = _glosa_pendiente(m["pendiente"]["concepto"], m["glosa"]), "pendiente"
            continue
        res = parejas(r, m)
        if len(res) != 1 or len(parejas(*res[0])) != 1:
            continue
        r2, m2 = res[0]
        propia = _norm(r["empresa_banco"])[:8]
        if not any(RE_TRANSFERENCIA.search(_norm(x["glosa"])) or propia in _norm(x["glosa"])
                   for x in (m, m2)):
            continue
        m["sugerida"] = f"BCR {'DEL' if m['debe'] > 0 else 'AL'} {r2['banco_hoja']}"
        m["por"] = "bcr"
        num = RE_NUM_CCE.search(_norm(m["glosa"]))
        if num:
            cce[(id(r), num[1])] = True
    for r, m in todos:  # la comisión de esa misma transferencia
        num = RE_NUM_CCE.search(_norm(m["glosa"]))
        if (m["estado"] == "nuevo" and "sugerida" not in m and num
                and _norm(m["glosa"]).startswith("COM") and (id(r), num[1]) in cce):
            m["sugerida"], m["por"] = "COMISION BCR", "bcr"


# --------------------------------------------------------------- principal
def actualizar(cuentas: list[Cuenta], libros: dict[str, Libro], cfg: dict,
               asignadas: dict[str, list[str]]) -> dict:
    """`libros`: {empresa: Libro}. `asignadas`: {banco:número -> [empresa, hoja]}
    para las cuentas que el usuario ubicó a mano."""
    numeros = {}
    for empresa, libro in libros.items():
        for hoja, datos in cfg["empresas"][empresa]["hojas"].items():
            if hoja in libro.hojas:
                numeros[(empresa, hoja)] = (numero_de_hoja(libro, hoja), datos)
    resultados = []
    for c in juntar(cuentas):
        clave = f"{c.banco}:{c.numero}"
        r = {"clave": clave, "banco": c.banco, "terminacion": c.numero[-4:],
             "empresa_banco": c.empresa, "moneda": c.moneda, "archivos": c.archivos,
             "empresa": None, "hoja": None, "movs": []}
        resultados.append(r)
        lugar = tuple(asignadas.get(clave, ()))
        if lugar not in numeros:
            iguales = [k for k, (digitos, datos) in numeros.items()
                       if _es_la_cuenta(c.numero, digitos) and datos["moneda"] == c.moneda
                       and datos["banco"].startswith(c.banco)]
            lugar = iguales[0] if len(iguales) == 1 else None
        if not lugar:
            r["estado"] = "sin_hoja"
            r["n_movs"] = len(c.movs)
            continue
        hoja = leer_hoja_banco(libros[lugar[0]], lugar[1])
        r.update(empresa=lugar[0], hoja=lugar[1],
                 banco_hoja=numeros[lugar][1]["banco"].split()[0])
        if hoja is None:
            r["estado"] = "sin_linea"
            continue
        r.update(comparar(c, hoja))
    sugerir_glosas(resultados)
    orden = {(e, h): (i, j) for i, e in enumerate(cfg["empresas"])
             for j, h in enumerate(cfg["empresas"][e]["hojas"])}
    resultados.sort(key=lambda r: orden.get((r["empresa"], r["hoja"]), (99, 0)))
    return {"cuentas": resultados}
