// Actualizar bancos: cruza lo descargado del banco con los Excel de las
// empresas y deja listas, por cuenta, las filas que faltan pegar.
// Los archivos se leen en el navegador y no se guardan.

const CLAVE_ASIGNADAS = "bancos:hojas"; // cuentas que se ubicaron a mano
const leerAsignadas = () => JSON.parse(localStorage.getItem(CLAVE_ASIGNADAS) || "{}");
let bancosCargados = []; // {nombre, tipo, detalle}
let numeroArchivo = 0;
let bancosHechos = new Set();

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
    }
  }
  mostrarBancos(r.cuentas);
}

// ------------------------------------------------------------------ cuentas
const letraColumna = (i) => (i >= 26 ? String.fromCharCode(64 + Math.floor(i / 26)) : "") + String.fromCharCode(65 + (i % 26));
const redondear = (n) => Math.round(n * 100) / 100;
const elegidos = (c) => c.movs.filter((m) => m.incluir);
const diferenciaActual = (c) => (c.saldo_banco == null || c.saldo_hoja == null || c.posterior ? null
  : redondear(c.saldo_banco - c.saldo_hoja - elegidos(c).reduce((s, m) => s + m.debe - m.haber, 0)));
const cuadra = (c) => { const d = diferenciaActual(c); return d != null && Math.abs(d) <= 0.05; };

