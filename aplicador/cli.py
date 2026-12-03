"""Uso local:  python -m aplicador.cli "ONE SET 2026.xlsx" --empresa ONE --mes 2026-12"""

import argparse
import json
from pathlib import Path

from . import formato as fmt
from .lector import leer_libro
from .operaciones import desde_lectura, procesar

RAIZ = Path(__file__).resolve().parent.parent


def ejecutar(archivo, empresa: str, anio: int, mes: int, cfg: dict) -> dict:
    por_hoja, faltantes = leer_libro(
        archivo, cfg["empresas"][empresa], cfg["color_azul"],
        desde_lectura(anio, mes))
    resultado = procesar(por_hoja, cfg, empresa, anio, mes)
    resultado["hojas_faltantes"] = faltantes
    return resultado


def imprimir(res: dict) -> None:
    print(f"{res['empresa']} ({res['codigo_ax']}) {res['periodo']}: "
          f"{len(res['asientos'])} asientos, {res['pendientes']} filas pendientes, "
          f"{res['aplicadas']} ya aplicadas")
    for i, a in enumerate(res["asientos"], 1):
        print(f"\n[{i}] {a['descripcion']}")
        for ln in a["lineas"]:
            deb = "MANUAL" if ln["monto_manual"] else fmt.importe(ln["debito"])
            print(f"    {ln['fecha']}  {ln['tipo_cuenta']:<12} {ln['cuenta']:<12}"
                  f" D {deb:>12}  C {fmt.importe(ln['credito']):>12}  {ln['tipo_tr']}")
        for o in a["origen"]:
            print(f"    · {o['hoja']} fila {o['fila']}: {o['concepto']} ({o['monto']:,.2f})")
        for av in a["avisos"]:
            print(f"    ! {av}")
    if res["no_reconocidas"]:
        print("\nNo reconocidas:")
        for o in res["no_reconocidas"]:
            print(f"    {o['hoja']} fila {o['fila']} {o['fecha']}: {o['concepto']} "
                  f"({o['monto']:,.2f})")
    for h in res.get("hojas_faltantes", []):
        print(f"! Hoja configurada no encontrada en el Excel: {h}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archivo")
    p.add_argument("--empresa", required=True)
    p.add_argument("--mes", required=True, help="AAAA-MM")
    p.add_argument("--json", action="store_true")
    p.add_argument("--config", default=str(RAIZ / "config" / "empresas.json"))
    args = p.parse_args()
    anio, mes = map(int, args.mes.split("-"))
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    res = ejecutar(args.archivo, args.empresa, anio, mes, cfg)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        imprimir(res)


if __name__ == "__main__":
    main()
