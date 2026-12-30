"""Clasifica las filas pendientes, las empareja y arma los asientos AX."""

import re
from calendar import monthrange
from datetime import date, timedelta

from . import formato as fmt
from .modelos import Asiento, Linea, Movimiento

# Con los errores de tipeo habituales: OVERNIGTH, OVERNGHT, OVERNIGH, OVER NIGHT...
OVERNIGHT = r"(?:OVE\w*NIGHT|\bOVE\w*[\s-]?NI?(?:GHT|GTH|HGT|HTG|TGH|GH|GT|HT)\b)"
RE_OVERNIGHT = re.compile(OVERNIGHT)
RE_OVERNIGHT_CLAVE = re.compile(OVERNIGHT + r"\s*(.*?)\s*TASA", re.S)
# Red de seguridad: empieza con O y trae "TASA 4.17", se escriba como se escriba.
# Se exige el número porque TASA también es el prefijo de lote de TIRO ALTO.
RE_O_CON_TASA = re.compile(r"^\s*O.*\bTASA\s*:?\s*\d")
RE_O_CLAVE = re.compile(r"^\s*O.*?\b(DEL?\s+\d.*?)\s*TASA")
RE_TASA = re.compile(r"TASA\s*([\d.]+)\s*%")
RE_BCR = re.compile(r"^(BCR\b|TRANS?F\w*\.?\s*(A|DE)?\s*\d{3}\b)")
RE_COMO_BCR = re.compile(r"\bCOMO\s+BCR\b")
RE_BANCO_BCR = re.compile(r"\b(?:DEL?|AL|A)\s+([A-Z]+)")
# "CAMBIO DOLARES", y también "CAMBIO CON TASA TC 3.40", "CAMBIO MONEDA",
# "VENTA USD"... CAMBIO solo no basta ("CAMBIO DE CHEQUE").
RE_CAMBIO = re.compile(
    r"\b(CAMBIO|VENTA|COMPRA)\s+(DE\s+)?(D[OÓ]LAR|USD\b|US?\$|\$)"
    r"|\bCAMBIO\b.*(\bD[OÓ]LAR|\bMONEDA|\bUSD\b|\$|\bT[/.]?C\b|\bTASA\s*:?\s*\d)")
RE_TC = re.compile(r"\bT[/.]?C\.?\s*:?\s*(\d[\d.]*\d)")
RE_REEMBOLSO = re.compile(r"\bREEMBOL\w*\s+(DE\s+)?CAJA")

RE_MENCIONA_BCR = re.compile(r"\bBCR\b")
DIAS_MAX_BCR = 7  # para sugerir la pareja de un BCR que entra otro día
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
    if RE_O_CON_TASA.search(texto):
        return "OVERNIGHT"
    return None


def _id(m: Movimiento) -> tuple[str, int]:
    return (m.hoja, m.fila)


def _lado(m: Movimiento) -> str:
    return "DEBE" if m.es_entrada else "HABER"


