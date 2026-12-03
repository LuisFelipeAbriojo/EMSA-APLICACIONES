"""Clasifica las filas pendientes, las empareja y arma los asientos AX."""

import re
from calendar import monthrange
from datetime import date, timedelta

from . import formato as fmt
from .modelos import Asiento, Linea, Movimiento

RE_OVERNIGHT = re.compile(r"OVE\w*NIGHT")
RE_OVERNIGHT_CLAVE = re.compile(r"OVE\w*NIGHT\s*(.*?)\s*TASA", re.S)
RE_TASA = re.compile(r"TASA\s*([\d.]+)\s*%")
RE_BCR = re.compile(r"^(BCR\b|TRANS?F\w*\.?\s*(A|DE)?\s*\d{3}\b)")
RE_BANCO_BCR = re.compile(r"\b(?:DEL?|AL|A)\s+([A-Z]+)")
RE_CAMBIO = re.compile(r"\b(CAMBIO|VENTA|COMPRA)\s+(DE\s+)?D[OÓ]LARES")
RE_TC = re.compile(r"\bTC\s*([\d.]+\d)")
RE_REEMBOLSO = re.compile(r"\bREEMBOL\w*\s+(DE\s+)?CAJA")

TOLERANCIA_COMISION = 100.0  # diferencia máxima salida - entrada en un BCR
TOLERANCIA_TC = 0.01  # 1 % entre el TC del concepto y el implícito

ENTRADA, SALIDA = "001", "003"


def tipo_de(concepto: str) -> str | None:
    texto = concepto.upper()
    if RE_OVERNIGHT.search(texto):
        return "OVERNIGHT"
    if RE_CAMBIO.search(texto):
        return "CAMBIO"
    if RE_REEMBOLSO.search(texto):
        return "REEMBOLSO"
    if RE_BCR.search(texto):
        return "BCR"
    return None


class _Contexto:
    def __init__(self, por_hoja, cfg, empresa):
        self.cfg = cfg
        self.emp = cfg["empresas"][empresa]
        self.hojas = self.emp["hojas"]
        self.empresa_ax = self.emp.get("codigo_ax") or "¿código AX?"
        self.contables = {**cfg["cuentas_contables"],
                          **self.emp.get("cuentas_contables", {})}
        self.iniciales = cfg["iniciales"]
        self.todos = [m for movs in por_hoja.values() for m in movs]
        self.usados: set[tuple[str, int]] = set()

    def banco(self, m: Movimiento) -> str:
        return self.hojas[m.hoja]["banco"]

    def moneda(self, m: Movimiento) -> str:
        return self.hojas[m.hoja]["moneda"]

    def usar(self, *movs):
        for m in movs:
            if m is not None:
                self.usados.add((m.hoja, m.fila))

    def libre(self, m: Movimiento) -> bool:
        return (m.hoja, m.fila) not in self.usados and not m.codigo

    def descripcion(self, m: Movimiento, texto: str) -> str:
        return f"{fmt.fecha_corta(m.fecha)} {self.iniciales} {texto}"

    def linea_banco(self, m: Movimiento, desc: str, monto: float,
                    entrada: bool) -> Linea:
        cuenta = self.hojas[m.hoja].get("cuenta")
        return Linea(
            fecha=fmt.fecha_linea(m.fecha),
            empresa=self.empresa_ax,
            falta_empresa=not self.emp.get("codigo_ax"),
            tipo_cuenta="Banco",
            cuenta=cuenta or f"¿{m.hoja}?",
            nombre=f"{self.banco(m)} {self.moneda(m)}",
            descripcion=desc,
            debito=monto if entrada else None,
            credito=None if entrada else monto,
            tipo_tr=ENTRADA if entrada else SALIDA,
            falta_cuenta=not cuenta,
        )

    def linea_contable(self, m: Movimiento, desc: str, clave: str,
                       nombre: str, debito=None, credito=None, **extra) -> Linea:
        cuenta = self.contables.get(clave)
        return Linea(
            fecha=fmt.fecha_linea(m.fecha),
            empresa=self.empresa_ax,
            falta_empresa=not self.emp.get("codigo_ax"),
            tipo_cuenta="Contabilidad",
            cuenta=cuenta or f"¿{clave}?",
            nombre=nombre,
            descripcion=desc,
            debito=debito,
            credito=credito,
            falta_cuenta=not cuenta,
            **extra,
        )


