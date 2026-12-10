"""Escribe el registro de overnights como .xlsx (sin librerías externas).

Las columnas empiezan en B, igual que la hoja OVERNIGHT, para poder copiar
filas enteras. TOTAL INT. EN USD no va: en la hoja es una fórmula.
"""

import io
import zipfile
from datetime import date
from xml.sax.saxutils import escape

ENCABEZADOS = ["DESDE", "HASTA", "MES", "Empresa", "BANCO", "SOLES", "DOLARES",
               "TASA", "DIAS", "I. SOLES", "I. DOLARES"]
ANCHOS = [3, 11, 11, 12, 16, 11, 13, 13, 8, 6, 11, 11]  # A..L

# Estilos (índices de cellXfs): 0 normal, 1 fecha, 2 entero, 3 dos decimales,
# 4 porcentaje, 5 encabezado en negrita.
FECHA, ENTERO, DECIMAL, PORCENTAJE, ENCABEZADO = 1, 2, 3, 4, 5

ESTILOS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<numFmts count="1"><numFmt numFmtId="164" formatCode="d/mm/yyyy"/></numFmts>
<fonts count="2"><font><sz val="10"/><name val="Calibri"/></font>
<font><b/><sz val="10"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFD9D9D9"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="6">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="3" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="4" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="10" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>
</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""

TIPOS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
</Types>"""

RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""

LIBRO = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets><sheet name="{hoja}" sheetId="1" r:id="rId1"/></sheets>
</workbook>"""

LIBRO_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""


def _letra(i: int) -> str:
    return chr(65 + i)  # basta hasta la L


def _serial(texto: str) -> int | None:
    """'dd/mm/aaaa' -> número de serie de Excel."""
    try:
        d, m, a = (int(x) for x in texto.split("/"))
        return (date(a, m, d) - date(1899, 12, 30)).days
    except (ValueError, AttributeError):
        return None


def _celda(ref: str, valor, estilo: int = 0) -> str:
    if valor is None or valor == "":
        return ""
    s = f' s="{estilo}"' if estilo else ""
    if isinstance(valor, (int, float)):
        return f'<c r="{ref}"{s}><v>{valor}</v></c>'
    return f'<c r="{ref}"{s} t="inlineStr"><is><t>{escape(str(valor))}</t></is></c>'


def _valores(f: dict) -> list:
    soles = f["moneda"] == "PEN"
    tasa = f.get("tasa") or ""
    try:
        tasa = round(float(tasa.rstrip("%")) / 100, 6) if tasa else None
    except ValueError:
        tasa = None
    capital, interes = f.get("capital"), f.get("interes")
    return [
        (_serial(f.get("desde")), FECHA), (_serial(f["hasta"]), FECHA),
        (f["mes"], 0), (f["empresa"], 0), (f["banco"], 0),
        (capital if soles else None, ENTERO), (None if soles else capital, ENTERO),
        (tasa, PORCENTAJE), (f.get("dias"), 0),
        (interes if soles else None, DECIMAL), (None if soles else interes, DECIMAL),
    ]


def registro_xlsx(filas: list[dict], hoja: str = "OVERNIGHT") -> bytes:
    xml = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
           '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
           'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>']
    for i, ancho in enumerate(ANCHOS, start=1):
        xml.append(f'<col min="{i}" max="{i}" width="{ancho}" customWidth="1"/>')
    xml.append("</cols><sheetData>")
    xml.append('<row r="1">' + "".join(
        _celda(f"{_letra(i + 1)}1", t, ENCABEZADO) for i, t in enumerate(ENCABEZADOS)) + "</row>")
    for n, f in enumerate(filas, start=2):
        celdas = "".join(_celda(f"{_letra(i + 1)}{n}", v, e)
                         for i, (v, e) in enumerate(_valores(f)))
        xml.append(f'<row r="{n}">{celdas}</row>')
    xml.append("</sheetData></worksheet>")

    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", TIPOS)
        z.writestr("_rels/.rels", RELS)
        z.writestr("xl/workbook.xml", LIBRO.format(hoja=escape(hoja[:31])))
        z.writestr("xl/_rels/workbook.xml.rels", LIBRO_RELS)
        z.writestr("xl/styles.xml", ESTILOS)
        z.writestr("xl/worksheets/sheet1.xml", "".join(xml))
    return salida.getvalue()