class _Contexto:
    def __init__(self, por_hoja, cfg, empresa, manuales=()):
        self.cfg = cfg
        self.emp = cfg["empresas"][empresa]
        self.hojas = self.emp["hojas"]
        self.empresa_ax = self.emp.get("codigo_ax") or "¿código AX?"
        self.contables = {**cfg["cuentas_contables"],
                          **self.emp.get("cuentas_contables", {})}
        self.iniciales = cfg["iniciales"]
        self.todos = [m for movs in por_hoja.values() for m in movs]
        self.usados: set[tuple[str, int]] = set()
        self.re_propia = self._patron_propia(empresa)
        self.re_grupo = self._patron_grupo(empresa)
        # Lo que el usuario clasificó a mano manda sobre la glosa.
        self.forzado: dict[tuple[str, int], str] = {}  # fila -> tipo
        self.manual_de: dict[tuple[str, int], dict] = {}  # fila -> clasificación
        self.par: dict[tuple[str, int], Movimiento] = {}  # fila -> su otra fila
        self.cargo_fijo: dict[tuple[str, int], Movimiento] = {}  # abono -> cargo
        self.manuales_invalidos: list[dict] = []
        for manual in manuales:
            motivo = self._aplicar_manual(manual)
            if motivo:
                self.manuales_invalidos.append({**manual, "motivo": motivo})
        self.cruzadas = self._buscar_cruzadas()  # fila -> la otra empresa
        self.cargo_de = emparejar_overnights(self.todos, self.tipo, self.cargo_fijo)

    # -- clasificación a mano ------------------------------------------------
    def tipo(self, m: Movimiento) -> str | None:
        return (self.forzado.get(_id(m)) or tipo_de(m.concepto)
                or ("BCR" if _id(m) in self.cruzadas
                    or self.re_propia.search(m.concepto.upper())
                    or RE_COMO_BCR.search(m.concepto.upper()) else None))

    def _patron_grupo(self, empresa: str):
        """Transferencia de o hacia otra empresa del grupo."""
        def nombres(clave):
            e = self.cfg["empresas"][clave]
            return {n.upper() for n in (clave, e.get("codigo_ax"),
                                        e.get("nombre_registro")) if n}
        # Cada nombre apunta a su empresa: "ICP", "IPSA" e "INTERNATIONAL" son una.
        self.empresa_de = {n: clave for clave in self.cfg["empresas"]
                           if clave != empresa for n in nombres(clave) - nombres(empresa)}
        if not self.empresa_de:
            return None
        opciones = "|".join(re.escape(n) for n in sorted(self.empresa_de, key=len, reverse=True))
        return re.compile(rf"^TRANS?F\w*\.?\s*(?:(?:AL?|DEL?)\s+)?({opciones})\b")

    def _buscar_cruzadas(self) -> dict[tuple[str, int], str]:
        """BCR hecho a través de otra empresa: se le transfiere en un banco y
        ella devuelve lo mismo en otro (ICP le da a ECSA en el BCP y ECSA le da
        a ICP en el BBVA). En cada empresa equivale a un BCR.

        Solo cuenta si están las dos filas (mismo día, moneda, empresa y
        monto) o si la glosa dice "COMO BCR". Una transferencia suelta a otra
        empresa no es un BCR y queda sin reconocer."""
        if self.re_grupo is None:
            return {}
        con = []
        for m in self.todos:
            hallada = self.re_grupo.search(m.concepto.upper())
            if hallada and _id(m) not in self.forzado and tipo_de(m.concepto) is None:
                con.append((m, self.empresa_de[hallada.group(1)]))
        cruzadas = {_id(m): e for m, e in con if RE_COMO_BCR.search(m.concepto.upper())}
        for s, emp_s in con:
            for e, emp_e in con:
                if (not s.es_entrada and e.es_entrada and emp_s == emp_e
                        and s.fecha == e.fecha and s.hoja != e.hoja
                        and self.moneda(s) == self.moneda(e)
                        and 0 <= round(s.haber - e.debe, 2) <= TOLERANCIA_COMISION):
                    cruzadas[_id(s)] = cruzadas[_id(e)] = emp_s
        return cruzadas

    def _patron_propia(self, empresa: str):
        """"TRANSF. DE ECSA BBVA" en el Excel de ECSA es un BCR: la transferencia
        nombra a la misma empresa y a uno de sus bancos. Si nombra a otra
        empresa no lo es, y queda sin reconocer."""
        nombres = {empresa, self.emp.get("codigo_ax"), self.emp.get("nombre_registro")}
        bancos = {h["banco"].split()[0] for h in self.hojas.values()}

        def opciones(textos):
            return "|".join(re.escape(t.upper()) for t in sorted(filter(None, textos)))
        return re.compile(rf"^TRANS?F\w*\.?\s*(?:(?:AL?|DEL?)\s+)?(?:{opciones(nombres)})"
                          rf"\s+(?:AL?\s+|DEL?\s+)?({opciones(bancos)})\b")

    def banco_mencionado(self, m: Movimiento) -> str | None:
        """El banco de la otra cuenta, según la glosa. En una cruzada la glosa
        nombra el banco de esta misma cuenta, así que no dice cuál es la otra."""
        if self.re_grupo and self.re_grupo.search(m.concepto.upper()):
            return None
        propia = self.re_propia.search(m.concepto.upper())
        return propia.group(1) if propia else _banco_mencionado(m.concepto)

    def _ubicar(self, ref: dict, tomadas: set) -> Movimiento | None:
        """La fila del Excel que el usuario clasificó. Se busca por contenido,
        no por número, para que valga aunque se inserten filas. Si solo se
        corrigió la glosa, también se reconoce (si no hay dudas)."""
        def igual(m):
            return (m.hoja == ref["hoja"] and fmt.fecha_linea(m.fecha) == ref["fecha"]
                    and _lado(m) == ref["lado"]
                    and abs(m.monto - float(ref["monto"])) < 0.005)
        parecidas = [m for m in self.todos if igual(m)]
        exactas = [m for m in parecidas
                   if m.concepto == ref["concepto"] and _id(m) not in tomadas]
        if exactas:
            return next((m for m in exactas if m.fila == ref.get("fila")), exactas[0])
        if len(parecidas) == 1 and _id(parecidas[0]) not in tomadas:
            return parecidas[0]
        return None

    def _aplicar_manual(self, manual: dict) -> str | None:
        """Registra una clasificación; devuelve el motivo si no se puede."""
        tipo, tomadas, movs = manual.get("tipo"), set(self.manual_de), []
        if tipo not in ARMADORES:
            return "Tipo de operación desconocido."
        if len(manual["filas"]) not in (1, 2):
            return "Una operación lleva una o dos filas."
        for ref in manual["filas"]:
            m = self._ubicar(ref, tomadas)
            if m is None:
                return (f"No encontré en el Excel la fila de {ref['hoja']} del "
                        f"{ref['fecha']} por {float(ref['monto']):,.2f}.")
            tomadas.add(_id(m))
            movs.append(m)
        if len(movs) == 2:
            motivo = self._motivo_invalido(tipo, *movs)
            if motivo:
                return motivo
            a, b = movs
            if tipo == "OVERNIGHT":
                abono, cargo = (a, b) if a.es_entrada else (b, a)
                self.cargo_fijo[_id(abono)] = cargo
            else:
                self.par[_id(a)], self.par[_id(b)] = b, a
        for m in movs:
            self.forzado[_id(m)] = tipo
            self.manual_de[_id(m)] = manual
        return None

    def _motivo_invalido(self, tipo, a: Movimiento, b: Movimiento) -> str | None:
        if a.es_entrada == b.es_entrada:
            return "Las dos filas van en el mismo sentido: una debe entrar y la otra salir."
        if tipo == "OVERNIGHT":
            abono, cargo = (a, b) if a.es_entrada else (b, a)
            if a.hoja != b.hoja:
                return "El cargo y el abono de un overnight van en la misma pestaña."
            if cargo.fecha > abono.fecha or cargo.haber > abono.debe:
                return "El cargo tiene que ser anterior al abono y no mayor que él."
            return None
        # En la misma cuenta solo tiene sentido si vuelve otro día: sale el 23
        # como mutuo y regresa el 24 (se arma con la cuenta puente).
        if a.hoja == b.hoja and (tipo != "BCR" or a.fecha == b.fecha):
            return "Las dos filas son de la misma cuenta."
        if (self.moneda(a) == self.moneda(b)) == (tipo == "CAMBIO"):
            return ("Un cambio de moneda va entre soles y dólares." if tipo == "CAMBIO"
                    else "Las dos cuentas tienen que ser de la misma moneda.")
        return None

    def dato_manual(self, m: Movimiento, clave: str) -> str | None:
        """Tasa o TC escrito a mano ("4.10"), si es un número válido."""
        texto = str(self.manual_de.get(_id(m), {}).get(clave) or "").strip()
        return texto if re.fullmatch(r"\d+(\.\d+)?", texto) and float(texto) else None

    def banco(self, m: Movimiento) -> str:
        return self.hojas[m.hoja]["banco"]

    def moneda(self, m: Movimiento) -> str:
        return self.hojas[m.hoja]["moneda"]

    def usar(self, *movs):
        for m in movs:
            if m is not None:
                self.usados.add((m.hoja, m.fila))

    def libre(self, m: Movimiento) -> bool:
        return (_id(m) not in self.usados and _id(m) not in self.par
                and not m.codigo)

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
             "lado": _lado(m),
             "referencia": referencia}
            for m in movs if m is not None]


