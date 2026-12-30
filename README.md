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
| BCR que entra otro día | `231226 LA BCR DEL BCP AL BCP $1M` | por fecha: banco destino débito 001 y puente 42120009 crédito · puente débito, [comisión] y banco origen crédito 003 |
| Cargo overnight | `011226 LA CARGO OVERNIGHT 4.1% S/350K` | 10510003 débito · banco crédito 003 |
| Abono overnight | `021226 LA ABONO OVERNIGHT 4.1% S/350K` | 77210001 crédito (interés) · 10510003 crédito (capital) · banco débito 001 |
| Cambio de moneda | `121226 LA CAMBIO MONEDA TC 3.40 $35K` | dif. de cambio (monto según AX) · banco soles · banco dólares |

También cuenta como BCR una transferencia que nombra a la misma empresa y a uno
de sus bancos: `TRANSF. DE ECSA BBVA` en el Excel de ECSA.

Y el BCR hecho a través de otra empresa: ICP le transfiere a ECSA en el BCP y
ECSA le devuelve lo mismo a ICP en el BBVA. Se reconoce si están las dos filas
(mismo día, moneda, empresa y monto) o si la glosa dice `COMO BCR`. Una
transferencia suelta a otra empresa queda sin reconocer.

## Clasificar a mano

Las filas azules que no calzan con ningún tipo salen arriba, en **Filas sin
reconocer**. Se pueden arrastrar (o usar el botón **Clasificar**):

- hasta un tipo (BCR, cambio de dólares, overnight, reembolso de caja): la app
  propone con qué fila va y muestra el asiento antes de guardar;
- encima de otra fila, para unirlas;
- encima de un asiento al que le falta una cuenta.

Un BCR puede unir filas de días distintos, incluso de la misma cuenta (sale como
mutuo y vuelve al día siguiente): se arma con la cuenta puente.

En un overnight, la fila que sale del banco es el cargo y la que entra, el
abono. **Corregir tipo o pareja** sirve cuando la app se equivocó, y
**Deshacer** vuelve a lo automático. Todo se guarda en el navegador, por
empresa y mes, y se vuelve a aplicar al cargar otra vez el Excel.

## Alertas de códigos

Al recargar el Excel, la página compara sus códigos con los de la hoja:

| Estado | Qué significa | Qué hacer |
|---|---|---|
| Falta pegar | El Excel aún no tiene el código | Pegarlo |
| No coincide | El Excel tiene otro código | **El Excel está bien** si se corrigió a mano; si no, pegar el de la página |
| Fila no encontrada | La fila se eliminó o cambió más de un dato | **Borrar** si ya no aplica |

Borrar una alerta no toca el Excel ni AX. Se puede deshacer, y queda en
**Alertas borradas** por si hay que restaurarla.

## Actualizar bancos

Se arrastran juntos los archivos descargados del BCP (últimos movimientos o
históricos) y del BBVA (`ci00_excel`) y los Excel de las empresas. La app:

- busca la hoja de cada cuenta por el número que está arriba en la propia hoja
  (los números de cuenta no se guardan en este repositorio);
- separa lo que ya está de lo nuevo por fecha, lado y monto, aunque la glosa
  haya cambiado, y usa el saldo del banco para resolver las dudas;
- no confunde operaciones con el mismo nombre: un EFECTIVO, una comisión o un ITF
  nunca se renombran, así que solo valen por uno igual del mismo día; las
  transferencias, lotes y overnights sí pueden tener otra glosa u otra fecha
  cercana (el banco cambia de día lo que se hace de noche);
- junta el histórico y los últimos movimientos por el número de operación;
- reconoce lo que estaba anotado como pendiente debajo de la **línea roja** y
  sugiere esa glosa;
- da las filas para copiar y los pasos: cuántas insertar, dónde pegar y qué
  saldo tiene que salir.

La tabla se usa como Excel: se selecciona con el mouse (o Mayús y flechas), se
copia con Ctrl+C, doble clic cambia una glosa y Supr quita filas. Al copiar van
las glosas cambiadas; el N° de operación va aparte para no pisar el SALDO.

En el BCP se arma el **día completo**: lo que ya estaba (con su glosa) y lo
nuevo, primero los abonos y luego los cargos, de mayor a menor, para pegarlo
encima. Avisa si una fila con color o con lote cambia de lugar, porque eso no
se mueve al pegar. La otra opción inserta solo lo nuevo en su sitio. En el BBVA
va lo nuevo al final, por número de movimiento.

**Pagos observados (O/B) del BBVA:** cuentan en el saldo contable pero no están
disponibles. Mientras tanto van con el mismo monto en DEBE y HABER, y la fecha en
que se liberan en la columna de cheques. El ITF va siempre en la fila siguiente.
Al liberarse, la app pide borrar ese HABER. Si lo
rechazan, el banco lo devuelve con un cargo igual y el ITF en positivo: también se
borra el HABER, porque el cargo ya lo descuenta. La fecha sale del archivo o, si no
está, es el siguiente día hábil (no conoce los feriados movibles).

A los lotes del BCP se les agrega la glosa del banco: `LOTE PROV TLC 6884`.
Y a los haberes y CTS: `PLANILLA / HABER TLC 1234`.

No escribe en ningún archivo. El ITF de un abono del BBVA va en su misma fila
y el de un cargo, en una fila aparte.

### Descargar las hojas

**Descargar las hojas de Google** baja todos los Excel con un clic. La primera
vez se pega el enlace de cada hoja; los enlaces se guardan solo en ese
navegador, nunca en este repositorio. Se usa la sesión de Google ya abierta: la
app no pide la clave ni recibe acceso a las hojas.

## Apariencia

El botón **Apariencia** cambia el estilo (panel lateral, banca digital o
compacto), el color y el modo claro u oscuro. Se recuerda en el navegador y
cada estilo guarda su propio color. Los estilos y colores están en
`web/temas.css`; las letras, en `web/fuentes` (licencia OFL).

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
