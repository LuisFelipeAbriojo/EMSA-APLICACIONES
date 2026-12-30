"""Pruebas con datos inventados (nunca subir Excel reales al repo).

Ejecutar:  python -m unittest discover tests
"""

import unittest
from datetime import date

from aplicador import formato as fmt
from aplicador.lector import patron_codigo
from aplicador.modelos import Movimiento
from aplicador.operaciones import procesar, tipo_de

CFG = {
    "iniciales": "LA",
    "color_azul": "FFA4C2F4",
    "cuentas_contables": {
        "overnight": "10510003", "intereses": "77210001", "comision": "95391007", "puente": "42120009",
        "ganancia_cambio": "77610001", "perdida_cambio": "67610001",
    },
    "registro_overnight": {"bancos": {"SBK": "SCOTIABANK"}},
    "empresas": {
        "ONE": {
            "codigo_ax": "osac",
            "nombre_registro": "ONE SAC",
            "hojas": {
                "BCP$": {"banco": "BCP", "moneda": "USD", "cuenta": "BCPUSDONE"},
                "BCP S": {"banco": "BCP", "moneda": "PEN", "cuenta": "BCPSOLONE"},
                "BBVA$": {"banco": "BBVA", "moneda": "USD", "cuenta": "BBVAUSDONE"},
                "BBVA S": {"banco": "BBVA", "moneda": "PEN", "cuenta": "BBVASOLONE"},
                "IBK S": {"banco": "IBK", "moneda": "PEN", "cuenta": None},
                "IBK$": {"banco": "IBK", "moneda": "USD", "cuenta": "IBKUSDONE"},
            },
        }
    },
}


def mov(hoja, fila, dia, concepto, debe=0.0, haber=0.0, azul=True, codigo=None, mes=12):
    return Movimiento(hoja, fila, date(2026, mes, dia), concepto, debe, haber,
                      codigo, azul)


def correr(movs, manuales=()):
    por_hoja = {}
    for m in movs:
        por_hoja.setdefault(m.hoja, []).append(m)
    return procesar(por_hoja, CFG, "ONE", 2026, 12, manuales)


def manual(tipo, *movs, **extra):
    return {"id": "x1", "tipo": tipo, **extra, "filas": [
        {"hoja": m.hoja, "fila": m.fila, "fecha": fmt.fecha_linea(m.fecha),
         "concepto": m.concepto, "monto": m.monto,
         "lado": "DEBE" if m.es_entrada else "HABER"} for m in movs]}


class Formato(unittest.TestCase):
    def test_montos(self):
        self.assertEqual(fmt.monto_corto(74000, "USD"), "$74K")
        self.assertEqual(fmt.monto_corto(73001.71, "USD"), "$73K")
        self.assertEqual(fmt.monto_corto(12420.41, "PEN"), "S/12K")
        self.assertEqual(fmt.monto_corto(1_000_000, "PEN"), "S/1M")
        self.assertEqual(fmt.monto_corto(1_250_000, "PEN"), "S/1.25M")
        self.assertEqual(fmt.monto_corto(999_600, "PEN"), "S/1M")

    def test_tasa_y_fecha(self):
        self.assertEqual(fmt.tasa("4.10"), "4.1")
        self.assertEqual(fmt.tasa("2.98"), "2.98")
        self.assertEqual(fmt.fecha_corta(date(2026, 11, 30)), "301126")

    def test_tipos(self):
        self.assertEqual(tipo_de("OVENRNIGHT DEL 1 AL 2 TASA 2.98% PLAZO 1D"), "OVERNIGHT")
        self.assertEqual(tipo_de("BCR DEL BBVA"), "BCR")
        self.assertEqual(tipo_de("TRANSF. A 098"), "BCR")
        self.assertEqual(tipo_de("CAMBIO DOLARES CON ICP TC 3.4680"), "CAMBIO")
        self.assertIsNone(tipo_de("COMPRA RSAC BVP245"))
        self.assertEqual(tipo_de("REEMBOLSO DE CAJA"), "REEMBOLSO")

    def test_codigo_ax_por_prefijo(self):
        casos = {"OSAC-": ["OSAC-123456", "osac-1"], "T1": ["T123085605"],
                 "EC-": ["EC-4587915"], "RM": ["RM1129001"], "ECNA": ["ECNA108104"]}
        for prefijo, buenos in casos.items():
            for codigo in buenos:
                self.assertTrue(patron_codigo(prefijo).match(codigo.upper()), codigo)
        # Números de operación del banco guardados como texto: no son lotes.
        for malo in ["00000000", "00030000", "EXTORNARAN", "ES CAMBIO"]:
            self.assertIsNone(patron_codigo("ES").match(malo), malo)