# --------------------------------------------------------------- OVERNIGHT
def _clave_overnight(concepto: str) -> str:
    texto = concepto.upper()
    encontrado = RE_OVERNIGHT_CLAVE.search(texto) or RE_O_CLAVE.search(texto)
    return " ".join(encontrado.group(1).split()) if encontrado else ""


TASA_MIN, TASA_MAX = 0.3, 12.0  # % anual razonable para un overnight
DIAS_MAX_OVERNIGHT = 10


def _tasa_concepto(concepto: str) -> float | None:
    encontrado = RE_TASA.search(concepto.upper())
    try:
        return float(encontrado.group(1)) if encontrado else None
    except ValueError:
        return None


def _parece_overnight(m: Movimiento, tipo_fila=None) -> bool:
    """Por la glosa, o una fila pintada que no calza con otro tipo (glosa
    mal escrita)."""
    tipo = tipo_fila(m) if tipo_fila else tipo_de(m.concepto)
    return tipo == "OVERNIGHT" or (tipo is None and m.azul)


def emparejar_overnights(todos: list[Movimiento], tipo_fila=None,
                         fijos: dict | None = None) -> dict:
    """Para cada abono de overnight, su cargo: misma pestaña, el cargo antes y
    por menos, con un interés que da una tasa anual razonable. Se prefiere el
    de la misma glosa ("DEL x AL y"), el que tiene la tasa del concepto y el
    más cercano. Cada cargo se usa una sola vez.
    `fijos` son los pares que el usuario unió a mano: no se tocan.
    Devuelve {(hoja, fila) del abono: cargo}."""
    tipo_fila = tipo_fila or (lambda m: tipo_de(m.concepto))
    pares = dict(fijos or {})
    usados = {_id(c) for c in pares.values()}
    abonos = sorted((m for m in todos if m.es_entrada and _id(m) not in pares
                     and _parece_overnight(m, tipo_fila)),
                    key=lambda m: (m.fecha, m.fila))
    cargos = [m for m in todos if not m.es_entrada and _parece_overnight(m, tipo_fila)]
    for a in abonos:
        clave_a = _clave_overnight(a.concepto)
        tasa_a = _tasa_concepto(a.concepto)
        opciones = []
        for c in cargos:
            dias = (a.fecha - c.fecha).days
            if (c.hoja != a.hoja or (c.hoja, c.fila) in usados
                    or not 0 <= dias <= DIAS_MAX_OVERNIGHT or not c.haber < a.debe):
                continue
            # dias 0: el Excel trae el abono con la misma fecha que el cargo.
            implicita = (a.debe - c.haber) / c.haber * 360 / max(dias, 1) * 100
            if not TASA_MIN <= implicita <= TASA_MAX:
                continue
            # Ninguno de los dos dice OVERNIGHT: solo si ambos están pintados.
            if tipo_fila(a) != "OVERNIGHT" and tipo_fila(c) != "OVERNIGHT":
                if not (a.azul and c.azul):
                    continue
            tasa = tasa_a or _tasa_concepto(c.concepto)
            opciones.append((
                not clave_a or _clave_overnight(c.concepto) != clave_a,
                abs(implicita - tasa) if tasa else 1.0,
                dias, -c.fila, c))
        if opciones:
            cargo = min(opciones, key=lambda x: x[:4])[4]
            usados.add((cargo.hoja, cargo.fila))
            pares[(a.hoja, a.fila)] = cargo
    return pares


