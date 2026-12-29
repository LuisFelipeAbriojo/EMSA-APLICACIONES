// Actualizar bancos: cruza lo descargado del banco con los Excel de las
// empresas y deja listas, por cuenta, las filas que faltan pegar.
// Los archivos se leen en el navegador y no se guardan.

const CLAVE_ASIGNADAS = "bancos:hojas"; // cuentas que se ubicaron a mano
const leerAsignadas = () => JSON.parse(localStorage.getItem(CLAVE_ASIGNADAS) || "{}");
let bancosCargados = []; // {nombre, tipo, detalle}
let numeroArchivo = 0;
let bancosHechos = new Set();
// Glosas editadas y filas apagadas a mano, para no perderlas al sumar archivos.
let bancosEditados = new Map();
let modosBancos = new Map(); // cuenta -> "dia" o "nuevo" (solo BCP)
const claveMov = (c, m) => [c.clave, m.enHoja ? `hoja${m.fila}` : "", m.fecha, m.glosa, m.debe, m.haber, m.operacion].join("|");
function recordarMov(c, m, cambio) {
  Object.assign(m, cambio);
  bancosEditados.set(claveMov(c, m), { ...bancosEditados.get(claveMov(c, m)), ...cambio });
}

function estadoBancos(texto, error = false) {
  $("ban-estado").textContent = texto;
  $("ban-estado").classList.toggle("error", error);
}

function prepararBancos() {
  $("ban-archivos").disabled = false;
  estadoBancos("Listo. La app reconoce cada archivo sola y busca su hoja por el número de cuenta.");
}

