"""Actualizar bancos, con archivos y cuentas inventados."""

import io
import os
import tempfile
import unittest
import zipfile
from datetime import date
from xml.sax.saxutils import escape

from aplicador import bancos as b
from aplicador.xlsx import Libro

CFG = {"empresas": {"ONE": {"hojas": {
    "BCP$": {"banco": "BCP", "moneda": "USD"},
    "BBVA$": {"banco": "BBVA", "moneda": "USD"}}}}}
CTA_BCP, CTA_BBVA = "19300000001111", "001101110000002222"


def libro(hojas: dict) -> io.BytesIO:
    """Un .xlsx mínimo. {hoja: (filas, fila con la línea roja debajo)}"""
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="{rel}"><sheets>' + "".join(
            f'<sheet name="{h}" sheetId="{i}" r:id="r{i}"/>' for i, h in enumerate(hojas)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(
                       f'<Relationship Id="r{i}" Target="worksheets/s{i}.xml"/>' for i in range(len(hojas))) + "</Relationships>")
        z.writestr("xl/styles.xml", f'<styleSheet {ns}><fills><fill/></fills><borders><border/><border>'
                   '<bottom style="thick"><color rgb="FFFF0000"/></bottom></border></borders>'
                   '<cellXfs><xf fillId="0" borderId="0"/><xf fillId="0" borderId="1"/></cellXfs></styleSheet>')
        for i, (filas, linea) in enumerate(hojas.values()):
            xml = []
            for n, fila in enumerate(filas, 1):
                celdas = ""
                for c, v in enumerate(fila or [None] * 6):
                    ref, s = f"{chr(65 + c)}{n}", int(n == linea)
                    if isinstance(v, date):
                        v = float((v - date(1899, 12, 30)).days)
                    if isinstance(v, (int, float)):
                        celdas += f'<c r="{ref}" s="{s}"><v>{v}</v></c>'
                    elif v or s:
                        celdas += f'<c r="{ref}" s="{s}" t="inlineStr"><is><t>{escape(v or "")}</t></is></c>'
                xml.append(f'<row r="{n}">{celdas}</row>')
            z.writestr(f"xl/worksheets/s{i}.xml", f"<worksheet {ns}><sheetData>{''.join(xml)}</sheetData></worksheet>")
    salida.seek(0)
    return salida


CAB = ["CH/Nº", "FECHA", "CONCEPTO", "DEBE", "HABER", "SALDO"]


def dia(d, mes=12):
    return date(2026, mes, d)


def hoja_bcp(reales, pendientes=(), saldo=1000.0, blancos=3):
    """Encabezado en la fila 3, movimientos desde la 4 y luego la línea roja."""
    filas = [["CUENTA 193-0000000-1-111"], [], CAB]
    for f, c, debe, haber in reales:
        saldo = round(saldo + debe - haber, 2)
        filas.append(["", f, c, debe or None, haber or None, saldo])
    filas += [["", None, None, None, None, saldo]] * blancos
    linea = len(filas)
    for f, c, debe, haber in pendientes:
        filas.append(["", f, c, debe or None, haber or None, 0.0])
    return filas, linea


def cuenta(movs, saldo, numero="1930000000" + "1111", banco="BCP"):
    return b.Cuenta(banco, numero, "ONE SAC", "USD", saldo, [b.MovBanco(*m) for m in movs], ["x"])


def actualizar(cuentas, hojas, asignadas=None):
    return b.actualizar(cuentas, {"ONE": Libro(libro(hojas))}, CFG, asignadas or {})["cuentas"]