def _overnight(ctx: _Contexto, m: Movimiento) -> Asiento:
    avisos = []
    cargo = ctx.cargo_de.get(_id(m)) if m.es_entrada else None
    en_glosa = RE_TASA.search(m.concepto.upper())
    if not en_glosa and cargo and _id(m) in ctx.manual_de:
        en_glosa = RE_TASA.search(cargo.concepto.upper())
    tasa_txt = ctx.dato_manual(m, "tasa") or (en_glosa and en_glosa.group(1))
    tasa = f"{fmt.tasa(tasa_txt)}% " if tasa_txt else ""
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
    if cargo:
        capital = cargo.haber
        if _id(m) in ctx.cargo_fijo:
            dias = max((m.fecha - cargo.fecha).days, 1)
            implicita = (m.debe - capital) / capital * 360 / dias * 100
            if not TASA_MIN <= implicita <= TASA_MAX:
                avisos.append(f"Con ese cargo la tasa anual saldría {implicita:.2f}%: "
                              "revisa que sea el correcto.")
        elif _clave_overnight(cargo.concepto) != _clave_overnight(m.concepto):
            avisos.append(f"La glosa del cargo ({cargo.hoja} fila {cargo.fila}) no "
                          "coincide con la del abono; lo emparejé por montos. Revísalo.")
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


