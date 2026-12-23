"""Lector mínimo y rápido de .xlsx (valores + color de relleno).

Un .xlsx es un zip con XML. Leemos solo las hojas pedidas, sus valores y el
índice de estilo de cada celda, y traducimos ese estilo al color de relleno.
Evita openpyxl, que es lento con libros grandes y pesado de cargar en el
navegador.
"""

import re
import zipfile
from datetime import datetime, timedelta
from xml.etree.ElementTree import iterparse

NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
NS_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
NS_PKG = "{http://schemas.openxmlformats.org/package/2006/relationships}"
EPOCA = datetime(1899, 12, 30)

RE_CELDA = re.compile(r"([A-Z]+)(\d+)")


def indice_columna(letras: str) -> int:
    """'A' -> 0, 'H' -> 7, 'AA' -> 26."""
    n = 0
    for ch in letras:
        n = n * 26 + ord(ch) - 64
    return n - 1


def serial_a_fecha(valor: float) -> datetime:
    return EPOCA + timedelta(days=float(valor))


class Libro:
    def __init__(self, fuente):
        self.zip = zipfile.ZipFile(fuente)
        self.rutas = self._rutas_hojas()
        self.colores = self._colores_por_estilo()
        self._textos = None

    @property
    def hojas(self) -> list[str]:
        return list(self.rutas)

    def close(self):
        self.zip.close()

    # -- estructura ---------------------------------------------------------
    def _rutas_hojas(self) -> dict[str, str]:
        rels = {}
        with self.zip.open("xl/_rels/workbook.xml.rels") as f:
            for _, el in iterparse(f):
                if el.tag == NS_PKG + "Relationship":
                    destino = el.get("Target").lstrip("/")
                    if not destino.startswith("xl/"):
                        destino = "xl/" + destino
                    rels[el.get("Id")] = destino
        rutas = {}
        with self.zip.open("xl/workbook.xml") as f:
            for _, el in iterparse(f):
                if el.tag == NS_MAIN + "sheet":
                    rutas[el.get("name")] = rels[el.get(NS_REL + "id")]
        return rutas

    def _colores_por_estilo(self) -> list[str | None]:
        """Para cada índice de estilo (atributo s), el color ARGB del relleno."""
        rellenos, estilos = [], []
        with self.zip.open("xl/styles.xml") as f:
            dentro = None
            for evento, el in iterparse(f, events=("start", "end")):
                tag = el.tag[len(NS_MAIN):]
                if evento == "start":
                    if tag in ("fills", "cellXfs"):
                        dentro = tag
                    continue
                if tag in ("fills", "cellXfs"):
                    dentro = None
                elif tag == "fill" and dentro == "fills":
                    patron = el.find(NS_MAIN + "patternFill")
                    color = None
                    if patron is not None and patron.get("patternType") == "solid":
                        fg = patron.find(NS_MAIN + "fgColor")
                        if fg is not None:
                            color = fg.get("rgb")
                    rellenos.append(color)
                    el.clear()
                elif tag == "xf" and dentro == "cellXfs":
                    estilos.append(int(el.get("fillId", 0)))
        return [rellenos[i] if i < len(rellenos) else None for i in estilos]

    def _estilos_con_linea_roja(self) -> tuple[set[str], set[str]]:
        """Estilos (atributo s) con borde rojo abajo y con borde rojo arriba."""
        bordes, xfs, dentro = [], [], None
        with self.zip.open("xl/styles.xml") as f:
            for evento, el in iterparse(f, events=("start", "end")):
                tag = el.tag[len(NS_MAIN):]
                if evento == "start":
                    if tag in ("borders", "cellXfs"):
                        dentro = tag
                    continue
                if tag in ("borders", "cellXfs"):
                    dentro = None
                elif tag == "border" and dentro == "borders":
                    lados = []
                    for lado in ("bottom", "top"):
                        b = el.find(NS_MAIN + lado)
                        color = b.find(NS_MAIN + "color") if b is not None and b.get("style") else None
                        rgb = (color.get("rgb") or "") if color is not None else ""
                        lados.append(rgb.upper().endswith("FF0000"))
                    bordes.append(lados)
                elif tag == "xf" and dentro == "cellXfs":
                    xfs.append(int(el.get("borderId", 0)))
        def con(lado):
            return {str(i) for i, b in enumerate(xfs) if b < len(bordes) and bordes[b][lado]}
        return con(0), con(1)

    def lineas_rojas(self, hoja: str, minimo: int = 3) -> list[int]:
        """Filas que tienen debajo una línea roja (en al menos `minimo` celdas)."""
        abajo, arriba = self._estilos_con_linea_roja()
        if not abajo and not arriba:
            return []
        filas = set()
        with self.zip.open(self.rutas[hoja]) as f:
            for _, el in iterparse(f):
                if el.tag != NS_MAIN + "row":
                    continue
                n = int(el.get("r"))
                estilos = [c.get("s") for c in el]
                if sum(s in abajo for s in estilos) >= minimo:
                    filas.add(n)
                if sum(s in arriba for s in estilos) >= minimo:
                    filas.add(n - 1)
                el.clear()
        return sorted(filas)

    def _textos_compartidos(self) -> list[str]:
        if self._textos is None:
            textos = []
            if "xl/sharedStrings.xml" in self.zip.namelist():
                with self.zip.open("xl/sharedStrings.xml") as f:
                    for _, el in iterparse(f):
                        if el.tag == NS_MAIN + "si":
                            textos.append("".join(
                                t.text or "" for t in el.iter(NS_MAIN + "t")))
                            el.clear()
            self._textos = textos
        return self._textos

    # -- filas --------------------------------------------------------------
    def filas(self, hoja: str, max_col: int | None = None):
        """Itera (n_fila, {col: (valor, color)}) de la hoja.

        Los textos compartidos se resuelven a str; los números quedan float.
        """
        textos = self._textos_compartidos()
        colores = self.colores
        with self.zip.open(self.rutas[hoja]) as f:
            for _, el in iterparse(f):
                if el.tag != NS_MAIN + "row":
                    continue
                celdas = {}
                for c in el:
                    ref = c.get("r")
                    col = indice_columna(RE_CELDA.match(ref).group(1))
                    if max_col is not None and col > max_col:
                        continue
                    s = c.get("s")
                    color = colores[int(s)] if s is not None and int(s) < len(colores) else None
                    tipo = c.get("t")
                    v = c.find(NS_MAIN + "v")
                    valor = None
                    if tipo == "inlineStr":
                        valor = "".join(t.text or "" for t in c.iter(NS_MAIN + "t"))
                    elif v is not None and v.text is not None:
                        if tipo == "s":
                            valor = textos[int(v.text)]
                        elif tipo in ("str", "e"):
                            valor = v.text
                        elif tipo == "b":
                            valor = v.text == "1"
                        else:
                            try:
                                valor = float(v.text)
                            except ValueError:
                                valor = v.text
                    if valor is not None or color is not None:
                        celdas[col] = (valor, color)
                yield int(el.get("r")), celdas
                el.clear()