class Lectura(unittest.TestCase):
    def leer(self, datos: bytes):
        ruta = tempfile.mktemp()
        with open(ruta, "wb") as f:
            f.write(datos)
        try:
            return b.leer_banco(ruta)
        finally:
            os.unlink(ruta)

    def test_bcp_ultimos_e_historico(self):
        ultimos = [["Cuenta", "193-0000000-1-11 - ONE SAC"], ["Moneda", "Dólares"], ["Tipo", "Corriente"], [],
                   ["Moneda", "Saldo líquido (A)", "B", "Saldo contable (A+B)"], ["Dólares", 1.0, 0.0, 950.5], [],
                   ["Fecha", "Fecha valuta", "Descripción operación", "Monto", "Sucursal", "Nº operación", "Usuario"],
                   ["02/12/2026", "", "SALE", -50.0, "", "0012"], ["02/12/2026", "", "ENTRA", 20.0, "", "0013"],
                   ["01/12/2026", "", "ANTES", 5.0, "", "0011"]]
        c = self.leer(libro({"AccountDetail": (ultimos, 0)}).getvalue())
        self.assertEqual((c.numero, c.empresa, c.moneda, c.saldo), ("1930000000111", "ONE SAC", "USD", 950.5))
        self.assertEqual([(m.glosa, m.debe, m.haber, m.operacion) for m in c.movs],
                         [("ANTES", 5.0, 0.0, "0011"), ("ENTRA", 20.0, 0.0, "0013"), ("SALE", 0.0, 50.0, "0012")])
        historico = ultimos[:3] + [[], ["Fecha", "Fecha valuta", "Descripción operación", "Monto", "Saldo",
                                        "Sucursal - agencia", "Operación - Número"],
                                   ["02/12/2026", "", "SALE", -50.0, 950.5, "", "00000012"]]
        c = self.leer(libro({"Movimientos Históricos": (historico, 0)}).getvalue())
        self.assertEqual((c.saldo, c.movs[0].operacion), (950.5, "00000012"))

    def test_bbva_con_itf(self):
        def fila(*c):
            return "<tr>" + "".join(f"<td>{x}</td>" for x in c) + "</tr>"
        html = ("<h2>Cuentas Jurídicas</h2><h2>ONE SAC</h2><table>"
                + fila("Nº de la Cuenta:&nbsp;0011-0111-0000002222&nbsp;-&nbsp;CUENTA CORRIENTE")
                + fila("Saldo Contable", "Saldo Disponible", "Moneda") + fila("1,234.50", "0.00", "DOLARES")
                + fila("F.Operac.", "F.Valor", "Referencia", "Importe", "ITF", "Num.Mvto")
                + fila("02/12/2026", "", " PAGO ", "-2,000.00", "-0.10", "000008")
                + fila("03/12/2026", "", "DEVUELTO", "-500.00", "0.05", "000009")
                + fila("01/12/2026", "", "ABONO", "3,000.00", "-0.15", "000007") + "</table>")
        c = self.leer(html.encode("latin-1"))
        self.assertEqual((c.numero, c.empresa, c.moneda, c.saldo), (CTA_BBVA, "ONE SAC", "USD", 1234.5))
        self.assertEqual([(m.glosa, m.debe, m.haber) for m in c.movs],
                         [("ABONO", 3000.0, 0.15), ("PAGO", 0.0, 2000.0), ("ITF", 0.0, 0.1),
                          ("DEVUELTO", 0.0, 500.0), ("ITF", 0.05, 0.0)])

    def test_otros_archivos_no_son_del_banco(self):
        self.assertIsNone(self.leer(b"hola"))
        self.assertIsNone(self.leer(libro({"BCP$": hoja_bcp([])}).getvalue()))


