// Interfaz: carga Pyodide, el paquete `aplicador` y muestra los asientos.

const ARCHIVOS_PY = [
  "__init__.py", "modelos.py", "formato.py", "xlsx.py",
  "lector.py", "operaciones.py", "bancos.py", "web.py", "xlsx_escritor.py",
];
const RUTA_TMP = "/tmp/libro.xlsx";

const $ = (id) => document.getElementById(id);

// Si el navegador mezcló una página vieja (en caché) con este script, falta
// lo nuevo: se recarga una vez con otra URL para traer la página al día.
if (!$("vista-registro") || !$("clasificador") || !$("descargas") || !$("reg-formato")) {
  const url = new URL(location.href);
  if (!url.searchParams.has("recarga")) {
    url.searchParams.set("recarga", Date.now());
    location.replace(url);
  }
  throw new Error("Página desactualizada: recarga con Ctrl+F5.");
}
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
  $("reg-mes").value = $("mes").value;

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
  $("reg-procesar").disabled = false;
  $("reg-procesar").textContent = "Agregar al registro";
  prepararBancos();
  mostrarDescargas();
  mostrarRegistroMes();
  estado("Listo. Elige el Excel, la empresa y el mes.");
}

// Si el nombre del archivo empieza con el nombre de la empresa, la elige sola.
function empresaDeArchivo(nombreArchivo) {
  const nombre = nombreArchivo.toUpperCase();
  return Object.keys(config.empresas)
    .find((e) => nombre.startsWith(e.toUpperCase() + " ")) || null;
}
$("archivo").addEventListener("change", () => {
  const archivo = $("archivo").files[0];
  $("nombre-archivo").textContent = archivo ? archivo.name : "Arrastra el Excel aquí o haz clic para elegirlo";
  $("zona-archivo").classList.toggle("con-archivo", !!archivo);
  if (!archivo) return;
  const empresa = empresaDeArchivo(archivo.name);
  if (empresa) $("empresa").value = empresa;
});

for (const [evento, encima] of [["dragover", true], ["dragleave", false], ["drop", false]]) {
  $("zona-archivo").addEventListener(evento, (e) => {
    if (!e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    $("zona-archivo").classList.toggle("encima", encima);
    if (evento !== "drop") return;
    if (!/\.xlsx$/i.test(e.dataTransfer.files[0]?.name || "")) {
      estado("Ese archivo no es un Excel .xlsx.", true);
      return;
    }
    $("archivo").files = e.dataTransfer.files;
    $("archivo").dispatchEvent(new Event("change"));
  });
}

// ---------------------------------------------------------------- pestañas
const VISTAS = ["asientos", "registro", "bancos"];
function irA(vista) {
  document.querySelectorAll(".pestana").forEach((b) =>
    b.classList.toggle("activa", b.dataset.vista === vista));
  for (const v of VISTAS) $(`vista-${v}`).hidden = vista !== v;
  if (location.hash !== `#${vista}`) history.replaceState(null, "", `#${vista}`);
  if (vista === "registro" && config) mostrarRegistroMes();
}
document.querySelectorAll(".pestana").forEach((b) =>
  b.addEventListener("click", () => irA(b.dataset.vista)));
irA(VISTAS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "asientos");

async function procesarExcel(archivo, empresa, anio, mes) {
  pyodide.FS.writeFile(RUTA_TMP, new Uint8Array(await archivo.arrayBuffer()));
  const procesar = pyodide.pyimport("aplicador.web").procesar_archivo;
  const manuales = JSON.stringify(leerManuales(empresa, anio, mes));
  const resultado = JSON.parse(procesar(RUTA_TMP, JSON.stringify(config), empresa, anio, mes, manuales));
  guardarRegistro(resultado, archivo.name);
  return resultado;
}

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
    const resultado = await procesarExcel(archivo, empresa, anio, mes);
    actual = { empresa, anio, mes, resultado };
    filtro = "todos";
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

// ------------------------------------------------------------- apariencia
// Estilo, color y modo se guardan en el navegador; index.html los aplica.
function pintarApariencia() {
  const caja = $("apariencia");
  const { estilo, color, tema } = document.documentElement.dataset;
  caja.innerHTML = "";
  const grupo = (titulo, opciones, elegida, guardar, muestra = false) => {
    const nodo = el("div", "grupo");
    nodo.setAttribute("role", "group");
    nodo.setAttribute("aria-label", titulo);
    for (const [clave, nombre] of Object.entries(opciones)) {
      const b = el("button", muestra ? "muestra" : "elegible", muestra ? "" : nombre);
      if (muestra) {
        b.dataset.color = clave;
        b.title = nombre;
        b.setAttribute("aria-label", nombre);
      }
      b.setAttribute("aria-pressed", clave === elegida);
      b.addEventListener("click", () => {
        guardar(clave);
        APARIENCIA.aplicar();
        pintarApariencia();
        // Al redibujar se pierde el foco: vuelve a la opción elegida.
        caja.querySelector(`[aria-label="${titulo}"] [aria-pressed="true"]`).focus();
      });
      nodo.appendChild(b);
    }
    caja.append(el("h2", "", muestra ? `${titulo}: ${opciones[elegida]}` : titulo), nodo);
  };
  grupo("Estilo", APARIENCIA.estilos, estilo, (v) => localStorage.setItem("estilo", v));
  grupo("Color", APARIENCIA.colores, color, (v) => localStorage.setItem(`color:${estilo}`, v), true);
  grupo("Modo", { claro: "Claro", oscuro: "Oscuro" }, tema, (v) => localStorage.setItem("tema", v));
}
pintarApariencia();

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
  avisar(texto ? `Copiado: ${texto.length > 40 ? texto.slice(0, 40) + "…" : texto}` : "Copiado (vacío)");
}