def _avisos_manual(ctx: _Contexto, *movs) -> list[str]:
    """Lo que conviene revisar en dos filas que el usuario unió a mano."""
    a, b = movs
    if a is None or b is None or _id(a) not in ctx.par:
        return []
    avisos = []
    if a.fecha != b.fecha and ctx.tipo(a) != "BCR":  # el BCR usa la cuenta puente
        avisos.append(f"Las filas tienen fechas distintas ({fmt.fecha_linea(a.fecha)} "
                      f"y {fmt.fecha_linea(b.fecha)}).")
    for m in movs:
        if m.codigo:
            avisos.append(f"{m.hoja} fila {m.fila} ya tiene el lote {m.codigo} en el "
                          "Excel: revisa que no esté aplicada.")
    if ctx.moneda(a) == ctx.moneda(b):
        salida, entrada = (b, a) if a.es_entrada else (a, b)
        diferencia = round(salida.haber - entrada.debe, 2)
        if diferencia < 0:
            avisos.append(f"Entra más de lo que sale ({-diferencia:,.2f}): el asiento "
                          "no cuadra.")
        elif diferencia > TOLERANCIA_COMISION:
            avisos.append(f"La diferencia ({diferencia:,.2f}) es alta para ser una comisión.")
    return avisos


def _traspaso(ctx: _Contexto, m: Movimiento, tipo: str):
    """Busca la otra cuenta de un traspaso entre cuentas propias (mismo día,
    misma moneda, sentido contrario, la salida igual o algo mayor por la
    comisión). Devuelve (salida, entrada); la que no se encuentre es None."""
    if _id(m) in ctx.par:
        par = ctx.par[_id(m)]
        return (par, m) if m.es_entrada else (m, par)

    def coincide(mov_concepto: Movimiento, mov_banco: Movimiento) -> bool:
        """¿El banco que nombra un concepto es el de la otra fila?"""
        if tipo != "BCR":
            return True
        nombre = ctx.banco_mencionado(mov_concepto)
        etiqueta = ctx.banco(mov_banco).upper()
        return nombre is None or nombre in etiqueta or etiqueta in nombre

    def puntaje(c: Movimiento):
        salida, entrada = (m, c) if not m.es_entrada else (c, m)
        diferencia = round(salida.haber - entrada.debe, 2)
        if diferencia < 0 or diferencia > TOLERANCIA_COMISION:
            return None
        # Ambos lados deben nombrar al otro: "BCR AL SANTANDER" con "BCR DEL BCP".
        fallos = (not coincide(m, c)) + (not coincide(c, m))
        # Una cruzada va con la otra transferencia de la misma empresa.
        fallos += 2 * (ctx.cruzadas.get(_id(m)) != ctx.cruzadas.get(_id(c)))
        return (fallos, diferencia, c.fila)

    candidatos = []
    for c in ctx.todos:
        if (c.hoja == m.hoja or c.fecha != m.fecha or not ctx.libre(c)
                or c.es_entrada == m.es_entrada
                or ctx.moneda(c) != ctx.moneda(m)
                or ctx.tipo(c) != tipo):
            continue
        p = puntaje(c)
        if p is not None:
            candidatos.append((p, c))
    par = min(candidatos, key=lambda x: x[0])[1] if candidatos else None
    if par is None:
        return (None, m) if m.es_entrada else (m, None)
    return (par, m) if m.es_entrada else (m, par)