class Comparacion(unittest.TestCase):
    REALES = [(dia(1), "A", 100.0, 0.0), (dia(2), "BCR DEL BBVA", 50.0, 0.0)]

    def uno(self, movs, saldo, **kw):
        r, = actualizar([cuenta(movs, saldo)], {"BCP$": hoja_bcp(self.REALES, **kw)})
        return r

    def test_separa_lo_nuevo_aunque_la_glosa_haya_cambiado(self):
        r = self.uno([(dia(2), "TRANSF 1", 50.0, 0.0), (dia(3), "NUEVO", 0.0, 30.0)], 1120.0)
        self.assertEqual([m["estado"] for m in r["movs"]], ["ya", "nuevo"])
        self.assertEqual((r["hoja"], r["diferencia"], r["linea"], r["ultima_fila"], r["libres"]),
                         ("BCP$", 0.0, 8, 5, 3))

    def test_dos_iguales_el_mismo_dia_uno_ya_estaba(self):
        r = self.uno([(dia(2), "X", 50.0, 0.0), (dia(2), "X", 50.0, 0.0)], 1200.0)
        self.assertEqual([m["estado"] for m in r["movs"]], ["ya", "nuevo"])

    def test_otra_fecha_lo_decide_el_saldo(self):
        movs = [(dia(3), "TRANSF", 50.0, 0.0)]
        self.assertEqual(self.uno(movs, 1150.0)["movs"][0]["estado"], "ya")
        nuevo = self.uno(movs, 1200.0)["movs"][0]
        self.assertEqual((nuevo["estado"], nuevo["dudoso"]), ("nuevo", False))
        r = self.uno(movs, 1180.0)  # no cuadra de ninguna forma: se avisa
        self.assertTrue(r["movs"][0]["dudoso"])
        self.assertNotEqual(r["diferencia"], 0)

    def test_movimiento_que_sobra_segun_el_saldo(self):
        r = self.uno([(dia(3), "PAGO", 0.0, 30.0), (dia(3), "ITF", 0.0, 0.5)], 1120.0)
        self.assertEqual([(m["estado"], m["dudoso"]) for m in r["movs"]], [("nuevo", False), ("ya", True)])
        self.assertEqual(r["diferencia"], 0.0)

    def test_una_fecha_mal_escrita_no_hace_antiguo_el_archivo(self):
        filas = hoja_bcp([(dia(31), "MAL", 1.0, 0.0), *self.REALES])
        r, = actualizar([cuenta([(dia(3), "N", 5.0, 0.0)], 1156.0)], {"BCP$": filas})
        self.assertEqual((r["posterior"], r["diferencia"]), (None, 0.0))

    def test_bcp_trae_el_dia_completo(self):
        reales = [*self.REALES, (dia(3), "OVERNIGHT", 70.0, 0.0), (dia(3), "LOTE", 0.0, 9.0)]
        filas, linea = hoja_bcp(reales)
        filas[5] += ["OSAC-1"]  # el lote del OVERNIGHT, después de SALDO
        r, = actualizar([cuenta([(dia(3), "N", 90.0, 0.0)], 1301.0)], {"BCP$": (filas, linea)})
        self.assertEqual(r["diferencia"], 0.0)
        self.assertEqual((r["bloque"]["inicio"], r["bloque"]["ultima"]), (6, 7))
        self.assertEqual([(f["fila"], f["glosa"], f["otras"]) for f in r["bloque"]["filas"]],
                         [(6, "OVERNIGHT", {6: "OSAC-1"}), (7, "LOTE", {})])
        # Una nota en medio del día se perdería al pegar encima: no hay bloque.
        filas, linea = hoja_bcp([*reales[:3], (None, "NOTA", 0.0, 0.0)])
        r, = actualizar([cuenta([(dia(3), "N", 90.0, 0.0)], 1310.0)], {"BCP$": (filas, linea)})
        self.assertIsNone(r["bloque"])

    def test_pendiente_bajo_la_linea(self):
        r = self.uno([(dia(3), "PROV TLC 1", 0.0, 30.0)], 1120.0,
                     pendientes=[(dia(3), "LOTE", 0.0, 30.0), (dia(14), "PLANILLA", 0.0, 99.0)])
        m, = r["movs"]
        self.assertEqual((m["estado"], m["pendiente"]["fila"], m["sugerida"]), ("nuevo", 9, "LOTE PROV TLC 1"))

    def test_glosa_de_lotes_y_haberes(self):
        casos = {("LOTE", "PROV TLC 6884"): "LOTE PROV TLC 6884",
                 ("LOTE DEVOLUCIONES", "PROV TLC 12"): "LOTE DEVOLUCIONES PROV TLC 12",
                 ("LOTE / PROV TLC 12", "PROV TLC 12"): "LOTE / PROV TLC 12",
                 ("COMPRA RMSA", "PROV TLC 12"): "COMPRA RMSA",
                 ("PLANILLA - QUINCENA", "HABER TLC 1234"): "PLANILLA - QUINCENA / HABER TLC 1234",
                 ("HABER TLC 1234 / PLANILLA", "HABER TLC 1234"): "HABER TLC 1234 / PLANILLA",
                 ("DEPOSITO NOVIEMBRE", "CTS TLC 55"): "DEPOSITO NOVIEMBRE / CTS TLC 55",
                 ("CTS", "CTS TLC 55"): "CTS TLC 55",
                 ("LOTE", "CASH BBVA.PAP"): "LOTE"}
        for (concepto, glosa), queda in casos.items():
            self.assertEqual(b._glosa_pendiente(concepto, glosa), queda)

    def test_archivo_mas_antiguo_que_la_hoja(self):
        r = self.uno([(dia(1), "A", 100.0, 0.0)], 1100.0)
        self.assertEqual((r["estado"], r["posterior"], r["diferencia"]), ("antiguo", "02/12/2026", None))

    def test_sin_linea_o_sin_hoja(self):
        filas, _ = hoja_bcp(self.REALES)
        r, = actualizar([cuenta([(dia(3), "N", 1.0, 0.0)], 1.0)], {"BCP$": (filas, 0)})
        self.assertEqual(r["estado"], "sin_linea")
        otra = cuenta([(dia(3), "N", 1.0, 0.0)], 1.0, numero="99999999999999")
        r, = actualizar([otra], {"BCP$": (filas, 0)})
        self.assertEqual(r["estado"], "sin_hoja")
        r, = actualizar([otra], {"BCP$": hoja_bcp(self.REALES)}, {r["clave"]: ["ONE", "BCP$"]})
        self.assertEqual(r["hoja"], "BCP$")

    def test_archivos_repetidos_no_duplican(self):
        movs = [(dia(3), "N", 5.0, 0.0), (dia(3), "N", 5.0, 0.0)]
        r, = actualizar([cuenta(movs, 1160.0), cuenta(movs + [(dia(4), "M", 1.0, 0.0)], 1161.0)],
                        {"BCP$": hoja_bcp(self.REALES)})
        self.assertEqual((len(r["movs"]), r["diferencia"]), (3, 0.0))

    def test_bcr_entre_dos_cuentas_y_su_comision(self):
        bbva = [["CTA 0011-0111-99-0000002222"], [], CAB, ["", dia(1), "Z", 1.0, None, 500.0],
                ["", None, None, None, None, 500.0]]
        r = actualizar([
            cuenta([(dia(3), "DE ONE SAC", 80.0, 0.0)], 1230.0),
            cuenta([(dia(3), "TRANSF.INTERBANCARIA.CCE 000123", 0.0, 80.0, "1"),
                    (dia(3), "COMIS.EMISION TRANSF.CCE 000123", 0.0, 2.0, "2")], 418.0, CTA_BBVA, "BBVA")],
            {"BCP$": hoja_bcp(self.REALES), "BBVA$": (bbva, 5)})
        self.assertEqual([[m.get("sugerida") for m in c["movs"]] for c in r],
                         [["BCR DEL BBVA"], ["BCR AL BCP", "COMISION BCR"]])
        self.assertEqual([c["diferencia"] for c in r], [0.0, 0.0])