class Asientos(unittest.TestCase):
    def test_bcr_sin_comision_empareja_aunque_la_otra_no_este_pintada(self):
        r = correr([
            mov("BCP$", 10, 1, "BCR DEL BBVA", debe=80000),
            mov("BBVA$", 20, 1, "BCR AL BCP", haber=80000, azul=False),
            mov("BBVA$", 21, 1, "COMISION BCR", haber=7.58, azul=False),
        ])
        a, = r["asientos"]
        self.assertEqual(a["descripcion"], "011226 LA BCR DEL BBVA AL BCP $80K")
        cuentas = [(l["cuenta"], l["debito"], l["credito"], l["tipo_tr"]) for l in a["lineas"]]
        self.assertEqual(cuentas, [("BBVAUSDONE", None, 80000, "003"),
                                   ("BCPUSDONE", 80000, None, "001")])

    def test_bcr_con_comision(self):
        r = correr([
            mov("BCP S", 10, 15, "BCR DEL IBK", debe=12000),
            mov("IBK S", 5, 15, "BCR AL BCP", haber=12005.30),
        ])
        a, = r["asientos"]
        self.assertEqual(a["descripcion"], "151226 LA BCR DEL IBK AL BCP S/12K")
        com, sal, ent = a["lineas"]
        self.assertEqual((com["cuenta"], com["debito"]), ("95391007", 5.3))
        self.assertTrue(sal["falta_cuenta"])
        self.assertEqual((sal["credito"], ent["debito"]), (12005.30, 12000))

    def test_bcr_mismo_monto_empareja_por_banco_de_ambos_lados(self):
        # Dos entradas iguales el mismo día: cada salida va con la que la nombra.
        r = correr([
            mov("BCP$", 5, 1, "BCR AL IBK", haber=125006),
            mov("BBVA$", 6, 1, "BCR AL IBK", haber=125000),
            mov("IBK$", 1, 1, "BCR DEL BBVA", debe=125000),
            mov("IBK$", 2, 1, "BCR DEL BCP", debe=125000),
        ])
        pares = {a["descripcion"]: [(o["hoja"], o["fila"]) for o in a["origen"]]
                 for a in r["asientos"]}
        self.assertEqual(pares, {
            "011226 LA BCR DEL BCP AL IBK $125K": [("BCP$", 5), ("IBK$", 2)],
            "011226 LA BCR DEL BBVA AL IBK $125K": [("BBVA$", 6), ("IBK$", 1)],
        })

    def test_transferencia_de_la_misma_empresa_es_bcr(self):
        r = correr([
            mov("BCP$", 1, 3, "TRANSF. DE ONE BBVA", debe=5000),
            mov("IBK$", 2, 3, "TRANSF. A ONE BCP", haber=5000),
            mov("BBVA$", 3, 3, "TRANSF. A ONE BCP", haber=5000),
        ])
        self.assertEqual(r["asientos"][0]["descripcion"], "031226 LA BCR DEL BBVA AL BCP $5K")
        # Sin la otra fila, el banco sale de la glosa y no el nombre de la empresa.
        a, = correr([mov("BCP$", 1, 3, "TRANSF. DE ONE BBVA", debe=5000)])["asientos"]
        self.assertEqual(a["descripcion"], "031226 LA BCR DEL BBVA AL BCP $5K")
        # Otra empresa: no es un traspaso entre cuentas propias.
        r = correr([mov("BCP$", 1, 3, "TRANSF. DE ECSA BBVA", debe=5000)])
        self.assertEqual((r["asientos"], len(r["no_reconocidas"])), ([], 1))

    def test_overnight_cargo_y_abono(self):
        r = correr([
            mov("BCP S", 1, 1, "OVERNIGHT DEL 1 AL 2 TASA 4.10% PLAZO 1D", haber=350000),
            mov("BCP S", 2, 2, "OVERNIGHT DEL 1 AL 2 TASA 4.10% PLAZO 1D", debe=350039.07),
        ])
        cargo, abono = r["asientos"]
        self.assertEqual(cargo["descripcion"], "011226 LA CARGO OVERNIGHT 4.1% S/350K")
        self.assertEqual([(l["cuenta"], l["debito"], l["credito"]) for l in cargo["lineas"]],
                         [("10510003", 350000, None), ("BCPSOLONE", None, 350000)])
        self.assertEqual(abono["descripcion"], "021226 LA ABONO OVERNIGHT 4.1% S/350K")
        self.assertEqual([(l["cuenta"], l["debito"], l["credito"]) for l in abono["lineas"]],
                         [("77210001", None, 39.07), ("10510003", None, 350000),
                          ("BCPSOLONE", 350039.07, None)])

    def test_overnight_con_errores_de_tipeo(self):
        for mal in ("OVERNIGTH", "OVERNGHT", "OVERNIGH", "OVERNIGT", "OVER NIGHT", "OVER-NIGTH",
                    "O/N", "OVNERIGHT", "OBERNAIT", "OVERNITE"):
            r = correr([
                mov("BCP S", 1, 18, f"{mal} DEL 18 AL 21 TASA 4.17% PLAZO 3D", haber=150000),
                mov("BCP S", 2, 21, "OVERNIGHT DEL 18 AL 21 TASA 4.17% PLAZO 3D", debe=150051.08),
            ])
            self.assertEqual([(a["descripcion"], a["avisos"]) for a in r["asientos"]],
                             [("181226 LA CARGO OVERNIGHT 4.17% S/150K", []),
                              ("211226 LA ABONO OVERNIGHT 4.17% S/150K", [])], mal)
        for otra in ("OVERHAUL MOTOR", "PAGO OVEN", "GOVERNANCE NIGERIA",
                     "OPERACION TASA-4451", "OTROS CARGOS", "PRESTAMO TASA 8%"):
            self.assertIsNone(tipo_de(otra))
        self.assertEqual(tipo_de("OPERAC. CAMBIO DOLARES TASA 3.40"), "CAMBIO")

    def test_abono_usa_cargo_del_mes_anterior_ya_aplicado(self):
        r = correr([
            mov("BCP S", 1, 30, "OVERNIGHT DEL 30 AL 1 TASA 4.15% PLAZO 1D",
                haber=700000, codigo="OSAC-1", mes=11),
            mov("BCP S", 2, 1, "OVERNIGHT DEL 30 AL 1 TASA 4.15% PLAZO 1D", debe=700079.07),
        ])
        a, = r["asientos"]
        self.assertEqual(a["lineas"][0]["credito"], 79.07)
        self.assertFalse(a["avisos"])

    def test_cambio_moneda(self):
        r = correr([
            mov("BCP$", 1, 12, "CAMBIO DOLARES CON ECNA TC 3.4000", haber=35000),
            mov("BCP S", 2, 12, "CAMBIO DOLARES CON ECNA TC 3.4000", debe=119000),
        ])
        a, = r["asientos"]
        self.assertEqual(a["descripcion"], "121226 LA CAMBIO MONEDA TC 3.4000 $35K")
        dif, pen, usd = a["lineas"]
        self.assertTrue(dif["monto_manual"])
        self.assertEqual((pen["cuenta"], pen["debito"], pen["tipo_tr"]), ("BCPSOLONE", 119000, "001"))
        self.assertEqual((usd["cuenta"], usd["credito"], usd["tipo_tr"]), ("BCPUSDONE", 35000, "003"))

    def test_cambio_con_tiro_alto_no_se_confunde_con_la_tasa(self):
        for glosa in ("CAMBIO DOLARES CON TASA TC 3.4000", "CAMBIO CON TASA TC 3.4000",
                      "CAMBIO TASA DOLARES T/C 3.4000", "CAMBIO DE MONEDA CON TASA T.C. 3.4000",
                      "VENTA USD A TASA TC 3.4000", "OPERACION CAMBIO CON TASA 3.4000"):
            r = correr([mov("BCP$", 1, 12, glosa, haber=35000),
                        mov("BCP S", 2, 12, glosa, debe=119000)])
            self.assertEqual([a["descripcion"] for a in r["asientos"]],
                             ["121226 LA CAMBIO MONEDA TC 3.4000 $35K"], glosa)
        for otra in ("CAMBIO DE CHEQUE", "CAMBIO DE ACEITE", "COMPRA RSAC BVP245"):
            self.assertIsNone(tipo_de(otra))

    def test_cambio_errado_y_su_reverso_no_se_mezclan_con_el_correcto(self):
        # El banco depositó los soles en BBVA S (error), lo revirtió y luego
        # hizo el cambio bien hacia BCP S.
        e = "CAMBIO DOLARES AL BCP TC 3.4725 (ERROR DEL BANCO)"
        r = correr([
            mov("BCP S", 50, 1, "CAMBIO DOLARES DEL BBVA TC 3.4725", debe=20835),
            mov("BBVA$", 688, 1, e, haber=6000),
            mov("BBVA$", 689, 1, e, debe=6000),
            mov("BBVA$", 690, 1, "CAMBIO DOLARES AL BCP TC 3.4725", haber=6000),
            mov("BBVA S", 648, 1, e, debe=20835),
            mov("BBVA S", 649, 1, e, haber=20835),
        ])
        pares = sorted(sorted((o["hoja"], o["fila"]) for o in a["origen"])
                       for a in r["asientos"])
        self.assertEqual(pares, [[("BBVA S", 648), ("BBVA$", 688)],
                                 [("BBVA S", 649), ("BBVA$", 689)],
                                 [("BBVA$", 690), ("BCP S", 50)]])

    def test_reembolso_caja(self):
        r = correr([
            mov("BCP S", 7, 26, "REEMBOLSO CAJA", haber=6945.91),
            mov("BCP$", 3, 26, "REEMBOLSO CAJA", debe=6945.91, azul=False),  # otra moneda
            mov("IBK S", 4, 26, "REEMBOLSO DE CAJA", debe=6945.91, azul=False),
        ])
        a, = r["asientos"]
        self.assertEqual(a["descripcion"], "261226 LA REEMBOL CAJA")
        self.assertEqual([(l["debito"], l["credito"], l["tipo_tr"]) for l in a["lineas"]],
                         [(6945.91, None, "001"), (None, 6945.91, "003")])
        self.assertEqual([o["hoja"] for o in a["origen"]], ["IBK S", "BCP S"])

    def test_abono_con_glosa_mal_escrita_se_empareja_por_montos(self):
        r = correr([
            mov("BCP S", 1, 1, "OVERNIGHT DEL 1 AL 3 TASA 4.12% PLAZO 2D", haber=450000),
            mov("BCP S", 2, 2, "OVERNIGHT DEL 2 AL 3 TASA 4.15% PLAZO 1D", haber=315000),
            mov("BCP S", 3, 3, "OVERNIGHT DEL 1 AL 3 TASA 4.12% PLAZO 2D", debe=450100.95),
            mov("BCP S", 4, 3, "OVERNIGHT DEL 1 AL 3 TASA 4.12% PLAZO 2D", debe=315035.58),
        ])
        abonos = [a for a in r["asientos"] if a["tipo"] == "ABONO OVERNIGHT"]
        self.assertEqual([a["lineas"][0]["credito"] for a in abonos], [100.95, 35.58])
        self.assertEqual(abonos[1]["origen"][1]["fila"], 2)
        self.assertIn("glosa", abonos[1]["avisos"][0])

    def test_registro_overnight(self):
        r = correr([
            mov("BCP$", 1, 10, "OVERNIGHT DEL 10 AL 11 TASA 3.10% PLAZO 1D", haber=150000, azul=False, codigo="OSAC-1"),
            mov("BCP$", 2, 11, "OVERNIGHT DEL 10 AL 11 TASA 3.10% PLAZO 1D", debe=150012.72, azul=False, codigo="OSAC-2"),
            mov("BCP S", 3, 30, "OVERNIGHT DEL 30 AL 1 TASA 4.15% PLAZO 1D", haber=700000, mes=11),
            mov("BCP S", 4, 1, "OVERNIGHT DEL 30 AL 1 TASA 4.15% PLAZO 1D", debe=700080.69),
            mov("BCP S", 5, 31, "OVERNIGHT DEL 31 AL 2 TASA 4.10% PLAZO 2D", haber=500000),  # abono en enero
            mov("BCP S", 6, 3, "OVERNIGHT DEL 3 AL 4", haber=900000, azul=False),  # sin intereses
            mov("BCP S", 7, 3, "OVERNIGHT DEL 3 AL 4", debe=900000, azul=False),
        ])
        filas = [(f["desde"], f["hasta"], f["mes"], f["empresa"], f["banco"], f["moneda"],
                  f["capital"], f["tasa"], f["dias"], f["interes"], f["total_usd"])
                 for f in r["registro_overnight"]]
        self.assertEqual(filas, [
            ("10/12/2026", "11/12/2026", "DICIEMBRE", "ONE SAC", "BCP", "USD",
             150000, "3.10%", 1, 12.72, 12.72),
            ("30/11/2026", "01/12/2026", "DICIEMBRE", "ONE SAC", "BCP", "PEN",
             700000, "4.15%", 1, 80.69, None),
        ])

    def test_orden_por_hoja_y_fila(self):
        # El orden de las hojas es el del Excel (orden de inserción), no la fecha.
        r = correr([
            mov("BCP$", 10, 3, "OVERNIGHT DEL 3 AL 4 TASA 3% PLAZO 1D", haber=1000),
            mov("BCP$", 11, 5, "BCR DEL BBVA", debe=2000),
            mov("BCP S", 5, 1, "OVERNIGHT DEL 1 AL 2 TASA 4% PLAZO 1D", haber=3000),
            mov("BBVA$", 1, 5, "BCR AL BCP", haber=2000),
        ])
        self.assertEqual([a["descripcion"][:6] + a["tipo"] for a in r["asientos"]],
                         ["031226CARGO OVERNIGHT", "051226BCR", "011226CARGO OVERNIGHT"])

    def test_filtros(self):
        r = correr([
            mov("BCP$", 1, 2, "BCR DEL BBVA", debe=5000, codigo="OSAC-9"),  # ya aplicada
            mov("BCP$", 2, 2, "BCR DEL BBVA", debe=6000, azul=False),  # no es mía
            mov("BCP$", 3, 28, "BCR DEL BBVA", debe=7000, mes=11),  # mes anterior
            mov("BCP$", 4, 3, "PAGO PROVEEDOR", haber=100),  # no reconocida
        ])
        self.assertEqual(r["asientos"], [])
        self.assertEqual([o["fila"] for o in r["no_reconocidas"]], [4])
        self.assertEqual(r["aplicadas"], 1)