def _origen(*movs, referencia: bool = False) -> list[dict]:
    """Filas del Excel de un asiento. `referencia` marca filas que solo se
    consultaron (el cargo de un abono) y que no reciben el código de lote."""
    return [{"hoja": m.hoja, "fila": m.fila, "fecha": fmt.fecha_linea(m.fecha),
             "concepto": m.concepto, "monto": m.monto,
             "lado": "DEBE" if m.es_entrada else "HABER",
             "referencia": referencia}
            for m in movs if m is not None]


# --------------------------------------------------------------- OVERNIGHT
def _clave_overnight(concepto: str) -> str:
    encontrado = RE_OVERNIGHT_CLAVE.search(concepto.upper())
    return " ".join(encontrado.group(1).split()) if encontrado else ""


def _overnight(ctx: _Contexto, m: Movimiento) -> Asiento:
    avisos = []
    tasa_txt = RE_TASA.search(m.concepto.upper())
    tasa = f"{fmt.tasa(tasa_txt.group(1))}% " if tasa_txt else ""
    if not tasa_txt:
        avisos.append("No encontré la tasa en el concepto.")

    if not m.es_entrada:  # CARGO: sale el capital del banco
        desc = ctx.descripcion(
            m, f"CARGO OVERNIGHT {tasa}{fmt.monto_corto(m.haber, ctx.moneda(m))}")
        lineas = [
            ctx.linea_contable(m, desc, "overnight", "OVERNIGHT", debito=m.haber),
            ctx.linea_banco(m, desc, m.haber, entrada=False),
        ]
        ctx.usar(m)
        return Asiento("CARGO OVERNIGHT", desc, lineas, _origen(m), avisos)

    # ABONO: vuelve capital + intereses. El capital sale del cargo previo.
    clave = _clave_overnight(m.concepto)
    candidatos = [c for c in ctx.todos
                  if c.hoja == m.hoja and not c.es_entrada and c.fecha <= m.fecha
                  and tipo_de(c.concepto) == "OVERNIGHT"
                  and _clave_overnight(c.concepto) == clave
                  and c.haber <= m.debe]
    cargo = max(candidatos, key=lambda c: (c.fecha, c.fila), default=None)
    if cargo:
        capital = cargo.haber
    else:
        capital = float(int(m.debe // 1000) * 1000)
        avisos.append("No encontré el cargo de este overnight: el capital se "
                      "estimó redondeando a miles. Revísalo.")
    interes = round(m.debe - capital, 2)
    desc = ctx.descripcion(
        m, f"ABONO OVERNIGHT {tasa}{fmt.monto_corto(capital, ctx.moneda(m))}")
    lineas = [
        ctx.linea_contable(m, desc, "intereses", "INTERESES BANCARIOS",
                           credito=interes),
        ctx.linea_contable(m, desc, "overnight", "OVERNIGHT", credito=capital),
        ctx.linea_banco(m, desc, m.debe, entrada=True),
    ]
    ctx.usar(m)
    origen = _origen(m) + _origen(cargo, referencia=True)
    return Asiento("ABONO OVERNIGHT", desc, lineas, origen, avisos)


# --------------------------------------------------------------------- BCR
def _banco_mencionado(concepto: str) -> str | None:
    encontrado = RE_BANCO_BCR.search(concepto.upper())
    return encontrado.group(1) if encontrado else None


def _traspaso(ctx: _Contexto, m: Movimiento, tipo: str):
    """Busca la otra cuenta de un traspaso entre cuentas propias (mismo día,
    misma moneda, sentido contrario, la salida igual o algo mayor por la
    comisión). Devuelve (salida, entrada); la que no se encuentre es None."""
    def coincide(mov_concepto: Movimiento, mov_banco: Movimiento) -> bool:
        """¿El banco que nombra un concepto es el de la otra fila?"""
        if tipo != "BCR":
            return True
        nombre = _banco_mencionado(mov_concepto.concepto)
        etiqueta = ctx.banco(mov_banco).upper()
        return nombre is None or nombre in etiqueta or etiqueta in nombre

    def puntaje(c: Movimiento):
        salida, entrada = (m, c) if not m.es_entrada else (c, m)
        diferencia = round(salida.haber - entrada.debe, 2)
        if diferencia < 0 or diferencia > TOLERANCIA_COMISION:
            return None
        # Ambos lados deben nombrar al otro: "BCR AL SANTANDER" con "BCR DEL BCP".
        fallos = (not coincide(m, c)) + (not coincide(c, m))
        return (fallos, diferencia, c.fila)

    candidatos = []
    for c in ctx.todos:
        if (c.hoja == m.hoja or c.fecha != m.fecha or not ctx.libre(c)
                or c.es_entrada == m.es_entrada
                or ctx.moneda(c) != ctx.moneda(m)
                or tipo_de(c.concepto) != tipo):
            continue
        p = puntaje(c)
        if p is not None:
            candidatos.append((p, c))
    par = min(candidatos, key=lambda x: x[0])[1] if candidatos else None
    if par is None:
        return (None, m) if m.es_entrada else (m, None)
    return (par, m) if m.es_entrada else (m, par)


AVISO_SIN_PAR = ("No encontré la otra cuenta (mismo día, misma moneda, mismo "
                 "monto). Completa la línea que falta.")


def _bcr(ctx: _Contexto, m: Movimiento) -> Asiento:
    avisos = []
    mencionado = _banco_mencionado(m.concepto)
    salida, entrada = _traspaso(ctx, m, "BCR")
    if salida is None or entrada is None:
        avisos.append(AVISO_SIN_PAR)
    moneda = ctx.moneda(m)

    banco_sal = ctx.banco(salida) if salida else (mencionado or "?")
    banco_ent = ctx.banco(entrada) if entrada else (mencionado or "?")
    monto = entrada.debe if entrada else salida.haber
    desc = ctx.descripcion(
        m, f"BCR DEL {banco_sal} AL {banco_ent} {fmt.monto_corto(monto, moneda)}")

    lineas = []
    if salida and entrada:
        comision = round(salida.haber - entrada.debe, 2)
        if comision > 0:
            lineas.append(ctx.linea_contable(
                m, desc, "comision", "GASTOS BANCARIOS", debito=comision,
                nota=ctx.emp.get("nota_comision", "")))
    if salida:
        lineas.append(ctx.linea_banco(salida, desc, salida.haber, entrada=False))
    if entrada:
        lineas.append(ctx.linea_banco(entrada, desc, entrada.debe, entrada=True))
    ctx.usar(salida, entrada)
    return Asiento("BCR", desc, lineas, _origen(salida, entrada), avisos)


# --------------------------------------------------------------- REEMBOLSO
def _reembolso(ctx: _Contexto, m: Movimiento) -> Asiento:
    """Reembolso de caja (T1): de la cuenta BCP a la cuenta BCP caja."""
    salida, entrada = _traspaso(ctx, m, "REEMBOLSO")
    avisos = [] if salida and entrada else [AVISO_SIN_PAR]
    desc = ctx.descripcion(m, "REEMBOL CAJA")
    lineas = []
    if entrada:
        lineas.append(ctx.linea_banco(entrada, desc, entrada.debe, entrada=True))
    if salida:
        lineas.append(ctx.linea_banco(salida, desc, salida.haber, entrada=False))
    if salida and entrada and round(salida.haber - entrada.debe, 2) > 0:
        avisos.append("Lo que sale no es igual a lo que entra: revisa los montos.")
    ctx.usar(salida, entrada)
    return Asiento("REEMBOLSO CAJA", desc, lineas, _origen(entrada, salida), avisos)


# ------------------------------------------------------------------ CAMBIO
def _tc(concepto: str) -> str | None:
    encontrado = RE_TC.search(concepto.upper())
    return encontrado.group(1) if encontrado else None


RE_NOTA = re.compile(r"\(([^)]*)\)")


def _notas(concepto: str) -> set[str]:
    """Lo que va entre paréntesis, p. ej. "(ERROR DEL BANCO)"."""
    return {" ".join(n.upper().split()) for n in RE_NOTA.findall(concepto)}


def _cambio(ctx: _Contexto, m: Movimiento) -> Asiento:
    avisos = []
    tc_txt = _tc(m.concepto)
    candidatos = []
    for c in ctx.todos:
        if (c.hoja == m.hoja or c.fecha != m.fecha or not ctx.libre(c)
                or c.es_entrada == m.es_entrada
                or ctx.moneda(c) == ctx.moneda(m)
                or tipo_de(c.concepto) != "CAMBIO"):
            continue
        usd, pen = (m, c) if ctx.moneda(m) == "USD" else (c, m)
        implicito = pen.monto / usd.monto
        tc = float(tc_txt or _tc(c.concepto) or implicito)
        error = abs(implicito - tc) / tc
        if error <= TOLERANCIA_TC:
            # Las filas con la misma nota van juntas: una operación errada del
            # banco y su reverso no se mezclan con el cambio correcto.
            notas_distintas = _notas(m.concepto) != _notas(c.concepto)
            candidatos.append((notas_distintas, error, c.fila, c))
    par = min(candidatos, key=lambda x: x[:3])[3] if candidatos else None

    if ctx.moneda(m) == "USD":
        usd, pen = m, par
    else:
        usd, pen = par, m
    tc_txt = tc_txt or (_tc(par.concepto) if par else None)
    if tc_txt is None and usd and pen:
        tc_txt = f"{pen.monto / usd.monto:.4f}"
        avisos.append("El concepto no trae TC: lo calculé con los montos.")
    if par is None:
        avisos.append("No encontré la otra moneda de este cambio (mismo día, "
                      "sentido contrario). Completa la línea que falta.")

    monto_usd = usd.monto if usd else None
    texto_monto = fmt.monto_corto(monto_usd, "USD") if monto_usd else "$?"
    desc = ctx.descripcion(m, f"CAMBIO MONEDA TC {tc_txt or '?'} {texto_monto}")

    lineas = [ctx.linea_contable(
        m, desc, "ganancia_cambio", "DIF. DE CAMBIO",
        monto_manual=True,
        nota=(f"Monto según AX. Ganancia: {ctx.contables.get('ganancia_cambio')} "
              f"(crédito) · Pérdida: {ctx.contables.get('perdida_cambio')} "
              "(débito)"))]
    for mov in (pen, usd):
        if mov:
            lineas.append(ctx.linea_banco(mov, desc, mov.monto, mov.es_entrada))
    ctx.usar(pen, usd)
    return Asiento("CAMBIO MONEDA", desc, lineas, _origen(pen, usd), avisos)


# --------------------------------------------------------------- principal
ARMADORES = {"OVERNIGHT": _overnight, "BCR": _bcr, "CAMBIO": _cambio,
             "REEMBOLSO": _reembolso}


def rango_mes(anio: int, mes: int) -> tuple[date, date]:
    return date(anio, mes, 1), date(anio, mes, monthrange(anio, mes)[1])


def desde_lectura(anio: int, mes: int) -> date:
    """Se leen también ~45 días previos para encontrar cargos de overnight."""
    return rango_mes(anio, mes)[0] - timedelta(days=45)


def procesar(por_hoja: dict[str, list[Movimiento]], cfg: dict, empresa: str,
             anio: int, mes: int) -> dict:
    ctx = _Contexto(por_hoja, cfg, empresa)
    inicio, fin = rango_mes(anio, mes)

    # Mismo orden que el Excel: pestaña por pestaña y de arriba hacia abajo.
    # Un BCR o un cambio aparece donde está su primera fila pendiente.
    orden_hojas = {h: i for i, h in enumerate(por_hoja)}
    pendientes = sorted(
        (m for m in ctx.todos
         if m.azul and not m.codigo and inicio <= m.fecha <= fin),
        key=lambda m: (orden_hojas[m.hoja], m.fila))
    aplicadas = sum(1 for m in ctx.todos
                    if m.azul and m.codigo and inicio <= m.fecha <= fin)

    asientos, no_reconocidas = [], []
    for m in pendientes:
        if (m.hoja, m.fila) in ctx.usados:
            continue
        tipo = tipo_de(m.concepto)
        if tipo is None:
            ctx.usar(m)
            no_reconocidas.append(_origen(m)[0])
            continue
        asientos.append(ARMADORES[tipo](ctx, m))

    return {
        "empresa": empresa,
        "codigo_ax": ctx.empresa_ax,
        "prefijo_lote": ctx.emp.get("prefijo_lote", ""),
        "orden_hojas": list(por_hoja),
        "periodo": f"{mes:02d}/{anio}",
        "pendientes": len(pendientes),
        "aplicadas": aplicadas,
        "asientos": [a.a_dict() for a in asientos],
        # Para conciliar: filas del mes que ya tienen código de lote en el Excel.
        "con_codigo": [{**_origen(m)[0], "codigo": m.codigo}
                       for m in ctx.todos
                       if m.codigo and inicio <= m.fecha <= fin],
        "no_reconocidas": no_reconocidas,
    }
