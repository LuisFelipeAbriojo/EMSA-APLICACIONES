// Interfaz: carga Pyodide, el paquete `aplicador` y muestra los asientos.

const ARCHIVOS_PY = [
  "__init__.py", "modelos.py", "formato.py", "xlsx.py",
  "lector.py", "operaciones.py", "web.py",
];
const RUTA_TMP = "/tmp/libro.xlsx";

const $ = (id) => document.getElementById(id);
let pyodide = null;
let config = null;

const formatoMonto = new Intl.NumberFormat("en-US", {
  minimumFractionDigits: 2, maximumFractionDigits: 2,
});

function estado(texto, error = false) {
  $("estado").textContent = texto;
  $("estado").classList.toggle("error", error);
}

async function iniciar() {
  const hoy = new Date();
  $("mes").value = `${hoy.getFullYear()}-${String(hoy.getMonth() + 1).padStart(2, "0")}`;

  config = await (await fetch("config/empresas.json", { cache: "no-store" })).json();
  for (const nombre of Object.keys(config.empresas)) {
    $("empresa").add(new Option(nombre, nombre));
  }

  pyodide = await loadPyodide();
  pyodide.FS.mkdirTree("/home/pyodide/aplicador");
  for (const archivo of ARCHIVOS_PY) {
    const respuesta = await fetch(`aplicador/${archivo}`, { cache: "no-store" });
    if (!respuesta.ok) throw new Error(`No se pudo cargar aplicador/${archivo} (${respuesta.status})`);
    const codigo = await respuesta.text();
    pyodide.FS.writeFile(`/home/pyodide/aplicador/${archivo}`, codigo);
  }
  pyodide.runPython("import aplicador.web");

  $("procesar").disabled = false;
  $("procesar").textContent = "Generar asientos";
  estado("Listo. Elige el Excel, la empresa y el mes.");
}

// Si el nombre del archivo empieza con el nombre de la empresa, la elige sola.
$("archivo").addEventListener("change", () => {
  const archivo = $("archivo").files[0];
  if (!archivo) return;
  const nombre = archivo.name.toUpperCase();
  const empresa = Object.keys(config.empresas)
    .find((e) => nombre.startsWith(e.toUpperCase() + " "));
  if (empresa) $("empresa").value = empresa;
});

$("procesar").addEventListener("click", async () => {
  const archivo = $("archivo").files[0];
  if (!archivo) { estado("Primero elige el archivo Excel.", true); return; }
  const empresa = $("empresa").value;
  const [anio, mes] = $("mes").value.split("-").map(Number);

  $("procesar").disabled = true;
  estado(`Leyendo ${archivo.name}…`);
  await new Promise((r) => setTimeout(r, 30)); // deja pintar el mensaje

  try {
    const inicio = performance.now();
    pyodide.FS.writeFile(RUTA_TMP, new Uint8Array(await archivo.arrayBuffer()));
    const procesar = pyodide.pyimport("aplicador.web").procesar_archivo;
    const json = procesar(RUTA_TMP, JSON.stringify(config), empresa, anio, mes);
    const resultado = JSON.parse(json);
    mostrar(resultado);
    const segundos = ((performance.now() - inicio) / 1000).toFixed(1);
    estado(`Procesado en ${segundos} s.`);
  } catch (err) {
    console.error(err);
    estado(`Error al procesar: ${err.message || err}`, true);
  } finally {
    $("procesar").disabled = false;
  }
});