def _posible_otro_dia(ctx: _Contexto, m: Movimiento) -> str:
    """Para un BCR sin pareja: la fila de otro día que podría ser la suya."""
    opciones = []
    for c in ctx.todos:
        if (not ctx.libre(c) or c.es_entrada == m.es_entrada or c.fecha == m.fecha
                or ctx.moneda(c) != ctx.moneda(m)
                or not (ctx.tipo(c) == "BCR" or RE_MENCIONA_BCR.search(c.concepto.upper()))):
            continue
        salida, entrada = (c, m) if m.es_entrada else (m, c)
        dias = (entrada.fecha - salida.fecha).days
        diferencia = round(salida.haber - entrada.debe, 2)
        if 0 < dias <= DIAS_MAX_BCR and 0 <= diferencia <= TOLERANCIA_COMISION:
            opciones.append((dias, diferencia, c.fila, c))
    if not opciones:
        return ""
    c = min(opciones, key=lambda x: x[:3])[3]
    return (f" Podría ser la de {c.hoja} fila {c.fila}, del {fmt.fecha_linea(c.fecha)} "
            f"({c.concepto}): si es esa, únelas con \"Corregir tipo o pareja\".")


AVISO_SIN_PAR = ("No encontré la otra cuenta (mismo día, misma moneda, mismo "
                 "monto). Completa la línea que falta.")