class BcrCruzado(unittest.TestCase):
    """ICP y ECSA se transfieren lo mismo en dos bancos distintos."""

    CFG = {**CFG, "empresas": {
        "ICP": {"codigo_ax": "ipsa", "nombre_registro": "INTERNATIONAL",
                "hojas": CFG["empresas"]["ONE"]["hojas"]},
        "ECSA": {"codigo_ax": "ecsa", "nombre_registro": "EURO CAMIONES",
                 "hojas": CFG["empresas"]["ONE"]["hojas"]},
        "T1": {"codigo_ax": "t1sa", "hojas": {}},
    }}

    def correr(self, *movs, empresa="ICP"):
        por_hoja = {}
        for m in movs:
            por_hoja.setdefault(m.hoja, []).append(m)
        return procesar(por_hoja, self.CFG, empresa, 2026, 12)

    def test_las_dos_empresas(self):
        for empresa, otra in (("ICP", "ECSA"), ("ECSA", "INTERNATIONAL")):
            r = self.correr(
                mov("BCP S", 1, 3, f"TRANSF. A {otra} BCP", haber=45000),
                mov("BBVA S", 2, 3, f"TRANSF. DE {otra} BBVA", debe=45000), empresa=empresa)
            a, = r["asientos"]
            self.assertEqual((a["descripcion"], a["avisos"]),
                             ("031226 LA BCR DEL BCP AL BBVA S/45K", []))
            self.assertEqual([(l["cuenta"], l["debito"], l["credito"]) for l in a["lineas"]],
                             [("BCPSOLONE", None, 45000), ("BBVASOLONE", 45000, None)])

    def test_no_se_confunde_con_un_bcr_normal_del_mismo_monto(self):
        r = self.correr(
            mov("BCP S", 1, 3, "BCR AL BBVA", haber=45000),
            mov("BCP S", 2, 3, "TRANSF. A ECSA BCP", haber=45000),
            mov("BBVA S", 1, 3, "TRANSF. DE ECSA BBVA", debe=45000),
            mov("BBVA S", 2, 3, "BCR DEL BCP", debe=45000))
        self.assertEqual([[o["fila"] for o in a["origen"]] for a in r["asientos"]],
                         [[1, 2], [2, 1]])

    def test_suelta_no_es_bcr_salvo_que_lo_diga(self):
        entra = mov("BBVA S", 2, 3, "TRANSF. DE ECSA BBVA", debe=45000)
        for otra in ([], [mov("BCP S", 1, 3, "TRANSF. A T1 BCP", haber=45000)],
                     [mov("BCP S", 1, 4, "TRANSF. A ECSA BCP", haber=45000)]):
            self.assertEqual(self.correr(entra, *otra)["asientos"], [])
        dice = mov("BBVA S", 2, 3, "TRANSF. DE ECSA BBVA (COMO BCR)", debe=45000)
        a, = self.correr(dice)["asientos"]
        self.assertEqual(a["descripcion"], "031226 LA BCR DEL ? AL BBVA S/45K")
        self.assertTrue(a["avisos"])