// ---------------------------------------------------------------- copiar
let temporizador = null;
async function copiar(texto, celda) {
  try {
    await navigator.clipboard.writeText(texto);
  } catch {
    const area = document.createElement("textarea");
    area.value = texto;
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  document.querySelectorAll(".copiado").forEach((el) => el.classList.remove("copiado"));
  if (celda) celda.classList.add("copiado");
  const aviso = $("aviso-copia");
  aviso.textContent = texto ? `Copiado: ${texto.length > 40 ? texto.slice(0, 40) + "…" : texto}` : "Copiado (vacío)";
  aviso.hidden = false;
  clearTimeout(temporizador);
  temporizador = setTimeout(() => { aviso.hidden = true; }, 1400);
}

function el(tag, clase, texto) {
  const nodo = document.createElement(tag);
  if (clase) nodo.className = clase;
  if (texto !== undefined) nodo.textContent = texto;
  return nodo;
}

function celdaCopiable(mostrar, valorCopia, clase = "") {
  const td = el("td", `copiable ${clase}`.trim(), mostrar);
  td.title = "Clic para copiar";
  td.addEventListener("click", () => copiar(valorCopia, td));
  return td;
}

// ------------------------------------------------- aplicados y códigos AX
// Se guardan en el navegador (localStorage), por asiento.
function claveAsiento(empresa, asiento) {
  const filas = asiento.origen.map((o) => `${o.hoja}:${o.fila}`).join("|");
  return `${empresa}:${asiento.descripcion}:${filas}`;
}
const leerLote = (clave) => localStorage.getItem(`lote:${clave}`) || "";
const estaAplicado = (clave) =>
  localStorage.getItem(`aplicado:${clave}`) === "1" || leerLote(clave) !== "";

function guardarLote(clave, lote) {
  if (lote) localStorage.setItem(`lote:${clave}`, lote);
  else localStorage.removeItem(`lote:${clave}`);
}
function guardarAplicado(clave, si) {
  if (si) localStorage.setItem(`aplicado:${clave}`, "1");
  else localStorage.removeItem(`aplicado:${clave}`);
}

// ---------------------------------------------------------------- render
const COLUMNAS = ["Fecha", "Empresa", "Tipo de cuenta", "Cuenta", "Descripción", "Débito", "Crédito", "Tipo tr."];

function tablaLineas(asiento) {
  const tabla = el("table", "lineas");
  const cabecera = tabla.createTHead().insertRow();
  for (const c of COLUMNAS) cabecera.appendChild(el("th", "", c));
  cabecera.appendChild(el("th", "", ""));

  const cuerpo = tabla.createTBody();
  for (const ln of asiento.lineas) {
    const fila = cuerpo.insertRow();
    const debito = ln.debito == null ? "" : ln.debito.toFixed(2);
    const credito = ln.credito == null ? "" : ln.credito.toFixed(2);

    fila.appendChild(celdaCopiable(ln.fecha, ln.fecha));
    fila.appendChild(celdaCopiable(ln.empresa, ln.empresa));
    fila.appendChild(celdaCopiable(ln.tipo_cuenta, ln.tipo_cuenta));
    const cuenta = celdaCopiable(ln.cuenta, ln.falta_cuenta ? "" : ln.cuenta,
      ln.falta_cuenta ? "falta" : "");
    if (ln.falta_cuenta) cuenta.title = "Cuenta no configurada: agrégala en config/empresas.json";
    fila.appendChild(cuenta);
    fila.appendChild(celdaCopiable(ln.descripcion, ln.descripcion, "desc"));
    if (ln.monto_manual) {
      const td = el("td", "manual", "según AX");
      td.colSpan = 2;
      fila.appendChild(td);
    } else {
      fila.appendChild(celdaCopiable(debito && formatoMonto.format(ln.debito), debito, "num"));
      fila.appendChild(celdaCopiable(credito && formatoMonto.format(ln.credito), credito, "num"));
    }
    fila.appendChild(celdaCopiable(ln.tipo_tr, ln.tipo_tr));

    const tsv = [ln.fecha, ln.empresa, ln.tipo_cuenta, ln.falta_cuenta ? "" : ln.cuenta,
      ln.descripcion, debito, credito, ln.tipo_tr].join("\t");
    const accion = el("td", "accion");
    const boton = el("button", "mini", "fila");
    boton.title = "Copiar toda la línea (separada por tabulaciones)";
    boton.addEventListener("click", () => copiar(tsv, fila));
    accion.appendChild(boton);
    fila.appendChild(accion);

    if (ln.nota) {
      const notaFila = cuerpo.insertRow();
      const td = el("td", "nota", ln.nota);
      td.colSpan = COLUMNAS.length + 1;
      notaFila.appendChild(td);
    }
  }
  return tabla;
}

function tarjeta(resultado, asiento, numero) {
  const clave = claveAsiento(resultado.empresa, asiento);
  const art = el("article", "asiento");
  art.classList.toggle("hecho", estaAplicado(clave));

  const cab = el("div", "cabecera");
  cab.appendChild(el("span", "numero", `${numero}`));
  cab.appendChild(el("span", `tipo tipo-${asiento.tipo.split(" ")[0].toLowerCase()}`, asiento.tipo));
  const desc = el("button", "descripcion", asiento.descripcion);
  desc.title = "Clic para copiar la descripción del lote";
  desc.addEventListener("click", () => copiar(asiento.descripcion, desc));
  cab.appendChild(desc);

  const marca = el("div", "marca");
  const lote = el("input", "lote");
  lote.type = "text";
  lote.placeholder = `Lote AX (${resultado.prefijo_lote || ""}…)`;
  lote.title = "Pega aquí el número de lote que te devuelve AX";
  lote.value = leerLote(clave);
  const etiqueta = el("label", "check");
  const check = el("input");
  check.type = "checkbox";
  check.checked = estaAplicado(clave);
  etiqueta.append(check, " Aplicado");

  const refrescar = () => {
    art.classList.toggle("hecho", estaAplicado(clave));
    check.checked = estaAplicado(clave);
    actualizarResumen(resultado);
    mostrarCodigos(resultado);
  };
  lote.addEventListener("input", () => {
    guardarLote(clave, lote.value.trim().toUpperCase());
    refrescar();
  });
  lote.addEventListener("blur", () => { lote.value = leerLote(clave); });
  check.addEventListener("change", () => {
    guardarAplicado(clave, check.checked);
    refrescar();
  });
  marca.append(lote, etiqueta);
  cab.appendChild(marca);
  art.appendChild(cab);

  for (const aviso of asiento.avisos) art.appendChild(el("p", "aviso", aviso));
  art.appendChild(tablaLineas(asiento));

  const origen = el("p", "origen");
  origen.textContent = "Excel: " + asiento.origen
    .map((o) => `${o.hoja} fila ${o.fila} (${o.lado} ${formatoMonto.format(o.monto)})`
      + (o.referencia ? " [cargo, referencia]" : ""))
    .join(" · ");
  art.appendChild(origen);
  return art;
}

function actualizarResumen(resultado) {
  const hechos = resultado.asientos
    .filter((a) => estaAplicado(claveAsiento(resultado.empresa, a))).length;
  const total = resultado.asientos.length;
  const resumen = $("resumen");
  resumen.hidden = false;
  resumen.innerHTML = "";
  const dato = (valor, texto) => {
    const caja = el("div", "dato");
    caja.append(el("strong", "", valor), el("span", "", texto));
    return caja;
  };
  resumen.append(
    dato(`${resultado.empresa}`, `${resultado.codigo_ax} · ${resultado.periodo}`),
    dato(`${total}`, "asientos por aplicar"),
    dato(`${hechos}/${total}`, "marcados como aplicados"),
    dato(`${resultado.no_reconocidas.length}`, "filas no reconocidas"),
    dato(`${resultado.aplicadas}`, "filas azules ya con lote"),
  );
}

// Códigos para volver al Excel: cada fila (pestaña y fila) con su lote.
function mostrarCodigos(resultado) {
  const filas = [];
  for (const a of resultado.asientos) {
    const lote = leerLote(claveAsiento(resultado.empresa, a));
    if (!lote) continue;
    for (const o of a.origen) if (!o.referencia) filas.push({ ...o, lote });
  }
  const orden = Object.fromEntries((resultado.orden_hojas || []).map((h, i) => [h, i]));
  filas.sort((x, y) => (orden[x.hoja] ?? 99) - (orden[y.hoja] ?? 99) || x.fila - y.fila);

  const caja = $("codigos");
  caja.innerHTML = "";
  caja.hidden = !filas.length;
  if (!filas.length) return;
  caja.appendChild(el("h2", "", "Códigos para pegar en el Excel"));
  caja.appendChild(el("p", "sub",
    "Ordenados por pestaña y fila. Clic en el código para copiarlo. " +
    "Los BCR llevan el mismo código en las dos cuentas."));
  const tabla = el("table", "lineas");
  const cab = tabla.createTHead().insertRow();
  for (const c of ["Pestaña", "Fila", "Fecha", "Concepto", "Lado", "Monto", "Código AX"]) {
    cab.appendChild(el("th", "", c));
  }
  const cuerpo = tabla.createTBody();
  let hojaAnterior = null;
  for (const f of filas) {
    const tr = cuerpo.insertRow();
    if (f.hoja !== hojaAnterior) tr.className = "nueva-hoja";
    hojaAnterior = f.hoja;
    for (const v of [f.hoja, f.fila, f.fecha, f.concepto, f.lado]) tr.appendChild(el("td", "", String(v)));
    tr.appendChild(el("td", "num", formatoMonto.format(f.monto)));
    tr.appendChild(celdaCopiable(f.lote, f.lote, "codigo"));
  }
  caja.appendChild(tabla);
}

function mostrar(resultado) {
  actualizarResumen(resultado);
  const cont = $("asientos");
  cont.innerHTML = "";
  for (const h of resultado.hojas_faltantes || []) {
    cont.appendChild(el("p", "aviso", `La hoja "${h}" está configurada pero no existe en este Excel.`));
  }
  if (!resultado.asientos.length) {
    cont.appendChild(el("p", "vacio", "No hay filas azules pendientes en este mes."));
  }
  resultado.asientos.forEach((a, i) => cont.appendChild(tarjeta(resultado, a, i + 1)));
  mostrarCodigos(resultado);

  const nr = $("no-reconocidas");
  nr.innerHTML = "";
  nr.hidden = !resultado.no_reconocidas.length;
  if (resultado.no_reconocidas.length) {
    nr.appendChild(el("h2", "", "Filas azules que no reconocí"));
    nr.appendChild(el("p", "sub", "No calzan con Overnight, BCR ni Cambio de moneda. Aplícalas a mano."));
    const tabla = el("table", "lineas");
    const cab = tabla.createTHead().insertRow();
    for (const c of ["Hoja", "Fila", "Fecha", "Concepto", "Lado", "Monto"]) cab.appendChild(el("th", "", c));
    const cuerpo = tabla.createTBody();
    for (const o of resultado.no_reconocidas) {
      const f = cuerpo.insertRow();
      for (const v of [o.hoja, o.fila, o.fecha, o.concepto, o.lado]) f.appendChild(el("td", "", String(v)));
      f.appendChild(el("td", "num", formatoMonto.format(o.monto)));
    }
    nr.appendChild(tabla);
  }
}

iniciar().catch((err) => {
  console.error(err);
  estado(`No se pudo iniciar: ${err.message || err}`, true);
});