def _bcr(ctx: _Contexto, m: Movimiento) -> Asiento:
    avisos = []
    mencionado = ctx.banco_mencionado(m)
    salida, entrada = _traspaso(ctx, m, "BCR")
    if salida is None or entrada is None:
        avisos.append(AVISO_SIN_PAR + _posible_otro_dia(ctx, m))
    avisos += _avisos_manual(ctx, salida, entrada)
    moneda = ctx.moneda(m)

    banco_sal = ctx.banco(salida) if salida else (mencionado or "?")
    banco_ent = ctx.banco(entrada) if entrada else (mencionado or "?")
    monto = entrada.debe if entrada else salida.haber
    otro_dia = bool(salida and entrada and salida.fecha != entrada.fecha)
    primero = min((salida, entrada), key=lambda x: x.fecha) if otro_dia else m
    desc = ctx.descripcion(
        primero, f"BCR DEL {banco_sal} AL {banco_ent} {fmt.monto_corto(monto, moneda)}")

    if otro_dia:
        # Cada fecha tiene que cuadrar sola: la cuenta puente guarda el monto
        # desde que sale de un banco hasta que entra en el otro.
        comision = round(salida.haber - entrada.debe, 2)
        lineas = [
            ctx.linea_banco(entrada, desc, entrada.debe, entrada=True),
            ctx.linea_contable(entrada, desc, "puente", "LIQUIDACIONES VARIAS",
                               credito=entrada.debe),
            ctx.linea_contable(salida, desc, "puente", "LIQUIDACIONES VARIAS",
                               debito=entrada.debe),
            *([ctx.linea_contable(salida, desc, "comision", "GASTOS BANCARIOS",
                                  debito=comision, nota=ctx.emp.get("nota_comision", ""))]
              if comision > 0 else []),
            ctx.linea_banco(salida, desc, salida.haber, entrada=False),
        ]
        ctx.usar(salida, entrada)
        return Asiento("BCR", desc, lineas, _origen(salida, entrada), avisos)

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
    avisos += _avisos_manual(ctx, salida, entrada)
    desc = ctx.descripcion(m, "REEMBOL CAJA")
    lineas = []
    if entrada:
        lineas.append(ctx.linea_banco(entrada, desc, entrada.debe, entrada=True))
    if salida:
        lineas.append(ctx.linea_banco(salida, desc, salida.haber, entrada=False))
    if (salida and entrada and _id(m) not in ctx.par
            and round(salida.haber - entrada.debe, 2) > 0):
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
    tc_txt = ctx.dato_manual(m, "tc") or _tc(m.concepto)
    unido = ctx.par.get(_id(m))
    candidatos = []
    for c in () if unido else ctx.todos:
        if (c.hoja == m.hoja or c.fecha != m.fecha or not ctx.libre(c)
                or c.es_entrada == m.es_entrada
                or ctx.moneda(c) == ctx.moneda(m)
                or ctx.tipo(c) != "CAMBIO"):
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
    par = unido or (min(candidatos, key=lambda x: x[:3])[3] if candidatos else None)
    avisos += _avisos_manual(ctx, m, par)

    if ctx.moneda(m) == "USD":
        usd, pen = m, par
    else:
        usd, pen = par, m
    tc_txt = tc_txt or (_tc(par.concepto) if par else None)
    if tc_txt is None and usd and pen:
        tc_txt = f"{pen.monto / usd.monto:.4f}"
        avisos.append("El concepto no trae TC: lo calculé con los montos.")
    elif unido:
        implicito = pen.monto / usd.monto
        if abs(implicito - float(tc_txt)) / float(tc_txt) > TOLERANCIA_TC:
            avisos.append(f"Con esos montos el TC sería {implicito:.4f}, no {tc_txt}: "
                          "revísalo.")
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


# ---------------------------------------------------- registro de overnights
MESES = ["ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO", "JULIO",
         "AGOSTO", "SETIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE"]