$("ban-archivos").addEventListener("change", () => {
  cargarBancos([...$("ban-archivos").files]);
  $("ban-archivos").value = ""; // para poder volver a elegir el mismo archivo
});
for (const [evento, encima] of [["dragover", true], ["dragleave", false], ["drop", false]]) {
  $("ban-zona").addEventListener(evento, (e) => {
    if (!e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    $("ban-zona").classList.toggle("encima", encima);
    if (evento === "drop" && !$("ban-archivos").disabled) cargarBancos([...e.dataTransfer.files]);
  });
}
$("ban-limpiar").addEventListener("click", () => {
  pyodide.pyimport("aplicador.web").bancos_limpiar();
  bancosCargados = [];
  bancosHechos = new Set();
  bancosEditados = new Map();
  modosBancos = new Map();
  for (const id of ["ban-archivos-lista", "ban-resumen", "ban-cuentas"]) $(id).innerHTML = "";
  $("ban-resumen").hidden = $("ban-limpiar").hidden = true;
  prepararBancos();
});

async function cargarBancos(archivos) {
  if (!archivos.length) return;
  $("ban-archivos").disabled = true;
  const web = pyodide.pyimport("aplicador.web");
  const problemas = [];
  for (const archivo of archivos) {
    estadoBancos(`Leyendo ${archivo.name}…`);
    await new Promise((r) => setTimeout(r, 15));
    const empresa = empresaDeArchivo(archivo.name);
    const ruta = `/tmp/banco${numeroArchivo++}`;
    try {
      pyodide.FS.writeFile(ruta, new Uint8Array(await archivo.arrayBuffer()));
      const r = JSON.parse(web.bancos_agregar(ruta, archivo.name, empresa));
      if (r.tipo === "empresa") {
        bancosCargados = bancosCargados.filter((c) => c.empresa !== empresa);
        bancosCargados.push({ nombre: archivo.name, empresa });
      } else {
        pyodide.FS.unlink(ruta);
        if (r.tipo === "banco") bancosCargados.push({ nombre: archivo.name });
        else problemas.push(`${archivo.name}: no es un archivo del BCP ni del BBVA, y su nombre no empieza con una empresa`);
      }
    } catch (err) {
      console.error(err);
      problemas.push(`${archivo.name}: no se pudo leer`);
    }
  }
  $("ban-limpiar").hidden = false;
  mostrarCargados();
  estadoBancos("Comparando con las hojas…");
  await new Promise((r) => setTimeout(r, 15));
  try {
    compararBancos();
    const faltan = !bancosCargados.some((c) => c.empresa) ? "Ahora agrega los Excel de las empresas."
      : bancosCargados.every((c) => c.empresa) ? "Ahora agrega los archivos del banco." : "Comparación lista.";
    estadoBancos([faltan, ...problemas].join(" · "), problemas.length > 0);
  } catch (err) {
    console.error(err);
    estadoBancos(`Error al comparar: ${err.message || err}`, true);
  } finally {
    $("ban-archivos").disabled = false;
  }
}

function mostrarCargados() {
  const caja = $("ban-archivos-lista");
  caja.innerHTML = "";
  const nBanco = bancosCargados.filter((c) => !c.empresa).length;
  if (nBanco) {
    const chip = el("div", "empresa-reg cargada");
    chip.append(el("strong", "", `${nBanco}`), el("span", "", nBanco === 1 ? "archivo del banco" : "archivos del banco"));
    chip.title = bancosCargados.filter((c) => !c.empresa).map((c) => c.nombre).join("\n");
    caja.appendChild(chip);
  }
  for (const c of bancosCargados.filter((x) => x.empresa)) {
    const chip = el("div", "empresa-reg cargada");
    chip.append(el("strong", "", c.empresa), el("span", "", "hoja cargada"));
    chip.title = c.nombre;
    caja.appendChild(chip);
  }
}

function compararBancos() {
  const r = JSON.parse(pyodide.pyimport("aplicador.web")
    .bancos_comparar(JSON.stringify(config), JSON.stringify(leerAsignadas())));
  for (const c of r.cuentas) {
    for (const m of c.movs) {
      m.incluir = m.estado === "nuevo";
      m.texto = m.sugerida || m.glosa;
      Object.assign(m, bancosEditados.get(claveMov(c, m)));
    }
  }
  for (const c of r.cuentas) {
    if (!c.bloque) continue;
    c.modo = modosBancos.get(c.clave) || "dia";
    for (const f of c.bloque.filas) {
      Object.assign(f, { enHoja: true, incluir: true, texto: f.glosa });
      Object.assign(f, bancosEditados.get(claveMov(c, f)));
    }
  }
  mostrarBancos(r.cuentas);
}

// -------------------------------------------------- orden del día (BCP)
// Primero los abonos y luego los cargos, de mayor a menor, por día. Los cargos
// que ya estaban conservan su orden y los nuevos se acomodan entre ellos. En
// "solo lo nuevo" no se mueve nada de la hoja.
const claveDia = (m) => m.fecha.split("/").reverse().join("");
function ordenarDia(c) {
  const nuevos = c.movs.filter(esDeLaTabla);
  if (!c.bloque) return nuevos;
  const importe = (m) => (m.debe > 0 ? m.debe : m.haber);
  const va = (x, y) => claveDia(x).localeCompare(claveDia(y))
    || (y.debe > 0) - (x.debe > 0) || importe(y) - importe(x);
  let lista = [...c.bloque.filas];
  if (c.modo === "dia") {
    // Los abonos quedan estrictamente ordenados; sort es estable.
    lista.sort((x, y) => claveDia(x).localeCompare(claveDia(y)) || (y.debe > 0) - (x.debe > 0)
      || (x.debe > 0 ? importe(y) - importe(x) : 0));
  }
  for (const m of [...nuevos].sort(va)) {
    let i = lista.findIndex((x) => va(m, x) < 0);
    if (i < 0) i = lista.length;
    lista.splice(i, 0, m);
  }
  return lista;
}
// Lo que se pega: el día entero, o solo lo nuevo.
const paraPegar = (c) => ordenarDia(c).filter((m) => m.incluir && (c.modo === "dia" || !m.enHoja));

// ------------------------------------------------------------------ cuentas
const letraColumna = (i) => (i >= 26 ? String.fromCharCode(64 + Math.floor(i / 26)) : "") + String.fromCharCode(65 + (i % 26));
const redondear = (n) => Math.round(n * 100) / 100;
const elegidos = (c) => c.movs.filter((m) => m.incluir);
const neto = (m) => m.debe - m.haber;
const suma = (lista) => lista.reduce((s, x) => s + x, 0);
// Contra el saldo contable: los observados cuentan, aunque en la hoja no sumen.
const diferenciaActual = (c) => (c.saldo_banco == null || c.saldo_hoja == null || (c.posterior && !elegidos(c).length) ? null
  : redondear(c.saldo_banco - c.saldo_hoja - c.ajuste - suma(elegidos(c).map(neto))));
// Pagos O/B que ya están en la hoja y hay que cambiar: liberar o neutralizar.
const porCambiar = (c) => c.movs.filter((m) => m.estado === "ya" && m.libre && m.observado !== m.neutra);
// Lo que mostrará la hoja al terminar todos los pasos.
const saldoFinal = (c) => redondear(c.saldo_hoja
  + suma(elegidos(c).filter((m) => !m.observado).map(neto))
  + suma(porCambiar(c).map((m) => (m.observado ? -neto(m) : neto(m))))
  + suma(c.observados_viejos.filter((f) => f.rechazado).map((f) => f.debe)));
const observadosDe = (c) => c.movs.filter((m) => m.libre && m.observado && (m.incluir || m.estado === "ya"));
const totalObservado = (c) => redondear(suma(observadosDe(c).map(neto)) + suma(c.observados_viejos.filter((f) => !f.rechazado).map((f) => f.debe)));
const cuadra = (c) => { const d = diferenciaActual(c); return d != null && Math.abs(d) <= 0.04; };

function situacion(c) {
  if (c.estado === "sin_hoja") return ["sin", "Sin hoja"];
  if (c.estado === "sin_linea") return ["mal", "Sin línea roja"];
  const n = elegidos(c).length;
  if (c.posterior && !n) return ["bien", "Ya estaba todo"];
  const d = diferenciaActual(c);
  if (d == null) return ["mal", "Sin saldo para comparar"];
  if (!cuadra(c)) return ["mal", `No cuadra por ${formatoMonto.format(d)}`];
  if (!n && porCambiar(c).length) return ["sin", "Observados por actualizar"];
  return ["bien", n ? "Cuadra con el banco" : "Al día"];
}

function mostrarBancos(cuentas) {
  const pintarResumen = () => {
    const caja = $("ban-resumen");
    caja.innerHTML = "";
    caja.hidden = !cuentas.length;
    const dato = (v, t, clase = "") => {
      const d = el("div", `dato ${clase}`);
      d.append(el("strong", "", String(v)), el("span", "", t));
      caja.appendChild(d);
    };
    const conNuevos = cuentas.filter((c) => elegidos(c).length);
    const mal = cuentas.filter((c) => situacion(c)[0] !== "bien").length;
    dato(cuentas.length, "cuentas leídas");
    dato(conNuevos.reduce((s, c) => s + elegidos(c).length, 0), "movimientos por pegar");
    dato(`${conNuevos.filter((c) => bancosHechos.has(c.clave)).length} de ${conNuevos.length}`, "cuentas con novedades hechas");
    dato(mal, "cuentas por revisar", mal ? "alerta" : "");
  };
  const caja = $("ban-cuentas");
  caja.innerHTML = "";
  const alDia = cuentas.filter((c) => situacion(c)[0] === "bien" && !elegidos(c).length
    && !c.movs.some((m) => m.libre && m.observado));
  for (const c of cuentas) if (!alDia.includes(c)) caja.appendChild(tarjetaCuenta(c, pintarResumen));
  if (alDia.length) {
    const det = el("details", "panel-hoja sin-nuevos");
    det.appendChild(el("summary", "", `Cuentas sin nada nuevo (${alDia.length})`));
    for (const c of alDia) {
      if (c.bloque) { det.appendChild(tarjetaCuenta(c, pintarResumen)); continue; }
      det.appendChild(el("p", "sub", `${c.empresa} · ${c.hoja}: ${situacion(c)[1].toLowerCase()}`
        + (c.posterior ? `. El archivo es más antiguo que la hoja, que llega al ${c.posterior}.` : "")));
    }
    caja.appendChild(det);
  }
  pintarResumen();
}

function tarjetaCuenta(c, alCambiar) {
  const art = el("article", "asiento cuenta");
  const cab = el("div", "cabecera");
  const cuerpo = el("div", "cuerpo");
  art.append(cab, cuerpo);

  if (c.estado === "sin_hoja") {
    cab.append(el("strong", "", `${c.banco} ${c.moneda === "USD" ? "dólares" : "soles"} …${c.terminacion}`),
      el("span", "sub", c.empresa_banco), el("span", "situacion sin", "Sin hoja"));
    cuerpo.appendChild(ubicarCuenta(c));
    return art;
  }

  const titulo = el("strong", "titulo-cuenta", `${c.empresa} · ${c.hoja}`);
  const chip = el("span", "situacion");
  const cuantos = el("span", "sub");
  const hecho = el("label", "check marca");
  const check = el("input");
  check.type = "checkbox";
  check.checked = bancosHechos.has(c.clave);
  hecho.append(check, " Hecho");
  cab.append(titulo, chip, cuantos, hecho);
  const plegar = () => {
    art.classList.toggle("hecho", check.checked);
    art.classList.toggle("plegado", check.checked);
  };
  check.addEventListener("change", () => {
    if (check.checked) bancosHechos.add(c.clave); else bancosHechos.delete(c.clave);
    plegar();
    alCambiar();
  });
  plegar();

  if (c.estado === "sin_linea") {
    chip.textContent = "Sin línea roja";
    chip.className = "situacion mal";
    cuerpo.appendChild(el("p", "aviso", "No encontré en esta hoja los encabezados o la línea roja que separa lo real de lo pendiente, así que no sé dónde van los movimientos."));
    return art;
  }

  const pasos = el("div");
  const saldos = el("div");
  const refrescar = () => {
    saldos.replaceChildren(cuadroSaldos(c, refrescar));
    const [clase, texto] = situacion(c);
    chip.className = `situacion ${clase}`;
    chip.textContent = texto;
    const n = elegidos(c).length;
    cuantos.textContent = `${n} ${n === 1 ? "movimiento nuevo" : "movimientos nuevos"}`;
    pasos.innerHTML = "";
    pasos.appendChild(pasosCuenta(c));
    alCambiar();
  };
  cuerpo.appendChild(saldos);
  if (c.movs.some(esDeLaTabla)) {
    cuerpo.appendChild(el("p", "sub ayuda-tabla",
      "Selecciona con el mouse como en Excel y copia con Ctrl+C. Doble clic en una glosa para cambiarla."));
  }
  const zonaTabla = el("div");
  const pintarTabla = () => zonaTabla.replaceChildren(tablaCuenta(c, refrescar));
  if (c.bloque) cuerpo.appendChild(elegirModo(c, () => { pintarTabla(); refrescar(); }));
  else if (c.banco === "BCP" && c.bloque === null && !c.posterior && elegidos(c).length) {
    cuerpo.appendChild(el("p", "aviso", "En medio de este día hay una fila que no es un movimiento, así que no armé "
      + "el día completo para no borrarla. Abajo está solo lo nuevo, para pegar al final."));
  }
  pintarTabla();
  cuerpo.append(zonaTabla, pasos);

  const ya = c.movs.filter((m) => m.estado === "ya" && !m.dudoso);
  if (ya.length || c.sin_banco.length) {
    const det = el("details", "borradas");
    det.appendChild(el("summary", "", `Ya estaban en la hoja (${ya.length})`
      + (c.sin_banco.length ? ` · En la hoja pero no en el archivo del banco (${c.sin_banco.length})` : "")));
    for (const m of ya) {
      det.appendChild(el("p", "sub", `Fila ${m.fila} · ${m.fecha} · ${m.concepto_hoja || m.glosa} · ${formatoMonto.format(m.debe || m.haber)}`
        + (m.fecha_hoja && !m.libre ? ` · en la hoja está con fecha ${m.fecha_hoja}` : "")));
    }
    if (c.sin_banco.length) det.appendChild(el("h3", "subtitulo", "En la hoja pero no en el archivo del banco"));
    for (const f of c.sin_banco) {
      det.appendChild(el("p", "sub", `Fila ${f.fila} · ${f.fecha} · ${f.concepto} · ${formatoMonto.format(f.debe || f.haber)}`));
    }
    cuerpo.appendChild(det);
  }
  refrescar();
  return art;
}

// Saldos del banco y el que debe quedar en la hoja, siempre a la vista.
function cuadroSaldos(c, alCambiar) {
  const caja = el("div");
  const fila = el("div", "saldos");
  const dato = (nombre, valor, clase = "") => {
    const d = el("div", clase);
    d.append(el("span", "", nombre), el("strong", "", valor == null ? "—" : formatoMonto.format(valor)));
    fila.appendChild(d);
  };
  const observado = totalObservado(c);
  dato(c.banco === "BBVA" ? "Saldo contable del banco" : "Saldo del banco", c.saldo_banco);
  if (observado) dato("Observado (O/B), no disponible", -observado, "observado");
  if (c.disponible != null) dato("Disponible según el banco", c.disponible);
  dato("La hoja tiene ahora", c.saldo_hoja);
  if (c.saldo_hoja != null) dato("La hoja quedará en", saldoFinal(c), cuadra(c) ? "final" : "final mal");
  caja.appendChild(fila);
  if (c.disponible != null && c.saldo_banco != null) {
    const otro = redondear(c.saldo_banco - c.disponible - observado);
    if (otro > 1) {
      caja.appendChild(el("p", "nota-saldo", `El banco retiene ${formatoMonto.format(otro)} más que los O/B de este archivo. `
        + "Tenlo en cuenta antes de hacer un BCR."));
    }
  }

  const obs = c.movs.filter((m) => m.libre && (m.observado || m.neutra || m.estado === "nuevo" || m.dudoso));
  if (obs.length || c.observados_viejos.length) {
    const panel = el("div", "observados");
    panel.appendChild(el("h3", "", "Pagos observados (O/B)"));
    for (const m of obs) {
      const linea = el("div", "linea-alerta");
      const que = m.observado
        ? `no disponible hasta el ${m.libre}${m.nota ? `. ${m.nota}` : ""}`
        : m.rechazado ? `rechazado, el banco lo devolvió el ${m.rechazado}` : `ya disponible${m.nota ? `. ${m.nota}` : ""}`;
      const texto = el("p", "", `${m.fecha} · ${m.texto} · ${formatoMonto.format(m.debe)}${m.estado === "ya" && m.fila ? ` · fila ${m.fila}` : ""}: ${que}`);
      const acciones = el("span", "acciones-pie");
      if (m.observado) {
        const cuando = el("input");
        cuando.type = "date";
        cuando.value = m.libre.split("/").reverse().join("-");
        cuando.setAttribute("aria-label", "Fecha en que estará disponible");
        cuando.addEventListener("change", () => {
          if (!cuando.value) return;
          recordarMov(c, m, { libre: cuando.value.split("-").reverse().join("/") });
          alCambiar();
        });
        acciones.appendChild(cuando);
      }
      const b = el("button", "mini", m.observado ? "Ya no está observado" : "Sigue observado");
      b.addEventListener("click", () => {
        recordarMov(c, m, { observado: !m.observado, nota: "", rechazado: null });
        caja.closest(".cuenta").querySelector(".tabla-banco")?.dispatchEvent(new Event("repintar"));
        alCambiar();
      });
      acciones.appendChild(b);
      linea.append(texto, acciones);
      panel.appendChild(linea);
    }
    for (const f of c.observados_viejos) {
      panel.appendChild(el("p", "", `Fila ${f.fila} · ${f.fecha} · ${f.concepto} · ${formatoMonto.format(f.debe)}: ${f.rechazado
        ? "rechazado, el banco lo devolvió con un cargo." : "sigue anotado como "
          + "observado, pero ya no sale en este archivo. Si se liberó, borra su HABER para que sume."}`));
    }
    caja.appendChild(panel);
  }
  return caja;
}

function elegirModo(c, alCambiar) {
  const barra = el("div", "filtros modos");
  const opciones = { dia: "Día completo, para pegar encima", nuevo: "Solo lo nuevo, para insertar" };
  for (const [modo, nombre] of Object.entries(opciones)) {
    const b = el("button", "filtro", nombre);
    b.dataset.modo = modo;
    b.addEventListener("click", () => {
      c.modo = modo;
      modosBancos.set(c.clave, modo);
      pintar();
      alCambiar();
    });
    barra.appendChild(b);
  }
  const pintar = () => barra.querySelectorAll("button").forEach((b) => {
    b.classList.toggle("activo", b.dataset.modo === c.modo);
    b.setAttribute("aria-pressed", b.dataset.modo === c.modo);
  });
  pintar();
  return barra;
}

// ------------------------------------------------- tabla estilo Excel
const esDeLaTabla = (m) => m.estado === "nuevo" || m.dudoso;
const COLUMNAS_BANCO = ["FECHA", "CONCEPTO", "DEBE", "HABER", "OPERACION"];
let seleccion = null; // { soltar(): borra la selección de la tabla donde está }

function tablaCuenta(c, alCambiar) {
  const movs = ordenarDia(c);
  if (!movs.length) return el("p", "vacio", "No hay movimientos nuevos en este archivo.");
  const marco = el("div", "marco-tabla");
  const tabla = el("table", "lineas tabla-banco");
  tabla.tabIndex = 0;
  tabla.setAttribute("aria-label", `Movimientos de ${c.empresa} ${c.hoja}`);
  const cab = tabla.createTHead().insertRow();
  for (const t of ["", "Fecha", "Glosa para la hoja", "Entra (DEBE)", "Sale (HABER)", "N° op.", ""]) cab.appendChild(el("th", "", t));
  const cuerpo = tabla.createTBody();
  let ancla = null, punta = null; // esquinas de la selección: [fila, columna]
  let arrastrando = false, porFilas = false;

  // --- selección
  const rango = () => ancla && {
    f0: Math.min(ancla[0], punta[0]), f1: Math.max(ancla[0], punta[0]),
    c0: Math.min(ancla[1], punta[1]), c1: Math.max(ancla[1], punta[1]),
  };
  const pintarSeleccion = () => {
    const s = rango();
    [...cuerpo.rows].forEach((tr, f) => {
      const enFila = s && f >= s.f0 && f <= s.f1;
      tr.cells[0].classList.toggle("sel-fila", !!enFila);
      for (let k = 0; k < COLUMNAS_BANCO.length; k++) {
        tr.cells[k + 1].classList.toggle("sel", !!enFila && k >= s.c0 && k <= s.c1);
      }
    });
  };
  const soltar = () => { ancla = punta = null; pintarSeleccion(); };
  const mia = { soltar };
  const seleccionar = (desde, hasta) => {
    if (seleccion && seleccion !== mia) seleccion.soltar();
    seleccion = mia;
    ancla = desde;
    punta = hasta;
    pintarSeleccion();
  };
  const ultimaCol = COLUMNAS_BANCO.length - 1;
  const lugar = (nodo) => {
    const td = nodo.closest?.("tbody td");
    if (!td || !tabla.contains(td)) return null;
    return [td.parentNode.sectionRowIndex, td.cellIndex - 1];
  };
  tabla.addEventListener("mousedown", (e) => {
    if (e.button !== 0 || e.target.closest("button, input")) return;
    const l = lugar(e.target);
    if (!l || l[1] > ultimaCol) return;
    e.preventDefault(); // sin la selección de texto del navegador
    tabla.focus({ preventScroll: true });
    porFilas = l[1] < 0; // desde el número de fila se toman filas enteras
    const inicio = e.shiftKey && ancla ? ancla : [l[0], porFilas ? 0 : l[1]];
    seleccionar(inicio, [l[0], porFilas ? ultimaCol : l[1]]);
    arrastrando = true;
    document.addEventListener("mouseup", () => { arrastrando = false; }, { once: true });
  });
  tabla.addEventListener("mouseover", (e) => {
    if (!arrastrando) return;
    const l = lugar(e.target);
    if (l) seleccionar(ancla, [l[0], porFilas ? ultimaCol : Math.min(ultimaCol, Math.max(0, l[1]))]);
  });

  // --- copiar lo seleccionado, con las glosas ya cambiadas
  tabla.addEventListener("copy", (e) => {
    const s = rango();
    if (!s || e.target.closest("input")) return;
    e.preventDefault();
    const marcadas = movs.slice(s.f0, s.f1 + 1);
    const pegables = paraPegar(c);
    const encendidas = marcadas.filter((m) => pegables.includes(m));
    const lista = encendidas.length ? encendidas : marcadas;
    let columnas = COLUMNAS_BANCO.slice(s.c0, s.c1 + 1);
    // Entre HABER y el N° de operación está el SALDO: juntos lo pisarían.
    const sinOperacion = columnas.length > 1 && columnas.includes("OPERACION") && !operacionEnMedio(c);
    if (sinOperacion) columnas = columnas.filter((x) => x !== "OPERACION");
    // Desde la fecha hasta HABER, va también cuándo se liberan los observados.
    if (columnas.length === 4 && columnasBase(c, lista)[0] === "CHEQUE") columnas = ["CHEQUE", ...columnas];
    e.clipboardData.setData("text/plain", filasParaPegar(c, lista, columnas));
    const desdeInicio = lista[0] === pegables[0] && (c.bloque || !c.posterior) && c.modo !== "nuevo";
    const avisos = [`Copiado: ${lista.length} ${lista.length === 1 ? "fila" : "filas"}`
      + (desdeInicio ? `, pega en ${letraColumna(columnaInicial(c, columnas))}${c.bloque ? c.bloque.inicio : c.ultima_fila + 1}` : "")];
    if (lista.length < marcadas.length) avisos.push(c.modo === "nuevo" ? "lo que ya está en la hoja no se copió" : "las quitadas no se copiaron");
    if (sinOperacion) avisos.push("el N° op. se copia aparte para no pisar el SALDO");
    avisar(`${avisos.join(" · ")}.`);
  });

  // --- teclado
  tabla.addEventListener("keydown", (e) => {
    if (e.target.closest("input, button")) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a") {
      e.preventDefault();
      seleccionar([0, 0], [movs.length - 1, ultimaCol]);
      return;
    }
    const mover = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (mover) {
      e.preventDefault();
      const base = punta || [0, 0];
      const a = punta ? [Math.min(movs.length - 1, Math.max(0, base[0] + mover[0])),
        Math.min(ultimaCol, Math.max(0, base[1] + mover[1]))] : base;
      seleccionar(e.shiftKey && ancla ? ancla : a, a);
      cuerpo.rows[a[0]].scrollIntoView({ block: "nearest" });
    } else if (e.key === "Escape") soltar();
    else if ((e.key === "F2" || e.key === "Enter") && punta) { e.preventDefault(); editar(punta[0]); }
    else if (e.key === "Delete" && ancla) {
      e.preventDefault();
      const s = rango();
      const lista = movs.slice(s.f0, s.f1 + 1).filter((m) => !m.enHoja);
      const incluir = !lista.some((m) => m.incluir);
      for (const m of lista) recordarMov(c, m, { incluir });
      pintarFilas();
      alCambiar();
    }
  });

  // --- edición de la glosa
  const editar = (f) => {
    const m = movs[f], celda = cuerpo.rows[f].querySelector(".texto-glosa");
    const entrada = el("input", "glosa-editable");
    entrada.type = "text";
    entrada.value = m.texto;
    entrada.setAttribute("aria-label", "Glosa para la hoja");
    let listo = false;
    const cerrar = (guardar) => {
      if (listo) return;
      listo = true;
      if (guardar && entrada.value.trim()) recordarMov(c, m, { texto: entrada.value.trim() });
      entrada.replaceWith(celda);
      celda.textContent = m.texto;
    };
    entrada.addEventListener("blur", () => cerrar(true));
    entrada.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      cerrar(e.key === "Enter");
      tabla.focus({ preventScroll: true });
    });
    celda.replaceWith(entrada);
    entrada.focus();
    entrada.select();
  };
  tabla.addEventListener("dblclick", (e) => {
    const l = lugar(e.target);
    if (l && l[1] === COLUMNAS_BANCO.indexOf("CONCEPTO") && !e.target.closest("button, input")) editar(l[0]);
  });

  const pintarFilas = () => movs.forEach((m, f) => {
    const tr = cuerpo.rows[f];
    const haber = haberHoja(m);
    tr.cells[4].textContent = haber ? formatoMonto.format(haber) : "";
    for (const k of [3, 4]) tr.cells[k].classList.toggle("obs", !!m.observado);
    tr.classList.toggle("fuera", !m.incluir);
    const boton = tr.querySelector(".apagar");
    if (boton) boton.textContent = m.incluir ? "Quitar" : "Incluir";
  });
  movs.forEach((m, f) => {
    const tr = cuerpo.insertRow();
    const numero = el("td", "num-fila", `${f + 1}`);
    numero.title = "Seleccionar la fila entera";
    const tdGlosa = el("td", "glosa");
    const texto = el("span", "texto-glosa", m.texto);
    tdGlosa.appendChild(texto);
    if (m.sugerida) {
      const nota = el("div", "detalle", `Banco: ${m.glosa} · ${m.por === "pendiente"
        ? `estaba pendiente en la fila ${m.pendiente.fila}` : "parece un traspaso entre tus cuentas"} `);
      const volver = el("button", "mini", "Usar la del banco");
      volver.addEventListener("click", () => {
        recordarMov(c, m, { texto: m.glosa });
        texto.textContent = m.texto;
      });
      nota.appendChild(volver);
      tdGlosa.appendChild(nota);
    }
    if (m.dudoso) {
      tdGlosa.appendChild(el("div", "nota", !m.fila
        ? "El saldo solo cuadra sin este movimiento: puede que ya esté sumado en otra fila. Revísalo."
        : m.estado === "ya"
          ? `Parece la misma operación que la fila ${m.fila}, del ${m.fecha_hoja}: ${m.concepto_hoja}. Si es otra, pulsa Incluir.`
          : `Se parece a la fila ${m.fila}, del ${m.fecha_hoja}: ${m.concepto_hoja}. La puse como nueva; si es la misma, pulsa Quitar.`));
    }
    const iguales = movs.filter((x) => x.fecha === m.fecha && x.debe === m.debe && x.haber === m.haber
      && mayus(x.glosa) === mayus(m.glosa)).length;
    if (iguales > 1) {
      tdGlosa.appendChild(el("div", "detalle", `Hay ${iguales} iguales este día: son operaciones distintas${m.operacion ? ` (esta es la ${m.operacion})` : ""}.`));
    }
    const accion = el("td", "accion");
    if (m.enHoja) {
      tr.classList.add("en-hoja");
      accion.appendChild(el("span", "detalle", `ya está · fila ${m.fila}`));
    } else {
      const apagar = el("button", "mini apagar");
      apagar.title = "Una fila quitada no se copia ni cuenta para el saldo";
      apagar.addEventListener("click", () => {
        recordarMov(c, m, { incluir: !m.incluir });
        pintarFilas();
        alCambiar();
      });
      accion.appendChild(apagar);
    }
    tr.append(numero, el("td", "", m.fecha), tdGlosa,
      el("td", "num", m.debe ? formatoMonto.format(m.debe) : ""),
      el("td", "num", m.haber ? formatoMonto.format(m.haber) : ""), el("td", "", m.operacion), accion);
  });
  pintarFilas();
  tabla.addEventListener("repintar", pintarFilas);
  marco.appendChild(tabla);
  return marco;
}