class MismoNombre(unittest.TestCase):
    """Operaciones distintas con el mismo nombre, y una misma que cambia de día."""
    EF = "EFECTIVO RNAVARRO"

    def correr(self, reales, movs, saldo, **kw):
        r, = actualizar([cuenta(movs, saldo)], {"BCP$": hoja_bcp(reales, **kw)})
        return r

    def estados(self, r):
        return [m["estado"] for m in r["movs"]]

    def test_efectivo_igual_al_de_ayer_es_otro(self):
        ayer = [(dia(1), "A", 1.0, 0.0), (dia(2), self.EF, 500.0, 0.0), (dia(2), self.EF, 500.0, 0.0)]
        movs = [(dia(3), self.EF, 500.0, 0.0, "11"), (dia(3), self.EF, 500.0, 0.0, "12")]
        for saldo in (3001.0, None, 9999.0):  # aunque el saldo no ayude
            self.assertEqual(self.estados(self.correr(ayer, movs, saldo)), ["nuevo", "nuevo"], saldo)

    def test_efectivo_de_otra_persona_no_es_el_mismo(self):
        r = self.correr([(dia(1), "A", 1.0, 0.0), (dia(3), "EFECTIVO LSANCHEZ", 500.0, 0.0)],
                        [(dia(3), self.EF, 500.0, 0.0, "11")], 2001.0)
        self.assertEqual(self.estados(r), ["nuevo"])

    def test_transferencia_renombrada_si_es_la_misma(self):
        reales = [(dia(1), "A", 1.0, 0.0), (dia(3), self.EF, 500.0, 0.0),
                  (dia(3), "CAMBIO DOLARES CON ICP", 500.0, 0.0)]
        r = self.correr(reales, [(dia(3), "A 191 123 1", 500.0, 0.0, "1"), (dia(3), self.EF, 500.0, 0.0, "2"),
                                 (dia(3), self.EF, 500.0, 0.0, "3")], 2501.0)
        self.assertEqual(self.estados(r), ["ya", "ya", "nuevo"])
        self.assertEqual(r["movs"][0]["concepto_hoja"], "CAMBIO DOLARES CON ICP")

    def test_de_noche_el_banco_la_pasa_al_dia_siguiente(self):
        reales = [(dia(1), "A", 1.0, 0.0), (dia(2), "BCR DEL BBVA", 700.0, 0.0)]
        r = self.correr(reales, [(dia(3), "TRANSF.BCO.BBVA", 700.0, 0.0, "1"), (dia(3), "N", 5.0, 0.0, "2")], 1706.0)
        self.assertEqual(self.estados(r), ["ya", "nuevo"])
        self.assertEqual(r["movs"][0]["fecha_hoja"], "02/12/2026")

    def test_historico_y_ultimos_juntos(self):
        # La operación 77 salió ayer con fecha 3 y en el histórico quedó con fecha 2.
        ult = cuenta([(dia(3), self.EF, 500.0, 0.0, "0000078"), (dia(3), "DE X SAC", 9.0, 0.0, "0000077")], 1510.0)
        his = cuenta([(dia(2), "DE X SAC", 9.0, 0.0, "00000077"), (dia(2), self.EF, 500.0, 0.0, "00000076")], 1.0)
        his.historico = True
        c, = b.juntar([his, ult])
        self.assertEqual([(m.fecha.day, m.operacion) for m in c.movs],
                         [(2, "00000076"), (2, "0000077"), (3, "0000078")])
        self.assertEqual(c.saldo, 1510.0)

    def test_dia_completo_aunque_haya_algo_posterior_o_nada_nuevo(self):
        reales = [(dia(1), "A", 1.0, 0.0), (dia(2), "B", 5.0, 0.0), (dia(4), "OVERNIGHT", 0.0, 3.0)]
        r = self.correr(reales, [(dia(2), "B", 5.0, 0.0, "1"), (dia(2), "C", 7.0, 0.0, "2")], 1013.0)
        self.assertEqual(([f["glosa"] for f in r["bloque"]["filas"]], r["diferencia"]), (["B", "OVERNIGHT"], 0.0))
        r = self.correr(reales[:2], [(dia(2), "B", 5.0, 0.0, "1")], 1006.0)
        self.assertEqual(([f["glosa"] for f in r["bloque"]["filas"]], self.estados(r)), (["B"], ["ya"]))