// Mensaje corto abajo; con `deshacer` se queda más tiempo y ofrece volver atrás.
function avisar(texto, deshacer = null) {
  const aviso = $("aviso-copia");
  aviso.textContent = texto;
  if (deshacer) {
    const boton = el("button", "deshacer", "Deshacer");
    boton.addEventListener("click", () => { aviso.hidden = true; deshacer(); });
    aviso.appendChild(boton);
  }
  aviso.hidden = false;
  clearTimeout(temporizador);
  temporizador = setTimeout(() => { aviso.hidden = true; }, deshacer ? 8000 : 2200);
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
// El código de lote se guarda por fila del Excel, identificada por su firma
// (pestaña, fecha, concepto, lado y monto) y no por el número de fila, para
// que la conciliación funcione aunque se inserten filas en el Excel.
const PREFIJO_LOTE = "lotefila:";
const firma = (o) => `${o.hoja}|${o.fecha}|${o.concepto}|${o.lado}|${Number(o.monto).toFixed(2)}`;
const claveFila = (empresa, o) => `${PREFIJO_LOTE}${empresa}:${firma(o)}`;
const filasConLote = (asiento) => asiento.origen.filter((o) => !o.referencia);

function leerLoteAsiento(empresa, asiento) {
  for (const o of filasConLote(asiento)) {
    const guardado = localStorage.getItem(claveFila(empresa, o));
    if (guardado) return JSON.parse(guardado).lote;
  }
  return "";
}

function guardarLoteAsiento(empresa, asiento, lote) {
  for (const o of filasConLote(asiento)) {
    const clave = claveFila(empresa, o);
    if (lote) {
      localStorage.setItem(clave, JSON.stringify({
        lote, hoja: o.hoja, fila: o.fila, fecha: o.fecha, concepto: o.concepto,
        lado: o.lado, monto: o.monto, descripcion: asiento.descripcion,
      }));
      localStorage.removeItem(claveBorrada(clave));
    } else {
      localStorage.removeItem(clave);
    }
  }
}

// Todos los códigos guardados de una empresa en el período (MM/AAAA).
function lotesGuardados(empresa, periodo) {
  const prefijo = `${PREFIJO_LOTE}${empresa}:`;
  const lista = [];
  for (let i = 0; i < localStorage.length; i++) {
    const clave = localStorage.key(i);
    if (!clave.startsWith(prefijo)) continue;
    const dato = JSON.parse(localStorage.getItem(clave));
    if (dato.fecha.slice(3) === periodo) lista.push({ clave, ...dato });
  }
  return lista;
}

// Alertas borradas: el código sale de la conciliación pero se guarda aparte
// para poder restaurarlo.
const PREFIJO_BORRADA = "lotedescartado:";
const claveBorrada = (clave) => PREFIJO_BORRADA + clave.slice(PREFIJO_LOTE.length);

function borrarAlertas(resultado, filas) {
  const claves = [];
  for (const f of filas) {
    const dato = localStorage.getItem(f.clave);
    if (!dato) continue;
    localStorage.setItem(claveBorrada(f.clave), dato);
    localStorage.removeItem(f.clave);
    claves.push(f.clave);
  }
  mostrar(resultado);
  avisar(claves.length === 1 ? "Alerta borrada." : `${claves.length} alertas borradas.`,
    () => restaurarAlertas(claves));
}

// No pisa un código que se haya escrito después para la misma fila.
function restaurarAlertas(claves) {
  for (const clave of claves) {
    const dato = localStorage.getItem(claveBorrada(clave));
    if (dato && !localStorage.getItem(clave)) localStorage.setItem(clave, dato);
    localStorage.removeItem(claveBorrada(clave));
  }
  mostrar(actual.resultado);
}

function alertasBorradas(empresa, periodo) {
  const prefijo = `${PREFIJO_BORRADA}${empresa}:`;
  return Object.keys(localStorage).filter((k) => k.startsWith(prefijo))
    .map((k) => ({ clave: PREFIJO_LOTE + k.slice(PREFIJO_BORRADA.length), ...JSON.parse(localStorage.getItem(k)) }))
    .filter((d) => d.fecha.slice(3) === periodo);
}

const estaAplicado = (empresa, asiento) =>
  localStorage.getItem(`aplicado:${claveAsiento(empresa, asiento)}`) === "1"
  || leerLoteAsiento(empresa, asiento) !== "";

function guardarAplicado(clave, si) {
  if (si) localStorage.setItem(`aplicado:${clave}`, "1");
  else localStorage.removeItem(`aplicado:${clave}`);
}

// ---------------------------------------------------------------- render
const COLUMNAS = ["Fecha", "Tipo de cuenta", "Cuenta", "Descripción", "Débito", "Crédito", "Tipo tr."];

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

    const tsv = [ln.fecha, ln.tipo_cuenta, ln.falta_cuenta ? "" : ln.cuenta,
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
  const empresa = resultado.empresa;
  const clave = claveAsiento(empresa, asiento);
  const aplicado = () => estaAplicado(empresa, asiento);
  const art = el("article", "asiento");
  art.classList.toggle("hecho", aplicado());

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
  lote.value = leerLoteAsiento(empresa, asiento);
  const etiqueta = el("label", "check");
  const check = el("input");
  check.type = "checkbox";
  check.checked = aplicado();
  etiqueta.append(check, " Aplicado");

  // Los aplicados se pliegan; el botón los vuelve a abrir.
  const plegar = el("button", "mini plegar");
  const ponerPlegado = (si) => {
    art.classList.toggle("plegado", si);
    plegar.textContent = si ? "Ver" : "Ocultar";
    plegar.setAttribute("aria-expanded", !si);
  };
  plegar.addEventListener("click", () => ponerPlegado(!art.classList.contains("plegado")));
  ponerPlegado(aplicado());

  const refrescar = () => {
    art.classList.toggle("hecho", aplicado());
    check.checked = aplicado();
    actualizarResumen(resultado);
    document.querySelector(".filtros").replaceWith(barraFiltros(resultado));
    mostrarCodigos(resultado);
  };
  lote.addEventListener("input", () => {
    guardarLoteAsiento(empresa, asiento, lote.value.trim().toUpperCase());
    refrescar();
  });
  lote.addEventListener("change", () => ponerPlegado(aplicado()));
  lote.addEventListener("blur", () => { lote.value = leerLoteAsiento(empresa, asiento); });
  check.addEventListener("change", () => {
    guardarAplicado(clave, check.checked);
    refrescar();
    ponerPlegado(aplicado());
  });
  marca.append(lote, etiqueta, plegar);
  cab.appendChild(marca);
  art.appendChild(cab);

  const cuerpo = el("div", "cuerpo");
  art.appendChild(cuerpo);
  for (const aviso of asiento.avisos) cuerpo.appendChild(el("p", "aviso", aviso));
  const marco = el("div", "marco-tabla");
  marco.appendChild(tablaLineas(asiento));
  cuerpo.appendChild(marco);

  const pie = el("div", "pie");
  const origen = el("p", "origen");
  origen.textContent = "Excel: " + asiento.origen
    .map((o) => `${o.hoja} fila ${o.fila} (${o.lado} ${formatoMonto.format(o.monto)})`
      + (o.referencia ? " [cargo, referencia]" : ""))
    .join(" · ");
  pie.appendChild(origen);
  accionesClasificar(art, pie, asiento);
  cuerpo.appendChild(pie);
  return art;
}

function actualizarResumen(resultado) {
  const hechos = resultado.asientos
    .filter((a) => estaAplicado(resultado.empresa, a)).length;
  const conc = conciliar(resultado);
  const cuenta = (estado) => conc.filter((f) => f.estado === estado).length;
  const total = resultado.asientos.length;
  const resumen = $("resumen");
  resumen.hidden = false;
  resumen.innerHTML = "";
  // Los datos que piden algo llevan a su sección.
  const dato = (valor, texto, destino = null, clase = "") => {
    const caja = el(destino ? "button" : "div", `dato ${clase}`);
    caja.append(el("strong", "", valor), el("span", "", texto));
    if (destino) caja.addEventListener("click", () => $(destino).scrollIntoView({ behavior: "smooth" }));
    return caja;
  };
  const avance = dato(`${hechos} de ${total}`, "asientos aplicados", null, "avance");
  const barra = el("progress");
  barra.max = total || 1;
  barra.value = total ? hechos : 1;
  barra.setAttribute("aria-label", "Asientos aplicados");
  avance.appendChild(barra);
  resumen.append(dato(resultado.empresa, resultado.periodo), avance);
  const sueltas = resultado.no_reconocidas.length;
  if (sueltas) resumen.append(dato(`${sueltas}`, "filas sin reconocer", "no-reconocidas", "atencion"));
  const alertas = cuenta("distinto") + cuenta("sinfila");
  if (alertas) resumen.append(dato(`${alertas}`, "alertas de códigos", "codigos", "alerta"));
  if (cuenta("falta")) resumen.append(dato(`${cuenta("falta")}`, "códigos por pegar en el Excel", "codigos"));
  if (cuenta("ok")) resumen.append(dato(`${cuenta("ok")}`, "códigos ya confirmados", "codigos"));
  resumen.append(dato(`${resultado.aplicadas}`, "filas azules ya con lote"));
}

// Qué cambió entre lo guardado en la página y la fila del Excel (si se corrigió).
function cambios(antes, ahora) {
  const lista = [];
  if (antes.fecha !== ahora.fecha) lista.push(`fecha ${antes.fecha} → ${ahora.fecha}`);
  if (antes.concepto !== ahora.concepto) lista.push(`concepto "${antes.concepto}" → "${ahora.concepto}"`);
  if (Number(antes.monto).toFixed(2) !== Number(ahora.monto).toFixed(2)) {
    lista.push(`monto ${formatoMonto.format(antes.monto)} → ${formatoMonto.format(ahora.monto)}`);
  }
  return lista;
}

// Si corrigieron en el Excel una fila cuyo código está guardado pero aún no
// pegado (p. ej. la fecha), el código se pasa a la fila corregida. Solo cuando
// es la misma pestaña y lado, cambió un único dato y no hay otra candidata.
function reubicarCorregidas(resultado) {
  const empresa = resultado.empresa;
  const pendientes = resultado.asientos.flatMap(filasConLote);
  const actuales = new Set([...pendientes, ...(resultado.con_codigo || [])].map(firma));
  for (const g of lotesGuardados(empresa, resultado.periodo)) {
    if (actuales.has(firma(g))) continue;
    const candidatas = pendientes.filter((o) =>
      o.hoja === g.hoja && o.lado === g.lado
      && !localStorage.getItem(claveFila(empresa, o))
      && cambios(g, o).length === 1);
    if (candidatas.length !== 1) continue;
    const o = candidatas[0];
    const corregida = [g.corregida, ...cambios(g, o)].filter(Boolean).join(" · ");
    const { clave, ...dato } = g;
    localStorage.removeItem(clave);
    localStorage.setItem(claveFila(empresa, o), JSON.stringify({
      ...dato, fila: o.fila, fecha: o.fecha, concepto: o.concepto, monto: o.monto, corregida,
    }));
  }
}

// Compara los códigos guardados en la página con los del Excel cargado.
//   ok: el Excel tiene ese código · falta: aún sin código · distinto: otro código
//   · sinfila: la fila ya no está o se corrigió a mano.
// Si la fila se corrigió en el Excel (fecha, concepto o monto) pero ya tiene
// pegado el mismo código, se reconoce por el código y cuenta como ok.
function conciliar(resultado) {
  const enExcel = new Map(); // firma -> [{codigo, fila}]
  const porCodigo = new Map(); // pestaña|lado|CÓDIGO -> [filas]
  for (const o of resultado.con_codigo || []) {
    const lista = enExcel.get(firma(o)) || [];
    lista.push(o);
    enExcel.set(firma(o), lista);
    const k = `${o.hoja}|${o.lado}|${o.codigo.trim().toUpperCase()}`;
    porCodigo.set(k, [...(porCodigo.get(k) || []), o]);
  }
  const filaActual = new Map(); // firma -> fila en el Excel cargado (si se movió)
  for (const o of resultado.movimientos) filaActual.set(firma(o), o.fila);

  return lotesGuardados(resultado.empresa, resultado.periodo).map((g) => {
    const encontrados = enExcel.get(firma(g)) || [];
    const igual = encontrados.find((o) => o.codigo.toUpperCase() === g.lote);
    if (igual) return { ...g, fila: igual.fila, estado: "ok" };
    if (encontrados.length) {
      return { ...g, fila: encontrados[0].fila, estado: "distinto", codigoExcel: encontrados[0].codigo };
    }
    const mismoCodigo = porCodigo.get(`${g.hoja}|${g.lado}|${g.lote}`) || [];
    if (mismoCodigo.length) {
      const o = [...mismoCodigo].sort((x, y) => cambios(g, x).length - cambios(g, y).length)[0];
      const corregida = [g.corregida, ...cambios(g, o)].filter(Boolean).join(" · ");
      return { ...g, fila: o.fila, fecha: o.fecha, concepto: o.concepto, monto: o.monto,
               estado: "ok", corregida };
    }
    const fila = filaActual.get(firma(g));
    return { ...g, fila: fila ?? g.fila, estado: fila == null ? "sinfila" : "falta" };
  });
}

const ESTADOS = {
  falta: ["⏳ Falta pegar", "est-falta"],
  ok: ["✅ Ya en el Excel", "est-ok"],
  distinto: ["⚠️ No coincide", "est-distinto"],
  sinfila: ["❓ Fila no encontrada", "est-distinto"],
};

// Códigos para volver al Excel, con su estado de conciliación.
function mostrarCodigos(resultado) {
  const filas = conciliar(resultado);
  const orden = Object.fromEntries((resultado.orden_hojas || []).map((h, i) => [h, i]));
  filas.sort((x, y) => (orden[x.hoja] ?? 99) - (orden[y.hoja] ?? 99) || x.fila - y.fila);

  const caja = $("codigos");
  caja.innerHTML = "";
  const borradas = alertasBorradas(resultado.empresa, resultado.periodo);
  caja.hidden = !filas.length && !borradas.length;
  if (caja.hidden) return;

  const titulo = el("div", "titulo-codigos");
  titulo.appendChild(el("h2", "", "Códigos para pegar en el Excel"));
  const confirmados = filas.filter((f) => f.estado === "ok");
  if (confirmados.length) {
    const limpiar = el("button", "mini", `Quitar los ${confirmados.length} ya confirmados`);
    limpiar.title = "Borra de la página los códigos que el Excel ya tiene";
    limpiar.addEventListener("click", () => {
      confirmados.forEach((f) => localStorage.removeItem(f.clave));
      actualizarResumen(resultado);
      mostrarCodigos(resultado);
    });
    titulo.appendChild(limpiar);
  }
  caja.appendChild(titulo);
  const distintas = filas.filter((f) => f.estado === "distinto");
  const perdidas = filas.filter((f) => f.estado === "sinfila");
  if (distintas.length || perdidas.length) caja.appendChild(panelAlertas(resultado, distintas, perdidas));
  if (borradas.length) caja.appendChild(panelBorradas(borradas));
  if (!filas.length) return;
  caja.appendChild(el("p", "sub",
    "Ordenados por pestaña y fila. Clic en el código para copiarlo. Los BCR llevan " +
    "el mismo código en las dos cuentas. Vuelve a cargar el Excel actualizado para " +
    "comprobar que quedaron pegados."));

  const tabla = el("table", "lineas");
  const cab = tabla.createTHead().insertRow();
  for (const c of ["Estado", "Pestaña", "Fila", "Fecha", "Concepto", "Lado", "Monto", "Código AX", ""]) {
    cab.appendChild(el("th", "", c));
  }
  const cuerpo = tabla.createTBody();
  let hojaAnterior = null;
  for (const f of filas) {
    const tr = cuerpo.insertRow();
    tr.classList.add(ESTADOS[f.estado][1]);
    if (f.hoja !== hojaAnterior) tr.classList.add("nueva-hoja");
    hojaAnterior = f.hoja;
    const estadoTd = el("td", "estado-fila", ESTADOS[f.estado][0]);
    if (f.estado === "distinto") estadoTd.title = `En el Excel dice ${f.codigoExcel}`;
    if (f.corregida) {
      estadoTd.appendChild(el("div", "corregida", `Corregida en el Excel: ${f.corregida}`));
    }
    tr.appendChild(estadoTd);
    for (const v of [f.hoja, f.fila, f.fecha, f.concepto, f.lado]) tr.appendChild(el("td", "", String(v)));
    tr.appendChild(el("td", "num", formatoMonto.format(f.monto)));
    const codigo = celdaCopiable(f.lote, f.lote, "codigo");
    if (f.estado === "distinto") {
      codigo.appendChild(el("span", "excel-dice", ` (Excel: ${f.codigoExcel})`));
    }
    tr.appendChild(codigo);
    const accion = el("td", "accion");
    if (f.estado !== "ok") {
      const quitar = el("button", "mini", f.estado === "distinto" ? "El Excel está bien" : "Borrar");
      quitar.title = "Borra de la página el código guardado. No cambia el Excel ni AX.";
      quitar.addEventListener("click", () => {
        // Sin código en el Excel ni en la página, el asiento vuelve a salir como pendiente.
        if (f.estado === "falta" && !confirm(
          `El Excel todavía no tiene el código ${f.lote} (${f.hoja} fila ${f.fila}).\n\n` +
          "Si lo borras, la fila vuelve a quedar sin lote y podrías aplicarla dos veces en AX. ¿Borrarlo?")) return;
        borrarAlertas(resultado, [f]);
      });
      accion.appendChild(quitar);
    }
    tr.appendChild(accion);
  }
  const marco = el("div", "marco-tabla");
  marco.appendChild(tabla);
  caja.appendChild(marco);
}

// Explica las alertas y permite resolverlas todas juntas.
function panelAlertas(resultado, distintas, perdidas) {
  const panel = el("div", "panel-alertas");
  const grupo = (filas, texto, boton) => {
    if (!filas.length) return;
    const linea = el("div", "linea-alerta");
    const b = el("button", "mini", boton);
    b.addEventListener("click", () => borrarAlertas(resultado, filas));
    linea.append(el("p", "", texto), b);
    panel.appendChild(linea);
  };
  grupo(distintas,
    `${distintas.length === 1 ? "1 código no coincide" : `${distintas.length} códigos no coinciden`} ` +
    "con el Excel. Si lo corregiste a mano, el del Excel es el bueno y puedes borrar la alerta. Si no, " +
    "copia el código de la tabla y pégalo en el Excel.",
    distintas.length === 1 ? "El Excel está bien: borrar" : `El Excel está bien: borrar las ${distintas.length}`);
  grupo(perdidas,
    `${perdidas.length === 1 ? "1 código es de una fila que ya no encuentro" : `${perdidas.length} códigos son de filas que ya no encuentro`} ` +
    "en este Excel: la eliminaron o le cambiaron más de un dato. Comprueba que cargaste el Excel correcto.",
    perdidas.length === 1 ? "Borrar" : `Borrar los ${perdidas.length}`);
  return panel;
}

function panelBorradas(borradas) {
  const det = el("details", "borradas");
  det.appendChild(el("summary", "", `Alertas borradas (${borradas.length})`));
  for (const b of borradas) {
    const linea = el("div", "linea-alerta");
    const volver = el("button", "mini", "Restaurar");
    volver.addEventListener("click", () => restaurarAlertas([b.clave]));
    linea.append(el("p", "", `${b.lote} · ${b.hoja} · ${b.fecha} · ${b.concepto} · ${formatoMonto.format(b.monto)}`), volver);
    det.appendChild(linea);
  }
  return det;
}

// --------------------------------------------------- registro de overnights
// Pestaña aparte. El registro de cada empresa se guarda por mes en este
// navegador cada vez que se procesa su Excel (aquí o en Asientos), y se
// muestran todas juntas para copiar o descargar como Excel.
// Formato de la hoja OVERNIGHT (columnas B a L). TOTAL INT. EN USD (M) se
// muestra pero no se copia: en la hoja es una fórmula.
const COLUMNAS_REGISTRO = ["DESDE", "HASTA", "MES", "Empresa", "BANCO", "SOLES", "DÓLARES",
  "TASA", "DÍAS", "I. SOLES", "I. DÓLARES"];
const PREFIJO_REGMES = "regmes:";

// Formato de la base 2027 (hoja OVERNIGHTS, columnas A a I): una columna de
// moneda y una de monto. Lo demás (mes, días, USD) lo calcula la base.
const COLUMNAS_BASE = ["Desde", "Hasta", "Empresa", "Banco", "Moneda", "Monto",
  "Tasa anual", "Interés del banco", "Observación"];
const CLAVE_FORMATO = "registro:formato";
const formatoRegistro = () => (localStorage.getItem(CLAVE_FORMATO) === "hoja" ? "hoja" : "base");

function valoresBase(f) {
  return [f.desde, f.hasta, f.empresa, f.banco, f.moneda,
    f.capital == null ? "" : String(f.capital), f.tasa, f.interes.toFixed(2),
    f.avisos.join(" ").replace(/\s+/g, " ")];
}

function valoresRegistro(f) {
  const soles = f.moneda === "PEN";
  const num = (v) => (v == null ? "" : String(v));
  return [f.desde, f.hasta, f.mes, f.empresa, f.banco,
    soles ? num(f.capital) : "", soles ? "" : num(f.capital),
    f.tasa, num(f.dias),
    soles ? f.interes.toFixed(2) : "", soles ? "" : f.interes.toFixed(2)];
}

const claveRegistro = (empresa, f) => {
  const abono = f.origen[f.origen.length - 1];
  return `registrado:${empresa}:${abono.hoja}|${abono.fecha}|${Number(abono.monto).toFixed(2)}`;
};
const estaRegistrado = (f) => localStorage.getItem(claveRegistro(f.clave_empresa, f)) === "1";

function guardarRegistro(resultado, archivo) {
  const clave = `${PREFIJO_REGMES}${resultado.periodo}:${resultado.empresa}`;
  const previo = JSON.parse(localStorage.getItem(clave) || "null");
  if (!archivo && !previo) return; // la quitaron del registro: no se vuelve a agregar
  localStorage.setItem(clave, JSON.stringify({
    // Sin archivo: se recalculó lo ya cargado (una clasificación a mano).
    archivo: archivo ?? previo.archivo,
    cargado: archivo ? new Date().toISOString() : previo.cargado,
    filas: resultado.registro_overnight || [],
  }));
}

function periodoRegistro() {
  const [anio, mes] = $("reg-mes").value.split("-");
  return `${mes}/${anio}`;
}

function registrosDelMes(periodo) {
  const datos = {};
  for (const empresa of Object.keys(config.empresas)) {
    const crudo = localStorage.getItem(`${PREFIJO_REGMES}${periodo}:${empresa}`);
    if (crudo) datos[empresa] = JSON.parse(crudo);
  }
  return datos;
}

// Orden de la hoja: empresa (orden de config.orden_registro), banco, fecha.
function filasDelMes(periodo) {
  const orden = config.orden_registro || [];
  const pos = (nombre) => { const i = orden.indexOf(nombre); return i < 0 ? 99 : i; };
  const fecha = (t) => (t ? t.split("/").reverse().join("") : "");
  const filas = [];
  for (const [empresa, dato] of Object.entries(registrosDelMes(periodo))) {
    for (const f of dato.filas) filas.push({ ...f, clave_empresa: empresa });
  }
  return filas.sort((a, b) =>
    pos(a.empresa) - pos(b.empresa) || a.empresa.localeCompare(b.empresa)
    || a.banco.localeCompare(b.banco) || a.moneda.localeCompare(b.moneda)
    || fecha(a.desde || a.hasta).localeCompare(fecha(b.desde || b.hasta))
    || fecha(a.hasta).localeCompare(fecha(b.hasta)));
}

function descargarExcel(filas, periodo) {
  const crear = pyodide.pyimport("aplicador.web").registro_excel;
  const proxy = crear(JSON.stringify(filas), formatoRegistro());
  const bytes = proxy.toJs();
  proxy.destroy();
  const blob = new Blob([bytes], {
    type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  });
  const enlace = document.createElement("a");
  enlace.href = URL.createObjectURL(blob);
  enlace.download = `Overnights ${periodo.replace("/", "-")}.xlsx`;
  enlace.click();
  setTimeout(() => URL.revokeObjectURL(enlace.href), 2000);
}

function mostrarEmpresasRegistro(periodo) {
  const datos = registrosDelMes(periodo);
  const caja = $("reg-empresas");
  caja.innerHTML = "";
  for (const empresa of Object.keys(config.empresas)) {
    const dato = datos[empresa];
    const chip = el("div", `empresa-reg ${dato ? "cargada" : ""}`);
    chip.appendChild(el("strong", "", empresa));
    if (dato) {
      const cuando = new Date(dato.cargado).toLocaleString("es-PE",
        { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
      chip.appendChild(el("span", "", `${dato.filas.length} overnights · ${cuando}`));
      chip.title = `Archivo: ${dato.archivo}`;
      const quitar = el("button", "mini", "quitar");
      quitar.title = "Quitar esta empresa del registro del mes";
      quitar.addEventListener("click", () => {
        localStorage.removeItem(`${PREFIJO_REGMES}${periodo}:${empresa}`);
        mostrarRegistroMes();
      });
      chip.appendChild(quitar);
    } else {
      chip.appendChild(el("span", "", "falta cargar"));
    }
    caja.appendChild(chip);
  }
}

// ------------------------------------------- comparación con la hoja OVERNIGHT
const PREFIJO_HOJA = "hojaovernight:";
const mayus = (t) => String(t || "").trim().toUpperCase().replace(/\s+/g, " ");

function normFecha(t) {
  const m = String(t || "").trim().match(/^(\d{1,2})\/(\d{1,2})\/(\d{2,4})$/);
  if (!m) return "";
  const anio = m[3].length === 2 ? `20${m[3]}` : m[3];
  return `${m[1].padStart(2, "0")}/${m[2].padStart(2, "0")}/${anio}`;
}

function numero(t) {
  const limpio = String(t || "").replace(/[^\d.\-]/g, "");
  return limpio === "" || limpio === "-" ? null : Number(limpio);
}

// Fila pegada de la base 2027: se reconoce porque la quinta columna es la moneda.
function filaDeBase(c, linea) {
  const moneda = mayus(c[4]);
  if (!["PEN", "USD"].includes(moneda) || !normFecha(c[1])) return null;
  return {
    linea, desde: normFecha(c[0]), hasta: normFecha(c[1]), mes: "", empresa: mayus(c[2]),
    banco: mayus(c[3]), moneda, capital: numero(c[5]) || 0, tasa: numero(c[6]),
    dias: null, interes: numero(c[7]),
  };
}

// Filas pegadas de la base 2027 (A..I) o de la hoja OVERNIGHT (B..L, con o sin
// la columna A).
function parsearHoja(texto) {
  const filas = [];
  texto.split(/\r?\n/).forEach((linea, i) => {
    let c = linea.split("\t");
    const deBase = filaDeBase(c, i + 1);
    if (deBase) { filas.push(deBase); return; }
    if (!normFecha(c[0]) && !normFecha(c[1]) && normFecha(c[2])) c = c.slice(1); // venía con la columna A
    if (!normFecha(c[0]) && normFecha(c[1])) c = c.slice(1);
    const hasta = normFecha(c[1]);
    if (!hasta) return; // encabezados o líneas vacías
    const soles = numero(c[5]), dolares = numero(c[6]);
    const moneda = soles ? "PEN" : "USD";
    filas.push({
      linea: i + 1, desde: normFecha(c[0]), hasta, mes: mayus(c[2]), empresa: mayus(c[3]),
      banco: mayus(c[4]), moneda, capital: soles || dolares || 0,
      tasa: numero(c[7]), dias: numero(c[8]),
      interes: moneda === "PEN" ? numero(c[9]) : numero(c[10]),
    });
  });
  return filas;
}

// Cruza lo que sale de los bancos con lo pegado de la hoja, fila por fila
// (cada fila de la hoja se usa una sola vez: dos overnights iguales en dos
// cuentas, como las BCP soles de REVO, cuentan como dos).
function comparar(filasBanco, filasHoja) {
  const cargadas = new Set(filasBanco.map((f) => mayus(f.empresa)));
  const usadas = new Set();
  const resultado = new Map();
  const base = (f) => `${mayus(f.empresa)}|${mayus(f.banco)}|${f.moneda}|${Math.round(f.capital || 0)}`;
  const buscar = (f, condicion) => filasHoja.findIndex((h, i) =>
    !usadas.has(i) && base(h) === base(f) && condicion(h));

  const diferencias = (f, h) => {
    const d = [];
    if (h.desde !== f.desde) d.push(`DESDE en la hoja ${h.desde || "vacío"}`);
    if (h.hasta !== f.hasta) d.push(`HASTA en la hoja ${h.hasta}`);
    if (h.interes == null || Math.abs(h.interes - f.interes) > 0.011) {
      d.push(`interés en la hoja ${h.interes == null ? "vacío" : formatoMonto.format(h.interes)}`);
    }
    const tasa = f.tasa ? Number(f.tasa.replace("%", "")) : null;
    if (tasa != null && h.tasa != null && Math.abs(h.tasa - tasa) > 0.005) d.push(`tasa en la hoja ${h.tasa}%`);
    return d;
  };

  // 1) misma empresa, banco, moneda, capital y fechas; 2) misma una de las fechas.
  for (const pasada of [(f) => (h) => h.desde === f.desde && h.hasta === f.hasta,
                        (f) => (h) => h.hasta === f.hasta || (f.desde && h.desde === f.desde)]) {
    filasBanco.forEach((f, i) => {
      if (resultado.has(i)) return;
      const j = buscar(f, pasada(f));
      if (j < 0) return;
      usadas.add(j);
      const difs = diferencias(f, filasHoja[j]);
      resultado.set(i, { estado: difs.length ? "distinto" : "ok", linea: filasHoja[j].linea, difs });
    });
  }
  filasBanco.forEach((f, i) => { if (!resultado.has(i)) resultado.set(i, { estado: "falta" }); });

  const soloHoja = [], otrasEmpresas = [];
  filasHoja.forEach((h, i) => {
    if (usadas.has(i)) return;
    (cargadas.has(h.empresa) ? soloHoja : otrasEmpresas).push(h);
  });
  return { porFila: resultado, soloHoja, otrasEmpresas };
}

const ESTADO_HOJA = {
  ok: ["✅ En la hoja", "est-ok"],
  distinto: ["⚠️ No cuadra", "est-distinto"],
  falta: ["⏳ Falta en la hoja", "est-falta"],
};

function estadoAX(f) {
  const falta = [];
  if (f.desde && !f.cod_cargo) falta.push("cargo");
  if (!f.cod_abono) falta.push("abono");
  return falta.length ? `⏳ Falta ${falta.join(" y ")}` : "✅ Aplicado";
}

function mostrarRegistroMes() {
  if (!config) return;
  const periodo = periodoRegistro();
  mostrarEmpresasRegistro(periodo);
  const filas = filasDelMes(periodo);
  const caja = $("registro");
  caja.innerHTML = "";
  caja.hidden = false;
  const enBase = formatoRegistro() === "base";
  $("reg-formato").value = enBase ? "base" : "hoja";
  const valoresFila = enBase ? valoresBase : valoresRegistro;
  const tsv = (lista) => lista.map((f) => valoresFila(f).join("\t")).join("\n");

  // La base se copia entera (todos los meses y las dos personas): solo se
  // comparan las filas del mes que se está viendo.
  const textoHoja = localStorage.getItem(`${PREFIJO_HOJA}${periodo}`) || "";
  if (document.activeElement !== $("hoja-texto")) $("hoja-texto").value = textoHoja;
  const filasHoja = textoHoja
    ? parsearHoja(textoHoja).filter((h) => h.hasta.slice(3) === periodo) : [];
  const comp = filasHoja.length ? comparar(filas, filasHoja) : null;
  const enHoja = (f, i) => estaRegistrado(f) || (comp && comp.porFila.get(i).estado !== "falta");
  const destino = enBase ? "la base" : "la hoja";
  const soloProblemas = comp && $("solo-problemas").checked;

  const titulo = el("div", "titulo-codigos");
  titulo.appendChild(el("h2", "", `Registro de overnights · ${periodo}`));
  if (filas.length) {
    const descargar = el("button", "", "⬇ Descargar Excel");
    descargar.addEventListener("click", () => descargarExcel(filas, periodo));
    const pendientes = filas.filter((f, i) => !enHoja(f, i));
    const copiarPend = el("button", "mini", `Copiar los ${pendientes.length} que faltan en ${destino}`);
    copiarPend.disabled = !pendientes.length;
    copiarPend.title = "Pégalos en la primera fila vacía" + (enBase ? " de OVERNIGHTS, desde la columna A" : "");
    copiarPend.addEventListener("click", () => copiar(tsv(pendientes)));
    const copiarTodo = el("button", "mini", `Copiar todos (${filas.length})`);
    copiarTodo.addEventListener("click", () => copiar(tsv(filas)));
    titulo.append(descargar, copiarPend, copiarTodo);
  }
  caja.appendChild(titulo);
  if (!filas.length) {
    caja.appendChild(el("p", "vacio", "Aún no hay overnights guardados para este mes. Carga los Excel arriba."));
    return;
  }

  // Resumen: AX y hoja.
  const resumen = el("div", "resumen");
  const dato = (valor, texto, clase = "") => {
    const c = el("div", `dato ${clase}`);
    c.append(el("strong", "", String(valor)), el("span", "", texto));
    return c;
  };
  const sinAX = filas.filter((f) => estadoAX(f) !== "✅ Aplicado").length;
  resumen.append(dato(filas.length, "overnights en los bancos"),
    dato(sinAX, "sin aplicar del todo en AX", sinAX ? "alerta" : ""));
  if (comp) {
    const n = (e) => [...comp.porFila.values()].filter((r) => r.estado === e).length;
    resumen.append(dato(n("ok"), "ya en la hoja"),
      dato(n("falta"), "faltan en la hoja", n("falta") ? "alerta" : ""),
      dato(n("distinto"), "no cuadran con la hoja", n("distinto") ? "alerta" : ""),
      dato(comp.soloHoja.length, "solo en la hoja (no en bancos)", comp.soloHoja.length ? "alerta" : ""));
  }
  caja.appendChild(resumen);
  caja.appendChild(el("p", "sub",
    "Una fila por overnight cuyo abono (HASTA) cae en el mes, ya aplicado o no. AX: si el " +
    "cargo y el abono ya tienen código de lote en el Excel del banco. Hoja: lo que pegaste de " +
    (enBase
      ? "la base. Al copiar se pega en la primera fila vacía de OVERNIGHTS, desde la columna A; " +
        "las columnas grises no se tocan."
      : "tu hoja OVERNIGHT. El Excel descargado empieza en la columna B; al copiar se pega desde " +
        "DESDE hasta I. DÓLARES.")));

  const tabla = el("table", "lineas registro");
  const cab = tabla.createTHead().insertRow();
  const columnas = ["✓", "AX", ...(comp ? ["Hoja"] : []), ...COLUMNAS_REGISTRO, "TOTAL INT. USD", ""];
  for (const c of columnas) cab.appendChild(el("th", "", c));
  const cuerpo = tabla.createTBody();
  let anterior = null;
  filas.forEach((f, i) => {
    const res = comp ? comp.porFila.get(i) : null;
    const ax = estadoAX(f);
    if (soloProblemas && res.estado === "ok" && ax === "✅ Aplicado") return;
    const tr = cuerpo.insertRow();
    if (anterior !== null && anterior !== f.empresa) tr.classList.add("nueva-empresa");
    anterior = f.empresa;
    tr.classList.toggle("hecho", !!enHoja(f, i) && ax === "✅ Aplicado");
    const tdCheck = el("td");
    const check = el("input");
    check.type = "checkbox";
    check.title = "Marcar como registrado en la hoja OVERNIGHT";
    check.checked = !!enHoja(f, i);
    check.disabled = !!(res && res.estado !== "falta");
    check.addEventListener("change", () => {
      if (check.checked) localStorage.setItem(claveRegistro(f.clave_empresa, f), "1");
      else localStorage.removeItem(claveRegistro(f.clave_empresa, f));
      mostrarRegistroMes();
    });
    tdCheck.appendChild(check);
    tr.appendChild(tdCheck);
    const tdAX = el("td", `estado-fila ${ax.startsWith("✅") ? "ax-ok" : "ax-falta"}`, ax);
    tdAX.title = [f.cod_cargo && `Cargo: ${f.cod_cargo}`, f.cod_abono && `Abono: ${f.cod_abono}`]
      .filter(Boolean).join(" · ") || "Sin código de lote en el Excel";
    tr.appendChild(tdAX);
    if (comp) {
      const td = el("td", `estado-fila hoja-${res.estado}`, ESTADO_HOJA[res.estado][0]);
      if (res.linea) td.title = `Línea ${res.linea} de lo pegado`;
      tr.appendChild(td);
    }

    const valores = valoresRegistro(f);
    valores.forEach((v, k) => {
      const esNum = k >= 5 && k !== 7;
      const mostrar = esNum && v !== "" && k !== 8 ? formatoMonto.format(Number(v)) : v;
      const td = celdaCopiable(mostrar, v, esNum || k === 7 ? "num" : "");
      if (k === 4) td.title = `Pestaña: ${f.origen[f.origen.length - 1].hoja} · clic para copiar`;
      tr.appendChild(td);
    });
    tr.appendChild(el("td", "num", f.total_usd == null ? "" : formatoMonto.format(f.total_usd)));
    const accion = el("td", "accion");
    const boton = el("button", "mini", "fila");
    boton.title = enBase ? "Copiar la fila para la base (columnas A a I)" : "Copiar la fila (DESDE a I. DÓLARES)";
    boton.addEventListener("click", () => copiar(valoresFila(f).join("\t"), tr));
    accion.appendChild(boton);
    tr.appendChild(accion);

    const notas = [...f.avisos];
    if (res && res.difs && res.difs.length) notas.unshift(`No cuadra con la hoja: ${res.difs.join(", ")}`);
    if (notas.length) {
      const nota = cuerpo.insertRow();
      const td = el("td", "nota", `⚠ ${f.clave_empresa}: ` + notas.join(" · ") + "  (" +
        f.origen.map((o) => `${o.hoja} fila ${o.fila}`).join(", ") + ")");
      td.colSpan = columnas.length;
      nota.appendChild(td);
    }
  });
  const marco = el("div", "marco-tabla");
  marco.appendChild(tabla);
  caja.appendChild(marco);

  // Al revés: filas de la hoja que no aparecen en los bancos.
  if (comp && (comp.soloHoja.length || comp.otrasEmpresas.length)) {
    if (comp.soloHoja.length) {
      caja.appendChild(el("h3", "subtitulo", "En la hoja pero no en los bancos"));
      caja.appendChild(el("p", "sub",
        "Revisa si están duplicadas, con otro monto o empresa, o si el Excel del banco no las tiene."));
      const t = el("table", "lineas registro");
      const c = t.createTHead().insertRow();
      for (const x of ["Línea", "DESDE", "HASTA", "Empresa", "BANCO", "Moneda", "Capital", "TASA", "Interés"]) {
        c.appendChild(el("th", "", x));
      }
      const b = t.createTBody();
      for (const h of comp.soloHoja) {
        const tr = b.insertRow();
        tr.classList.add("est-distinto");
        for (const v of [h.linea, h.desde, h.hasta, h.empresa, h.banco, h.moneda]) tr.appendChild(el("td", "", String(v)));
        tr.appendChild(el("td", "num", formatoMonto.format(h.capital)));
        tr.appendChild(el("td", "num", h.tasa == null ? "" : `${h.tasa}%`));
        tr.appendChild(el("td", "num", h.interes == null ? "" : formatoMonto.format(h.interes)));
      }
      caja.appendChild(t);
    }
    if (comp.otrasEmpresas.length) {
      const nombres = [...new Set(comp.otrasEmpresas.map((h) => h.empresa))].join(", ");
      caja.appendChild(el("p", "sub",
        `${comp.otrasEmpresas.length} filas de la hoja son de empresas que no cargaste este mes (${nombres}); no se compararon.`));
    }
  }
}

$("hoja-comparar").addEventListener("click", () => {
  localStorage.setItem(`${PREFIJO_HOJA}${periodoRegistro()}`, $("hoja-texto").value);
  $("hoja-texto").blur();
  mostrarRegistroMes();
});
$("hoja-borrar").addEventListener("click", () => {
  localStorage.removeItem(`${PREFIJO_HOJA}${periodoRegistro()}`);
  $("hoja-texto").value = "";
  mostrarRegistroMes();
});
$("solo-problemas").addEventListener("change", mostrarRegistroMes);

function estadoRegistro(texto, error = false) {
  $("reg-estado").textContent = texto;
  $("reg-estado").classList.toggle("error", error);
}

$("reg-mes").addEventListener("change", mostrarRegistroMes);
$("reg-formato").addEventListener("change", () => {
  localStorage.setItem(CLAVE_FORMATO, $("reg-formato").value);
  mostrarRegistroMes();
});

$("reg-procesar").addEventListener("click", async () => {
  const archivos = [...$("reg-archivos").files];
  if (!archivos.length) { estadoRegistro("Primero elige uno o varios Excel.", true); return; }
  const [anio, mes] = $("reg-mes").value.split("-").map(Number);
  $("reg-procesar").disabled = true;
  const hechos = [], problemas = [];
  try {
    for (const archivo of archivos) {
      const empresa = empresaDeArchivo(archivo.name);
      if (!empresa) { problemas.push(`${archivo.name}: no reconocí la empresa por el nombre`); continue; }
      estadoRegistro(`Leyendo ${archivo.name} (${empresa})…`);
      await new Promise((r) => setTimeout(r, 30));
      try {
        const r = await procesarExcel(archivo, empresa, anio, mes);
        hechos.push(`${empresa} (${r.registro_overnight.length})`);
      } catch (err) {
        console.error(err);
        problemas.push(`${archivo.name}: ${err.message || err}`);
      }
      mostrarRegistroMes();
    }
  } finally {
    $("reg-procesar").disabled = false;
  }
  const texto = [hechos.length ? `Guardado: ${hechos.join(", ")}.` : "",
    problemas.length ? `Con problemas: ${problemas.join(" · ")}` : ""].filter(Boolean).join(" ");
  estadoRegistro(texto, problemas.length > 0 && !hechos.length);
});

// ---------------------------------------------------------------- filtros
let filtro = "todos";
const FILTROS = {
  todos: ["Todos", () => true],
  pendientes: ["Por aplicar", (r, a) => !estaAplicado(r.empresa, a)],
  avisos: ["Por revisar", (r, a) => a.avisos.length > 0 || a.lineas.some((l) => l.falta_cuenta)],
  aplicados: ["Aplicados", (r, a) => estaAplicado(r.empresa, a)],
};

function barraFiltros(resultado) {
  const barra = el("div", "filtros");
  for (const [clave, [nombre, pasa]] of Object.entries(FILTROS)) {
    const n = resultado.asientos.filter((a) => pasa(resultado, a)).length;
    const b = el("button", `filtro ${filtro === clave ? "activo" : ""}`, `${nombre} (${n})`);
    b.setAttribute("aria-pressed", filtro === clave);
    b.addEventListener("click", () => { filtro = clave; mostrar(resultado); });
    barra.appendChild(b);
  }
  return barra;
}

function mostrar(resultado) {
  const altura = window.scrollY; // al redibujar, la página no debe saltar
  reubicarCorregidas(resultado);
  actualizarResumen(resultado);
  mostrarSinReconocer(resultado);
  const cont = $("asientos");
  cont.innerHTML = "";
  for (const h of resultado.hojas_faltantes || []) {
    cont.appendChild(el("p", "aviso", `La hoja "${h}" está configurada pero no existe en este Excel.`));
  }
  if (!resultado.asientos.length) {
    cont.appendChild(el("p", "vacio", resultado.no_reconocidas.length
      ? "Todavía no hay asientos: clasifica las filas de arriba."
      : "No hay filas azules pendientes en este mes."));
  } else {
    const titulo = el("div", "titulo-asientos");
    titulo.append(el("h2", "", "Asientos"), barraFiltros(resultado));
    cont.appendChild(titulo);
    let vistos = 0;
    resultado.asientos.forEach((a, i) => {
      if (!FILTROS[filtro][1](resultado, a)) return;
      vistos++;
      cont.appendChild(tarjeta(resultado, a, i + 1));
    });
    if (!vistos) cont.appendChild(el("p", "vacio", "No hay asientos en este filtro."));
  }
  mostrarCodigos(resultado);
  window.scrollTo(0, altura);
}

iniciar().catch((err) => {
  console.error(err);
  estado(`No se pudo iniciar: ${err.message || err}`, true);
});