// Un texto que empieza con estos signos se pegaría como fórmula.
const celdaSegura = (t) => { const x = String(t).replace(/\s+/g, " ").trim(); return /^[=+@-]/.test(x) ? `'${x}` : x; };

// Un observado lleva en HABER lo mismo que en DEBE, para que no sume.
const haberHoja = (m) => (m.observado ? m.debe : m.haber);
// Columnas que se pegan. La de cheques lleva la fecha en que se libera un O/B.
const columnasBase = (c, lista) => [
  ...(c.col_ch != null && lista.some((m) => m.observado && !m.enHoja) ? ["CHEQUE"] : []),
  "FECHA", "CONCEPTO", "DEBE", "HABER", ...(operacionEnMedio(c) ? ["OPERACION"] : [])];
const operacionEnMedio = (c) => c.col_op != null
  && c.col_op < Math.max(c.columnas.HABER, c.columnas.DEBE);
const columnaHoja = (c, nombre) => ({ OPERACION: c.col_op, CHEQUE: c.col_ch }[nombre] ?? c.columnas[nombre]);
const columnaInicial = (c, columnas) => Math.min(...columnas.map((x) => columnaHoja(c, x) ?? Infinity));

// Filas separadas por tabulaciones, con las columnas en el orden de la hoja
// (y vacías las que la hoja tenga en medio).
function filasParaPegar(c, lista = paraPegar(c), pedidas = null) {
  const columnas = pedidas || columnasBase(c, lista);
  const valor = {
    FECHA: (m) => m.fecha, CONCEPTO: (m) => celdaSegura(m.texto), OPERACION: (m) => m.operacion,
    DEBE: (m) => (m.debe ? m.debe.toFixed(2) : ""), HABER: (m) => (haberHoja(m) ? haberHoja(m).toFixed(2) : ""),
    CHEQUE: (m) => (m.observado ? m.libre : ""),
  };
  if (columnas.length === 1) return lista.map(valor[columnas[0]]).join("\n");
  const lugares = columnas.map((x) => columnaHoja(c, x));
  const ini = Math.min(...lugares), fin = Math.max(...lugares);
  return lista.map((m) => {
    const fila = Array(fin - ini + 1).fill("");
    // Lo que la fila ya tenía en las columnas de en medio se conserva.
    for (const [k, v] of Object.entries(m.otras || {})) if (k > ini && k < fin) fila[k - ini] = v;
    columnas.forEach((x, k) => { fila[lugares[k] - ini] = valor[x](m); });
    return fila.join("\t");
  }).join("\n");
}