def registro_overnights(ctx: _Contexto, inicio: date, fin: date) -> list[dict]:
    """Una fila por overnight cuyo abono (HASTA) cae en el mes, aplicado o
    no, con el formato de la hoja OVERNIGHT."""
    reg = ctx.cfg.get("registro_overnight", {})
    bancos = reg.get("bancos", {})
    nombre = ctx.emp.get("nombre_registro") or ctx.emp.get("nombre") or ""
    orden = {h: i for i, h in enumerate(ctx.hojas)}
    filas = []
    for a in ctx.todos:
        if not (a.es_entrada and inicio <= a.fecha <= fin
                and _parece_overnight(a, ctx.tipo)):
            continue
        cargo = ctx.cargo_de.get((a.hoja, a.fila))
        if cargo is None and ctx.tipo(a) != "OVERNIGHT":
            continue  # fila pintada sin cargo: no es un overnight
        avisos = []
        if cargo:
            capital = cargo.haber
            if (_id(a) not in ctx.cargo_fijo
                    and _clave_overnight(cargo.concepto) != _clave_overnight(a.concepto)):
                avisos.append("Glosas distintas entre cargo y abono; emparejado por montos.")
            if cargo.fecha == a.fecha:
                avisos.append("El cargo y el abono tienen la misma fecha en el Excel.")
        elif a.debe < 1000:
            capital = None  # solo intereses (p. ej. una regularización)
            avisos.append("Solo intereses (regularización): revisa a qué overnight corresponde.")
        elif a.debe % 1000 == 0:
            continue  # vuelve el capital sin intereses: no hay nada que registrar
        else:
            capital = float(int(a.debe // 1000) * 1000)
            avisos.append("No encontré el cargo: capital estimado redondeando a miles.")
        tasa = (float(ctx.dato_manual(a, "tasa") or 0) or _tasa_concepto(a.concepto)
                or (cargo and _tasa_concepto(cargo.concepto)))
        if not tasa:
            avisos.append("La glosa no trae la tasa.")
        moneda = ctx.moneda(a)
        etiqueta = ctx.banco(a).split(" ")[0]
        interes = round(a.debe - (capital or 0), 2)
        filas.append({
            "desde": fmt.fecha_linea(cargo.fecha) if cargo else "",
            "hasta": fmt.fecha_linea(a.fecha),
            "mes": MESES[a.fecha.month - 1],
            "empresa": nombre,
            "banco": bancos.get(etiqueta, etiqueta),
            "moneda": moneda,
            "capital": capital,
            "tasa": f"{tasa:.2f}%" if tasa else "",
            "dias": (a.fecha - cargo.fecha).days if cargo else None,
            "interes": interes,
            "total_usd": interes if moneda == "USD" else None,
            "origen": _origen(*(x for x in (cargo, a) if x)),
            # Código de lote AX en el Excel del banco (None = aún sin aplicar).
            "cod_cargo": cargo.codigo if cargo else None,
            "cod_abono": a.codigo,
            "avisos": avisos,
            "_orden": (orden.get(a.hoja, 99), cargo.fecha if cargo else a.fecha, a.fila),
        })
    filas.sort(key=lambda f: f.pop("_orden"))
    return filas


# --------------------------------------------------------------- principal
ARMADORES = {"OVERNIGHT": _overnight, "BCR": _bcr, "CAMBIO": _cambio,
             "REEMBOLSO": _reembolso}


def rango_mes(anio: int, mes: int) -> tuple[date, date]:
    return date(anio, mes, 1), date(anio, mes, monthrange(anio, mes)[1])


def desde_lectura(anio: int, mes: int) -> date:
    """Se leen también ~45 días previos para encontrar cargos de overnight."""
    return rango_mes(anio, mes)[0] - timedelta(days=45)


def procesar(por_hoja: dict[str, list[Movimiento]], cfg: dict, empresa: str,
             anio: int, mes: int, manuales=()) -> dict:
    """`manuales`: lo que el usuario clasificó a mano, como lista de
    {id, tipo, filas: [{hoja, fila, fecha, concepto, lado, monto}], tasa, tc}."""
    ctx = _Contexto(por_hoja, cfg, empresa, manuales)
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
        tipo = ctx.tipo(m)
        if tipo is None:
            ctx.usar(m)
            no_reconocidas.append(_origen(m)[0])
            continue
        asiento = ARMADORES[tipo](ctx, m)
        asiento.manual = next(
            (ctx.manual_de[k]["id"] for o in asiento.origen if not o["referencia"]
             and (k := (o["hoja"], o["fila"])) in ctx.manual_de), None)
        asientos.append(asiento)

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
        "manuales_invalidos": ctx.manuales_invalidos,
        # Todas las filas leídas (también las previas, por los cargos de
        # overnight, y unos días más, por los BCR que entran el otro mes) para poder elegir a mano con cuál va cada una.
        "movimientos": [{**_origen(m)[0], "codigo": m.codigo, "azul": m.azul}
                        for m in ctx.todos
                        if m.fecha <= fin + timedelta(days=DIAS_MAX_BCR)],
        "registro_overnight": registro_overnights(ctx, inicio, fin),
    }