function situacion(c) {
  if (c.estado === "sin_hoja") return ["sin", "Sin hoja"];
  if (c.estado === "sin_linea") return ["mal", "Sin línea roja"];
  const n = elegidos(c).length;
  if (c.posterior) return n ? ["mal", "Faltan movimientos antiguos"] : ["bien", "Ya estaba todo"];
  const d = diferenciaActual(c);
  if (d == null) return ["mal", "Sin saldo para comparar"];
  if (!cuadra(c)) return ["mal", `No cuadra por ${formatoMonto.format(d)}`];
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
  const alDia = cuentas.filter((c) => situacion(c)[0] === "bien" && !elegidos(c).length);
  for (const c of cuentas) if (!alDia.includes(c)) caja.appendChild(tarjetaCuenta(c, pintarResumen));
  if (alDia.length) {
    const det = el("details", "panel-hoja");
    det.appendChild(el("summary", "", `Cuentas sin nada nuevo (${alDia.length})`));
    for (const c of alDia) {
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
  const refrescar = () => {
    const [clase, texto] = situacion(c);
    chip.className = `situacion ${clase}`;
    chip.textContent = texto;
    const n = elegidos(c).length;
    cuantos.textContent = `${n} ${n === 1 ? "movimiento nuevo" : "movimientos nuevos"}`;
    pasos.innerHTML = "";
    pasos.appendChild(pasosCuenta(c));
    alCambiar();
  };
  cuerpo.append(tablaCuenta(c, refrescar), pasos);

  const ya = c.movs.filter((m) => m.estado === "ya" && !m.dudoso);
  if (ya.length || c.sin_banco.length) {
    const det = el("details", "borradas");
    det.appendChild(el("summary", "", `Ya estaban en la hoja (${ya.length})`
      + (c.sin_banco.length ? ` · En la hoja pero no en el archivo del banco (${c.sin_banco.length})` : "")));
    for (const m of ya) {
      det.appendChild(el("p", "sub", `Fila ${m.fila} · ${m.fecha} · ${m.concepto_hoja || m.glosa} · ${formatoMonto.format(m.debe || m.haber)}`));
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

function tablaCuenta(c, alCambiar) {
  const marco = el("div", "marco-tabla");
  const tabla = el("table", "lineas tabla-banco");
  const cab = tabla.createTHead().insertRow();
  for (const t of ["", "Fecha", "Glosa para la hoja", "Entra (DEBE)", "Sale (HABER)", "N° op."]) cab.appendChild(el("th", "", t));
  const cuerpo = tabla.createTBody();
  for (const m of c.movs.filter((x) => x.estado === "nuevo" || x.dudoso)) {
    const tr = cuerpo.insertRow();
    const tdCheck = el("td");
    const check = el("input");
    check.type = "checkbox";
    check.checked = m.incluir;
    check.setAttribute("aria-label", `Incluir ${m.glosa}`);
    const pintar = () => tr.classList.toggle("fuera", !m.incluir);
    check.addEventListener("change", () => { m.incluir = check.checked; pintar(); alCambiar(); });
    pintar();
    tdCheck.appendChild(check);
    const tdGlosa = el("td", "glosa");
    const texto = el("input", "glosa-editable");
    texto.type = "text";
    texto.value = m.texto;
    texto.setAttribute("aria-label", "Glosa para la hoja");
    texto.addEventListener("input", () => { m.texto = texto.value; });
    tdGlosa.appendChild(texto);
    const notas = [];
    if (m.sugerida) {
      notas.push(`Banco: ${m.glosa}`, m.por === "pendiente"
        ? `estaba pendiente en la fila ${m.pendiente.fila}` : "parece un traspaso entre tus cuentas");
    }
    if (notas.length) {
      const nota = el("div", "detalle", `${notas.join(" · ")} `);
      const volver = el("button", "mini", "Usar la del banco");
      volver.addEventListener("click", () => { m.texto = texto.value = m.glosa; });
      nota.appendChild(volver);
      tdGlosa.appendChild(nota);
    }
    if (m.dudoso) {
      tdGlosa.appendChild(el("div", "nota", !m.fila
        ? "El saldo solo cuadra sin este movimiento: puede que ya esté sumado en otra fila. Revísalo."
        : `¿Ya está? Se parece a la fila ${m.fila}, del ${m.fecha_hoja}: ${m.concepto_hoja}`));
    }
    tr.append(tdCheck, el("td", "", m.fecha), tdGlosa,
      el("td", "num", m.debe ? formatoMonto.format(m.debe) : ""),
      el("td", "num", m.haber ? formatoMonto.format(m.haber) : ""), el("td", "", m.operacion));
  }
  if (!cuerpo.rows.length) return el("p", "vacio", "No hay movimientos nuevos en este archivo.");
  marco.appendChild(tabla);
  return marco;
}

// Un texto que empieza con estos signos se pegaría como fórmula.
const celdaSegura = (t) => { const x = String(t).replace(/\s+/g, " ").trim(); return /^[=+@-]/.test(x) ? `'${x}` : x; };

function filasParaPegar(c) {
  const { FECHA, CONCEPTO, DEBE, HABER } = c.columnas;
  const ini = Math.min(FECHA, CONCEPTO, DEBE, HABER), fin = Math.max(FECHA, CONCEPTO, DEBE, HABER);
  return elegidos(c).map((m) => {
    const fila = Array(fin - ini + 1).fill("");
    fila[FECHA - ini] = m.fecha;
    fila[CONCEPTO - ini] = celdaSegura(m.texto);
    fila[DEBE - ini] = m.debe ? m.debe.toFixed(2) : "";
    fila[HABER - ini] = m.haber ? m.haber.toFixed(2) : "";
    if (c.col_op != null && c.col_op > ini && c.col_op < fin) fila[c.col_op - ini] = m.operacion;
    return fila.join("\t");
  }).join("\n");
}

function pasosCuenta(c) {
  const caja = el("div", "pasos");
  const lista = elegidos(c);
  if (!cuadra(c) && !c.posterior && diferenciaActual(c) != null) {
    caja.appendChild(el("p", "aviso", `El banco dice ${formatoMonto.format(c.saldo_banco)} y la hoja quedaría en `
      + `${formatoMonto.format(redondear(c.saldo_banco - diferenciaActual(c)))}. Puede que falten días entre la hoja y el archivo, que la hoja `
      + "descargada no sea la última, o que haya un movimiento de más o de menos. Revísalo antes de pegar."));
  }
  if (!lista.length) return caja;
  if (c.posterior) {
    caja.appendChild(el("p", "aviso", `La hoja ya tiene movimientos hasta el ${c.posterior}, después de los de este archivo. `
      + "Estos irían en medio: revísalos y colócalos a mano."));
    return caja;
  }
  // Se deja al menos una fila vacía encima de la línea roja.
  const insertar = Math.max(0, lista.length - c.libres + 1);
  const ini = Math.min(...["FECHA", "CONCEPTO", "DEBE", "HABER"].map((k) => c.columnas[k]));
  const primera = c.ultima_fila + 1;
  const ol = el("ol");
  const paso = (texto, ...extra) => { const li = el("li", "", `${texto} `); li.append(...extra); ol.appendChild(li); };
  if (insertar) {
    const filas = `${insertar} ${insertar === 1 ? "fila" : "filas"}`;
    paso(c.libres > 0
      ? `En la hoja ${c.hoja}, inserta ${filas} encima de la fila ${c.linea} (la de la línea roja).`
      : `En la hoja ${c.hoja}, inserta ${filas} debajo de la fila ${c.linea} y baja la línea roja hasta la última.`);
  }
  const copiarFilas = el("button", "copiar-filas", `Copiar ${lista.length} ${lista.length === 1 ? "fila" : "filas"}`);
  copiarFilas.addEventListener("click", async () => {
    await copiar(filasParaPegar(c));
    avisar(`Copiado: pega en ${letraColumna(ini)}${primera}.`);
  });
  paso(`Pega en la celda ${letraColumna(ini)}${primera} de la hoja ${c.hoja}.`, copiarFilas);
  if (c.col_op != null && c.col_op > Math.max(c.columnas.HABER, c.columnas.DEBE)) {
    const copiarOp = el("button", "mini", "Copiar N° de operación");
    copiarOp.addEventListener("click", () => copiar(lista.map((m) => m.operacion).join("\n")));
    paso(`Opcional: los números de operación van en ${letraColumna(c.col_op)}${primera}.`, copiarOp);
  }
  const lineaFinal = c.linea + insertar;
  if (insertar) paso(`Arrastra la fórmula del SALDO desde la fila ${c.ultima_fila} hasta la ${lineaFinal}.`);
  paso(`Comprueba el SALDO de la fila ${lineaFinal}: tiene que decir ${formatoMonto.format(redondear(c.saldo_banco - (diferenciaActual(c) || 0)))}.`);
  const pend = lista.filter((m) => m.pendiente);
  if (pend.length) {
    paso(`Debajo de la línea roja, quita lo que ya pasó${insertar ? " (filas ya contadas con las insertadas)" : ""}: `
      + pend.map((m) => `fila ${m.pendiente.fila + insertar}${m.pendiente.concepto ? ` (${m.pendiente.concepto})` : ""}`).join(", ") + ".");
  }
  caja.append(ol, el("p", "sub",
    `Si alguien editó la hoja después de que la descargaste, los números de fila pueden haber cambiado: antes de pegar, mira que la fila ${primera} esté vacía.`));
  return caja;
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