function pasosCuenta(c) {
  const caja = el("div", "pasos");
  const lista = elegidos(c);
  if (!cuadra(c) && diferenciaActual(c) != null) {
    const falta = diferenciaActual(c);
    caja.appendChild(el("p", "aviso", `${falta > 0 ? "Faltan" : "Sobran"} ${formatoMonto.format(Math.abs(falta))} para llegar al saldo del banco. `
      + (!c.empalma && c.movs.length
        ? "Ningún movimiento del archivo está en la hoja, así que puede haber otros antes que no llegaron: descarga también la segunda página"
          + " o el histórico."
        : "Puede que la hoja descargada no sea la última, o que haya un movimiento de más, de menos o con otro monto.")
      + " Revísalo antes de pegar."));
  }
  if (!lista.length && !(c.bloque && c.modo === "dia")) {
    if (porCambiar(c).length) {
      const [ol, paso] = listaDePasos();
      pasosObservados(c, paso, 0);
      pasosFinales(c, paso, 0);
      caja.appendChild(ol);
    }
    return caja;
  }
  if (c.posterior && !c.bloque) { caja.append(...pasosEnMedio(c)); return caja; }
  if (c.modo === "nuevo") { caja.append(...pasosInsertar(c)); return caja; }
  if (c.bloque) { caja.append(...pasosDia(c)); return caja; }
  // Se deja al menos una fila vacía encima de la línea roja.
  const insertar = Math.max(0, lista.length - c.libres + 1);
  const ini = columnaInicial(c, columnasBase(c, lista));
  const primera = c.ultima_fila + 1;
  const [ol, paso] = listaDePasos();
  if (insertar) {
    const filas = `${insertar} ${insertar === 1 ? "fila" : "filas"}`;
    paso(c.libres > 0
      ? `En la hoja ${c.hoja}, inserta ${filas} encima de la fila ${c.linea} (la de la línea roja).`
      : `En la hoja ${c.hoja}, inserta ${filas} debajo de la fila ${c.linea} y baja la línea roja hasta la última.`);
  }
  const copiarFilas = el("button", "copiar-filas", `Copiar ${lista.length === 1 ? "la fila" : `las ${lista.length} filas`}`);
  copiarFilas.addEventListener("click", async () => {
    await copiar(filasParaPegar(c));
    avisar(`Copiado: pega en ${letraColumna(ini)}${primera}.`);
  });
  paso(`Pega en la celda ${letraColumna(ini)}${primera} de la hoja ${c.hoja}.`, copiarFilas);
  pasoOperacion(c, paso, lista, primera);
  if (insertar) paso(`Arrastra la fórmula del SALDO desde la fila ${c.ultima_fila} hasta la ${c.linea + insertar}.`);
  if (lista.some((m) => m.observado)) paso("Los O/B van con el mismo monto en DEBE y HABER para que no sumen. Píntalos como siempre para ubicarlos.");
  pasosObservados(c, paso, 0);
  pasosFinales(c, paso, insertar);
  caja.append(ol, avisoFilas(`la fila ${primera} esté vacía`));
  return caja;
}