class ClasificacionManual(unittest.TestCase):
    def test_bcr_con_glosas_ilegibles(self):
        a = mov("BCP$", 1, 3, "XX 991", debe=5000)
        b = mov("BBVA$", 2, 3, "ABONO VARIOS", haber=5007.5, azul=False)
        self.assertEqual(len(correr([a, b])["no_reconocidas"]), 1)
        r = correr([a, b], [manual("BCR", a, b)])
        x, = r["asientos"]
        self.assertEqual(r["no_reconocidas"], [])
        self.assertEqual((x["descripcion"], x["manual"], x["avisos"]),
                         ("031226 LA BCR DEL BBVA AL BCP $5K", "x1", []))
        self.assertEqual([(l["debito"], l["credito"]) for l in x["lineas"]],
                         [(7.5, None), (None, 5007.5), (5000, None)])

    def test_bcr_que_entra_otro_dia_usa_la_cuenta_puente(self):
        # Misma cuenta: sale el 23 como mutuo y vuelve el 24.
        s = mov("BCP$", 1, 23, "MUTUO A SBSA/BCR", haber=1_000_000)
        e = mov("BCP$", 2, 24, "CANCELACION MUTUO SBSA (BCR DESDE BBVA)", debe=1_000_000)
        r = correr([s, e], [manual("BCR", e, s)])
        a, = r["asientos"]
        self.assertEqual((a["descripcion"], a["avisos"]), ("231226 LA BCR DEL BCP AL BCP $1M", []))
        self.assertEqual([(l["fecha"], l["cuenta"], l["debito"], l["credito"], l["tipo_tr"]) for l in a["lineas"]], [
            ("24/12/2026", "BCPUSDONE", 1_000_000, None, "001"),
            ("24/12/2026", "42120009", None, 1_000_000, ""),
            ("23/12/2026", "42120009", 1_000_000, None, ""),
            ("23/12/2026", "BCPUSDONE", None, 1_000_000, "003")])
        # El mismo día en la misma cuenta no es un BCR.
        e.fecha = s.fecha
        self.assertEqual(len(correr([s, e], [manual("BCR", e, s)])["manuales_invalidos"]), 1)

    def test_bcr_otro_dia_entre_bancos_cuadra_por_fecha_y_se_sugiere(self):
        s = mov("BBVA$", 1, 23, "BCR AL BCP", haber=5007.5)
        e = mov("BCP$", 2, 26, "BCR DEL BBVA", debe=5000)
        sin_unir = correr([s, e])["asientos"]
        self.assertEqual(len(sin_unir), 2)
        self.assertIn("BCP$ fila 2, del 26/12/2026", sin_unir[0]["avisos"][0])
        a, = correr([s, e], [manual("BCR", s, e)])["asientos"]
        por_fecha = {}
        for l in a["lineas"]:
            por_fecha[l["fecha"]] = round(por_fecha.get(l["fecha"], 0) + (l["debito"] or 0) - (l["credito"] or 0), 2)
        self.assertEqual(por_fecha, {"26/12/2026": 0, "23/12/2026": 0})
        self.assertEqual(len(a["lineas"]), 5)

    def test_la_fila_unida_a_mano_no_la_toma_otro_asiento(self):
        raro = mov("BCP$", 9, 3, "???", debe=5000)
        s1 = mov("BBVA$", 2, 3, "BCR AL BCP", haber=5000)
        auto = mov("BCP$", 1, 3, "BCR DEL BBVA", debe=5000)
        r = correr([auto, raro, s1], [manual("BCR", raro, s1)])
        filas = [[(o["hoja"], o["fila"]) for o in a["origen"]] for a in r["asientos"]]
        self.assertEqual(filas, [[("BCP$", 1)], [("BBVA$", 2), ("BCP$", 9)]])
        self.assertTrue(r["asientos"][0]["avisos"])

    def test_cambio_y_tc_escrito(self):
        u = mov("BCP$", 1, 3, "??", haber=1000)
        s = mov("BCP S", 2, 3, "??", debe=3400)
        a, = correr([u, s], [manual("CAMBIO", u, s)])["asientos"]
        self.assertEqual(a["descripcion"], "031226 LA CAMBIO MONEDA TC 3.4000 $1K")
        a, = correr([u, s], [manual("CAMBIO", u, s, tc="3.9")])["asientos"]
        self.assertIn("3.4000", a["avisos"][0])

    def test_overnight_abono_con_su_cargo(self):
        c = mov("BCP S", 1, 1, "??", haber=350000)
        o = mov("BCP S", 2, 2, "!!", debe=350039.07)
        r = correr([c, o], [manual("OVERNIGHT", o, c, tasa="4.10")])
        cargo, abono = r["asientos"]
        self.assertEqual(cargo["descripcion"], "011226 LA CARGO OVERNIGHT 4.1% S/350K")
        self.assertEqual(abono["descripcion"], "021226 LA ABONO OVERNIGHT 4.1% S/350K")
        self.assertEqual(abono["lineas"][0]["credito"], 39.07)
        self.assertEqual(cargo["manual"], abono["manual"])
        reg, = r["registro_overnight"]
        self.assertEqual((reg["capital"], reg["tasa"], reg["avisos"]), (350000, "4.10%", []))

    def test_solo_el_tipo_busca_la_pareja(self):
        a = mov("BCP$", 1, 3, "??", debe=5000)
        b = mov("BBVA$", 2, 3, "BCR AL BCP", haber=5000)
        x, = correr([a, b], [manual("BCR", a)])["asientos"]
        self.assertEqual(len(x["origen"]), 2)

    def test_sigue_valiendo_si_la_fila_se_mueve_o_corrigen_la_glosa(self):
        a = mov("BCP$", 1, 3, "??", debe=5000)
        b = mov("BBVA$", 2, 3, "??", haber=5000)
        m = manual("BCR", a, b)
        a.fila, b.fila, b.concepto = 11, 12, "OTRA GLOSA"
        self.assertEqual(len(correr([a, b], [m])["asientos"]), 1)

    def test_invalidas_se_informan_y_no_se_aplican(self):
        a = mov("BCP$", 1, 3, "??", debe=5000)
        b = mov("BBVA S", 2, 3, "??", haber=5000)
        c = mov("BBVA$", 3, 3, "??", debe=5000)
        for m in (manual("BCR", a, b), manual("BCR", a, c), manual("CAMBIO", a, c),
                  manual("BCR", mov("BCP$", 8, 9, "NO ESTA", debe=1))):
            r = correr([a, b, c], [m])
            self.assertEqual(len(r["manuales_invalidos"]), 1)
            self.assertEqual((r["asientos"], len(r["no_reconocidas"])), ([], 3))

    def test_montos_que_no_cuadran_avisan(self):
        a = mov("BCP$", 1, 3, "??", debe=5000)
        b = mov("BBVA$", 2, 4, "??", haber=4000, codigo="OSAC-5")
        x, = correr([a, b], [manual("BCR", a, b)])["asientos"]
        self.assertEqual(len(x["avisos"]), 2)  # la fecha distinta ya no: lleva cuenta puente


class ExcelRegistro(unittest.TestCase):
    def test_registro_xlsx_se_lee_de_vuelta(self):
        import io
        from aplicador.xlsx import Libro
        from aplicador.xlsx_escritor import registro_xlsx
        fila = {"desde": "30/11/2026", "hasta": "01/12/2026", "mes": "DICIEMBRE",
                "empresa": "ONE", "banco": "BCP", "moneda": "PEN", "capital": 700000.0,
                "tasa": "4.15%", "dias": 1, "interes": 80.69}
        libro = Libro(io.BytesIO(registro_xlsx([fila])))
        filas = dict(libro.filas(libro.hojas[0]))
        valores = {c: v for c, (v, _) in filas[2].items()}
        self.assertEqual(filas[1][1][0], "DESDE")  # empieza en la columna B
        self.assertEqual(valores[1], 46356.0)  # 30/11/2026 como fecha de Excel
        self.assertEqual((valores[3], valores[6], valores[8], valores[10]),
                         ("DICIEMBRE", 700000.0, 0.0415, 80.69))
        self.assertNotIn(7, valores)  # DÓLARES vacío en un overnight en soles


if __name__ == "__main__":
    unittest.main()