class Observados(unittest.TestCase):
    """Pagos O/B: suman en el contable del BBVA, pero no están disponibles."""
    OB = "201TRANSPORTES SAC O/B"

    def correr(self, filas, movs, saldo, disponible, hoy=dia(26)):
        bbva, total = [["CTA 0011-0111-99-0000002222"], [], CAB], 100.0
        for f, c, debe, haber in filas:
            total = round(total + debe - haber, 2)
            bbva.append(["", f, c, debe or None, haber or None, total])
        bbva += [["", None, None, None, None, total]] * 2
        c = b.Cuenta("BBVA", CTA_BBVA, "ONE SAC", "USD", saldo,
                     [b.MovBanco(*m) for m in movs], ["x"], disponible, hoy)
        r, = actualizar([c], {"BBVA$": (bbva, len(bbva))})
        return r

    def test_dia_habil(self):
        self.assertEqual(b.siguiente_habil(dia(24)), dia(28))  # feriado y fin de semana

    def test_en_la_hoja_con_la_fecha_en_que_se_libera(self):
        # La fila del O/B (28/12) no es "posterior": está en el archivo.
        r = self.correr([(dia(23), "A", 10.0, 0.0), (dia(28), self.OB, 1923.47, 1923.47)],
                        [(dia(23), "A", 10.0, 0.0, "1"), (dia(24), self.OB, 1923.47, 0.05, "2"),
                         (dia(26), "N", 5.0, 0.0, "3")], 2038.42, 114.95)
        self.assertIsNone(r["posterior"])
        self.assertEqual([m["estado"] for m in r["movs"]], ["ya", "ya", "nuevo", "nuevo"])
        # El ITF va en la fila siguiente aunque el depósito siga observado.
        self.assertEqual((r["movs"][2]["glosa"], r["movs"][2]["haber"]), ("ITF", 0.05))
        ob = r["movs"][1]
        self.assertEqual((ob["observado"], ob["neutra"], ob["libre"]), (True, True, "28/12/2026"))
        self.assertEqual((r["diferencia"], r["ajuste"]), (0.0, 1923.47))

    def test_nuevo_y_liberado(self):
        movs = [(dia(23), "A", 10.0, 0.0, "1"), (dia(24), self.OB, 1000.0, 0.05, "2")]
        r = self.correr([(dia(23), "A", 10.0, 0.0)], movs, 1109.95, 110.0)
        self.assertEqual((r["movs"][1]["estado"], r["movs"][1]["observado"], r["diferencia"]), ("nuevo", True, 0.0))
        self.assertEqual((r["movs"][1]["haber"], r["movs"][2]["haber"]), (0.0, 0.05))
        # El banco ya no retiene nada: en la hoja hay que volver a sumarlo.
        r = self.correr([(dia(23), "A", 10.0, 0.0), (dia(24), self.OB, 1000.0, 1000.0)], movs,
                        1109.95, 1109.95, dia(28))
        self.assertEqual((r["movs"][1]["observado"], r["movs"][1]["neutra"], r["diferencia"]), (False, True, 0.0))

    def test_itf_ya_anotado_en_su_fila_o_en_la_del_deposito(self):
        movs = [(dia(24), self.OB, 1000.0, 0.05, "2")]
        for filas in ([(dia(24), self.OB, 1000.0, 1000.0), (dia(24), "ITF", 0.0, 0.05)],
                      [(dia(24), self.OB, 1000.0, 0.05)]):
            r = self.correr(filas, movs, 1099.95, 99.95)
            self.assertEqual(([m["estado"] for m in r["movs"]], r["diferencia"]), (["ya", "ya"], 0.0))

    def test_rechazado(self):
        vuelve = [(dia(28), "CARGO X", 0.0, 1000.0, "9"), (dia(28), "ITF", 0.05, 0.0, "9")]
        ob = (dia(24), self.OB, 1000.0, 0.05, "2")
        hoja = [(dia(24), self.OB, 1000.0, 1000.0), (dia(24), "ITF", 0.0, 0.05)]
        r = self.correr(hoja, [ob, *vuelve], 100.0, 100.0, dia(28))
        self.assertEqual((r["movs"][0]["rechazado"], r["movs"][0]["observado"], r["diferencia"]),
                         ("28/12/2026", False, 0.0))
        # Aunque el depósito ya no salga en el archivo.
        r = self.correr(hoja, vuelve, 100.0, 100.0, dia(28))
        self.assertEqual((r["observados_viejos"][0]["rechazado"], r["diferencia"]), (True, 0.0))
        # Un cargo igual sin otra señal puede ser un BCR: solo se avisa.
        r = self.correr(hoja, [ob, (dia(26), "TRANSF.INTERBANCARIA", 0.0, 1000.0, "9")],
                        99.95, -900.05)
        self.assertTrue(r["movs"][0]["observado"])
        self.assertIn("mismo monto", r["movs"][0]["nota"])

    def test_observado_que_ya_no_sale_en_el_archivo(self):
        r = self.correr([(dia(20), self.OB, 1000.0, 1000.0), (dia(23), "A", 10.0, 0.0)],
                        [(dia(23), "A", 10.0, 0.0, "1"), (dia(26), "N", 5.0, 0.0, "2")], 1115.0, 1115.0)
        self.assertEqual(([f["fila"] for f in r["observados_viejos"]], r["diferencia"]), ([4], 0.0))

    def test_lo_nuevo_antes_de_lo_ultimo_de_la_hoja(self):
        r = self.correr([(dia(23), "A", 10.0, 0.0), (dia(27), "MANUAL", 0.0, 3.0)],
                        [(dia(23), "A", 10.0, 0.0, "1"), (dia(26), "N", 5.0, 0.0, "2")], 115.0, 115.0)
        self.assertEqual((r["posterior"], r["fila_posterior"], r["diferencia"]), ("27/12/2026", 5, 0.0))


if __name__ == "__main__":
    unittest.main()