function listaDePasos() {
  const ol = el("ol");
  return [ol, (texto, ...extra) => { const li = el("li", "", `${texto} `); li.append(...extra); ol.appendChild(li); }];
}

const cuantasFilas = (n) => `${n} ${n === 1 ? "fila" : "filas"}`;

function pasoOperacion(c, paso, lista, primera) {
  if (c.col_op == null || operacionEnMedio(c)) return;
  const copiarOp = el("button", "mini", "Copiar N° de operación");
  copiarOp.addEventListener("click", () => copiar(lista.map((m) => m.operacion).join("\n")));
  // Si lo que ya estaba tiene números, hay que pegarlos para que no se desfasen.
  const obligatorio = lista.some((m) => m.enHoja && m.operacion);
  paso(`${obligatorio ? "Los" : "Opcional: los"} números de operación van en ${letraColumna(c.col_op)}${primera}.`, copiarOp);
}

const avisoFilas = (comprobar) => el("p", "sub",
  `Si alguien editó la hoja después de que la descargaste, los números de fila pueden haber cambiado: antes de pegar, mira que ${comprobar}.`);

// BCP, día completo: se pega encima de lo que ya había de ese día.
function pasosDia(c) {
  const lista = paraPegar(c);
  const { inicio, ultima, filas } = c.bloque;
  const [ol, paso] = listaDePasos();
  if (!elegidos(c).length) paso("Este día ya está completo en la hoja. Si quieres dejarlo ordenado, sigue estos pasos.");
  const insertar = Math.max(0, lista.length + 1 - (c.linea - inicio + 1));
  if (insertar) {
    paso(c.linea > ultima
      ? `En la hoja ${c.hoja}, inserta ${cuantasFilas(insertar)} encima de la fila ${c.linea} (la de la línea roja).`
      : `En la hoja ${c.hoja}, inserta ${cuantasFilas(insertar)} debajo de la fila ${c.linea} y baja la línea roja hasta la última.`);
  }
  const ini = letraColumna(columnaInicial(c, ["FECHA", "CONCEPTO", "DEBE", "HABER"]));
  const copiarTodo = el("button", "copiar-filas", `Copiar ${lista.length === 1 ? "la fila" : `las ${lista.length} filas`}`);
  copiarTodo.addEventListener("click", async () => {
    // Si había filas vacías en medio, se limpia lo que quedaría de más abajo.
    const vacias = Math.max(0, ultima - inicio + 1 - lista.length);
    const ancho = filasParaPegar(c).split("\n")[0].split("\t").length;
    await copiar(filasParaPegar(c) + `\n${"\t".repeat(ancho - 1)}`.repeat(vacias));
    avisar(`Copiado: pega en ${ini}${inicio}.`);
  });
  paso(`Pega en la celda ${ini}${inicio} de la hoja ${c.hoja}${filas.length
    ? (filas.length === 1 ? ", encima de la fila que ya estaba" : `, encima de las ${filas.length} filas que ya estaban (${filas[0].fila} a ${ultima})`) : ""}.`, copiarTodo);
  pasoOperacion(c, paso, lista, inicio);
  const ini0 = columnaInicial(c, ["FECHA", "CONCEPTO", "DEBE", "HABER"]);
  const fin0 = Math.max(c.columnas.DEBE, c.columnas.HABER);
  const movidas = lista.map((m, i) => ({ m, a: inicio + i })).filter(({ m, a }) => m.enHoja && m.fila !== a);
  const conMarca = movidas.map(({ m, a }) => {
    const fuera = Object.entries(m.otras).filter(([k]) => k < ini0 || k > fin0);
    const cosas = [m.pintada && "el color", ...fuera.map(([k, v]) => `${v} (columna ${letraColumna(Number(k))})`)].filter(Boolean);
    return cosas.length ? `${m.texto}: ${cosas.join(" y ")}, de la fila ${m.fila} a la ${a}` : null;
  }).filter(Boolean);
  if (conMarca.length) {
    const li = el("ul");
    for (const t of conMarca) li.appendChild(el("li", "", t));
    paso("Al pegar solo se mueven fecha, glosa y montos. Pasa a su nueva fila, y quítalo de la anterior:", li);
  }
  if (insertar) paso(`Arrastra la fórmula del SALDO desde la fila ${c.linea - 1} hasta la ${c.linea + insertar}.`);
  pasosFinales(c, paso, insertar);
  return [ol, avisoFilas(filas.length
    ? `la fila ${filas[0].fila} siga siendo "${filas[0].glosa}"${filas.length > 1 ? ` y la ${ultima} sea la última del día` : ""}`
    : `la fila ${inicio} esté vacía`)];
}

