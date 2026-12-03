# Aplicaciones AX

Genera las líneas de asiento para Dynamics AX a partir de las operaciones
bancarias marcadas en azul en los Excel de saldos de cada empresa.

El Excel se procesa **en el navegador** con Python (Pyodide): el archivo no se
sube a ningún servidor.

## Cómo se usa

1. Abrir la página (GitHub Pages).
2. Elegir el Excel de la empresa. Si el nombre empieza con la empresa
   (`ONE SET 2026.xlsx`), se selecciona sola.
3. Elegir el mes y pulsar **Generar asientos**.
4. Por cada asiento: clic en la descripción para copiarla al lote, y clic en
   cada celda de las líneas para copiarla y pegarla en AX. El botón **fila**
   copia la línea entera separada por tabulaciones.
5. Marcar **Aplicado** para llevar el control (se guarda en el navegador).

## Qué filas toma

- Filas con el color azul `A4C2F4` dentro del mes elegido.
- Que **no** tengan todavía el número de lote AX (columna después de SALDO).
- Los meses anteriores se consideran cerrados.

## Tipos de operación

| Tipo | Descripción | Líneas |
|---|---|---|
| BCR | `011226 LA BCR DEL BBVA AL BCP $80K` | [comisión 95391007 débito] · banco origen crédito 003 · banco destino débito 001 |
| Cargo overnight | `011226 LA CARGO OVERNIGHT 4.1% S/350K` | 10510003 débito · banco crédito 003 |
| Abono overnight | `021226 LA ABONO OVERNIGHT 4.1% S/350K` | 77210001 crédito (interés) · 10510003 crédito (capital) · banco débito 001 |
| Cambio de moneda | `121226 LA CAMBIO MONEDA TC 3.40 $35K` | dif. de cambio (monto según AX) · banco soles · banco dólares |

Las filas azules que no calzan con ningún tipo se listan aparte como
"no reconocidas".

## Configuración

Todo lo que cambia por empresa está en [`config/empresas.json`](config/empresas.json):
código AX de la empresa, hojas del Excel con su banco, moneda y cuenta AX,
y las cuentas contables (se pueden sobrescribir por empresa en
`cuentas_contables`). Una cuenta en `null` aparece en rojo en la página.

## Desarrollo local

```powershell
python -m unittest discover tests
python -m aplicador.cli "ONE SET 2026.xlsx" --empresa ONE --mes 2026-12
python -m http.server 8000   # y abrir http://localhost:8000
```

No subir Excel reales al repositorio (`.gitignore` los excluye).