// BCP, solo lo nuevo: grupos que se insertan entre lo que ya está, de abajo
// hacia arriba para que los números de fila no cambien por el camino.
function pasosInsertar(c) {
  const grupos = [];
  let antes = null; // fila de la hoja que va justo después del grupo
  for (const m of ordenarDia(c).reverse()) {
    if (m.enHoja) { antes = m.fila; continue; }
    if (!m.incluir) continue;
    const g = grupos[grupos.length - 1];
    if (g && g.antes === antes) g.lista.unshift(m); else grupos.push({ antes, lista: [m] });
  }
  const [ol, paso] = listaDePasos();
  const ini = letraColumna(columnaInicial(c, ["FECHA", "CONCEPTO", "DEBE", "HABER"]));
  let insertar = 0;
  for (const g of grupos) {
    const n = g.lista.length;
    const fila = g.antes ?? c.ultima_fila + 1;
    const poner = g.antes ? n : Math.max(0, n - c.libres + 1);
    insertar += poner;
    const b = el("button", "copiar-filas", `Copiar ${n === 1 ? "la fila" : `las ${n} filas`}`);
    b.addEventListener("click", async () => {
      await copiar(filasParaPegar(c, g.lista));
      avisar(`Copiado: pega en ${ini}${fila}.`);
    });
    paso(`${poner ? `Inserta ${cuantasFilas(poner)} encima de la fila ${g.antes ?? c.linea} y pega` : "Pega"} en ${ini}${fila}.`, b);
  }
  if (grupos.length > 1) ol.firstChild.prepend("Ve en este orden, de abajo hacia arriba. ");
  if (insertar) paso(`Arrastra la fórmula del SALDO desde la fila ${c.bloque.inicio - 1} hasta la ${c.linea + insertar}.`);
  pasosFinales(c, paso, insertar);
  return [ol, avisoFilas(`la fila ${c.ultima_fila} siga siendo la última antes de la línea roja`)];
}

// El archivo es de antes de lo último de la hoja: lo nuevo va encima de eso.
function pasosEnMedio(c) {
  const lista = elegidos(c);
  const n = lista.length;
  const [ol, paso] = listaDePasos();
  const celda = `${letraColumna(columnaInicial(c, columnasBase(c, lista)))}${c.fila_posterior}`;
  paso(`La hoja ya tiene movimientos hasta el ${c.posterior}, que no están en este archivo. Inserta ${cuantasFilas(n)} encima de la fila ${c.fila_posterior}, donde empiezan.`);
  const b = el("button", "copiar-filas", `Copiar ${n === 1 ? "la fila" : `las ${n} filas`}`);
  b.addEventListener("click", async () => {
    await copiar(filasParaPegar(c, lista));
    avisar(`Copiado: pega en ${celda}.`);
  });
  paso(`Pega en la celda ${celda} de la hoja ${c.hoja}.`, b);
  pasoOperacion(c, paso, lista, c.fila_posterior);
  paso(`Arrastra la fórmula del SALDO desde la fila ${c.fila_posterior - 1} hasta la ${c.linea + n}.`);
  pasosObservados(c, paso, n, c.fila_posterior);
  pasosFinales(c, paso, n);
  return [ol, avisoFilas(`la fila ${c.fila_posterior} siga siendo la primera después de ese día`)];
}

// O/B que ya estaban en la hoja y cambiaron de situación. `desde`: a partir de
// qué fila hay que contar las insertadas.
const textoRechazo = (glosa, celda) => `Rechazado: ${glosa}. Borra el monto de ${celda}; el cargo de la devolución ya lo descuenta. `
  + "Si se quedan los dos, se restaría dos veces.";
function pasosObservados(c, paso, insertar, desde = Infinity) {
  const col = letraColumna(c.columnas.HABER);
  for (const m of porCambiar(c)) {
    const celda = `${col}${m.fila + (m.fila >= desde ? insertar : 0)}`;
    paso(m.observado
      ? `Observado: ${m.texto}. En ${celda} pon ${m.debe.toFixed(2)} para que no sume${c.col_ch != null ? `, y en ${letraColumna(c.col_ch)}${celda.slice(col.length)} la fecha ${m.libre}` : ""}.`
      : m.rechazado ? textoRechazo(m.texto, celda)
        : `Ya está disponible: ${m.texto}. Borra el monto de ${celda} para que sume.`);
  }
  for (const f of c.observados_viejos.filter((x) => x.rechazado)) {
    paso(textoRechazo(f.concepto, `${col}${f.fila + (f.fila >= desde ? insertar : 0)}`));
  }
}

function pasosFinales(c, paso, insertar) {
  const lineaFinal = c.linea + insertar;
  paso(`Comprueba el SALDO de la fila ${lineaFinal}: tiene que decir ${formatoMonto.format(saldoFinal(c))}.`);
  const pend = elegidos(c).filter((m) => m.pendiente);
  if (pend.length) {
    paso(`Debajo de la línea roja, quita lo que ya pasó${insertar ? " (filas ya contadas con las insertadas)" : ""}: `
      + pend.map((m) => `fila ${m.pendiente.fila + insertar}${m.pendiente.concepto ? ` (${m.pendiente.concepto})` : ""}`).join(", ") + ".");
  }
}

// Cuenta que no se encontró por su número: se elige la hoja una sola vez.
function ubicarCuenta(c) {
  const caja = el("div");
  const cargadas = bancosCargados.filter((x) => x.empresa).map((x) => x.empresa);
  caja.appendChild(el("p", "sub", `${c.n_movs} movimientos. No encontré este número de cuenta en las hojas cargadas. `
    + "Si falta el Excel de su empresa, agrégalo arriba; si la hoja existe, elígela:"));
  const select = el("select");
  select.setAttribute("aria-label", "Hoja de esta cuenta");
  select.add(new Option("Elegir hoja…", ""));
  for (const empresa of Object.keys(config.empresas).filter((e) => cargadas.includes(e))) {
    for (const [hoja, d] of Object.entries(config.empresas[empresa].hojas)) {
      if (d.moneda === c.moneda && d.banco.startsWith(c.banco)) {
        select.add(new Option(`${empresa} · ${hoja}`, JSON.stringify([empresa, hoja])));
      }
    }
  }
  select.addEventListener("change", () => {
    if (!select.value) return;
    localStorage.setItem(CLAVE_ASIGNADAS, JSON.stringify({ ...leerAsignadas(), [c.clave]: JSON.parse(select.value) }));
    compararBancos();
  });
  caja.appendChild(select);
  return caja;
}
