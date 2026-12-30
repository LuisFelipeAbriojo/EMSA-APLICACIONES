// Clasificar a mano: filas que no se reconocieron (o se reconocieron mal) se
// arrastran sobre un tipo, sobre otra fila o sobre un asiento incompleto.
// Lo elegido se guarda en este navegador, por empresa y mes, y Python arma el
// asiento con las mismas reglas de siempre.

const TIPOS_MANUAL = {
  BCR: { nombre: "BCR", ayuda: "Entre dos cuentas propias, misma moneda. Si entra otro día, usa la cuenta puente" },
  CAMBIO: { nombre: "Cambio de dólares", ayuda: "Entre una cuenta en soles y una en dólares" },
  OVERNIGHT: { nombre: "Overnight", ayuda: "Cargo si sale del banco (HABER), abono si entra (DEBE)" },
  REEMBOLSO: { nombre: "Reembolso de caja", ayuda: "De la cuenta BCP a la cuenta caja" },
};
const MAX_CANDIDATAS = 30;

let actual = null; // { empresa, anio, mes, resultado }: lo que se ve en Asientos

const claveManuales = (empresa, anio, mes) =>
  `manual:${empresa}:${String(mes).padStart(2, "0")}/${anio}`;
const leerManuales = (empresa, anio, mes) =>
  JSON.parse(localStorage.getItem(claveManuales(empresa, anio, mes)) || "[]");
function guardarManuales(lista) {
  const clave = claveManuales(actual.empresa, actual.anio, actual.mes);
  if (lista.length) localStorage.setItem(clave, JSON.stringify(lista));
  else localStorage.removeItem(clave);
}

// Una operación puede empezar un mes y terminar en el otro: también cuentan las
// clasificaciones de los meses vecinos (si chocan, ganan las de este mes).
const mesVecino = (anio, mes, salto) => {
  const d = new Date(anio, mes - 1 + salto, 1);
  return [d.getFullYear(), d.getMonth() + 1];
};
const manualesVecinos = (empresa, anio, mes) => [-1, 1].flatMap((salto) =>
  leerManuales(empresa, ...mesVecino(anio, mes, salto)));

function calcular(manuales) {
  const r = JSON.parse(pyodide.pyimport("aplicador.web").recalcular(
    JSON.stringify(config), actual.empresa, actual.anio, actual.mes,
    JSON.stringify([...manuales, ...manualesVecinos(actual.empresa, actual.anio, actual.mes)])));
  return soloPropias(r, manuales);
}
// De los otros meses no se avisa si una fila no está en este Excel.
function soloPropias(resultado, manuales) {
  const ids = new Set(manuales.map((m) => m.id));
  resultado.manuales_invalidos = resultado.manuales_invalidos.filter((m) => ids.has(m.id));
  return resultado;
}

const manualesActuales = () => leerManuales(actual.empresa, actual.anio, actual.mes);

function aplicarManuales(lista) {
  const resultado = calcular(lista);
  guardarManuales(lista);
  guardarRegistro(resultado, null);
  actual.resultado = resultado;
  mostrar(resultado);
}

function quitarManual(id) {
  const antes = manualesActuales();
  if (!antes.some((m) => m.id === id)) { // se guardó en un mes vecino
    for (const salto of [-1, 1]) {
      const [anio, mes] = mesVecino(actual.anio, actual.mes, salto);
      const lista = leerManuales(actual.empresa, anio, mes);
      if (!lista.some((m) => m.id === id)) continue;
      const clave = claveManuales(actual.empresa, anio, mes);
      localStorage.setItem(clave, JSON.stringify(lista.filter((m) => m.id !== id)));
      aplicarManuales(antes);
      avisar("Clasificación deshecha.", () => {
        localStorage.setItem(clave, JSON.stringify(lista));
        aplicarManuales(antes);
      });
      return;
    }
  }
  aplicarManuales(antes.filter((m) => m.id !== id));
  avisar("Clasificación deshecha.", () => aplicarManuales(antes));
}

// ------------------------------------------------------------------ filas
const mismaFila = (a, b) => a.hoja === b.hoja && a.fila === b.fila;
const monedaDe = (o) => config.empresas[actual.empresa].hojas[o.hoja].moneda;
const simboloDe = (o) => (monedaDe(o) === "USD" ? "$" : "S/");
const diaDe = (o) => { const [d, m, a] = o.fecha.split("/").map(Number); return Date.UTC(a, m - 1, d) / 864e5; };
const montoTexto = (o) => `${simboloDe(o)} ${formatoMonto.format(o.monto)}`;
const nombreTipo = (tipo, o) => (tipo === "OVERNIGHT"
  ? (o.lado === "DEBE" ? "Overnight (abono)" : "Overnight (cargo)") : TIPOS_MANUAL[tipo].nombre);
const soloFila = ({ hoja, fila, fecha, concepto, lado, monto }) => ({ hoja, fila, fecha, concepto, lado, monto });

// Qué operación pueden formar dos filas, o por qué ninguna.
function tipoDeDos(a, b) {
  if (mismaFila(a, b)) return { error: "Es la misma fila." };
  if (a.lado === b.lado) return { error: "Las dos filas van en el mismo sentido: una debe entrar y la otra salir." };
  if (a.hoja === b.hoja) {
    // Vuelve otro día por lo mismo, sin intereses, o la glosa lo dice: BCR.
    const bcr = a.fecha !== b.fecha && (a.monto === b.monto || /\bBCR\b/i.test(`${a.concepto} ${b.concepto}`));
    return { tipo: bcr ? "BCR" : "OVERNIGHT" };
  }
  if (monedaDe(a) !== monedaDe(b)) return { tipo: "CAMBIO" };
  return { tipo: /REEMB/i.test(a.concepto + b.concepto) ? "REEMBOLSO" : "BCR" };
}

// Filas que podrían ir con `o`, la más probable primero. `buena` marca las
// que calzan en fecha y monto.
function candidatas(o, tipo) {
  const ocupadas = new Map(); // fila -> asiento completo que ya la usa
  for (const a of actual.resultado.asientos) {
    const filas = filasConLote(a);
    if (filas.length > 1) for (const f of filas) ocupadas.set(`${f.hoja}|${f.fila}`, a.descripcion);
  }
  const lista = [];
  for (const c of actual.resultado.movimientos) {
    if (c.lado === o.lado || mismaFila(c, o)) continue;
    const dias = Math.abs(diaDe(c) - diaDe(o));
    let desvio, buena, detalle;
    if (tipo === "OVERNIGHT") {
      if (c.hoja !== o.hoja || diaDe(c) > diaDe(o) || c.monto > o.monto) continue;
      const tasa = ((o.monto - c.monto) / c.monto) * (360 / Math.max(dias, 1)) * 100;
      buena = tasa >= 0.3 && tasa <= 12 && dias <= 10;
      desvio = buena ? 0 : tasa;
      detalle = `interés ${formatoMonto.format(o.monto - c.monto)} · tasa ${tasa.toFixed(2)}%`;
    } else {
      if (c.codigo) continue;
      if (c.hoja === o.hoja && !(tipo === "BCR" && dias)) continue;
      if ((monedaDe(c) === monedaDe(o)) === (tipo === "CAMBIO")) continue;
      if (tipo === "CAMBIO") {
        const tc = monedaDe(o) === "USD" ? c.monto / o.monto : o.monto / c.monto;
        const escrito = /\bTC\s*([\d.]+\d)/i.exec(`${o.concepto} ${c.concepto}`);
        desvio = escrito ? Math.abs(tc / Number(escrito[1]) - 1) : (tc > 2.5 && tc < 5 ? 0.02 : 1);
        buena = dias === 0 && desvio <= 0.02;
        detalle = `TC ${tc.toFixed(4)}`;
      } else {
        const [sale, entra] = o.lado === "HABER" ? [o, c] : [c, o];
        const dif = Math.round((sale.monto - entra.monto) * 100) / 100;
        desvio = Math.abs(dif) / o.monto;
        buena = dias === 0 && dif >= 0 && dif <= 100;
        detalle = (dif === 0 ? "mismo monto" : `diferencia ${formatoMonto.format(dif)}`)
          + (dias && tipo === "BCR" ? " · con cuenta puente" : "");
      }
    }
    const usada = ocupadas.get(`${c.hoja}|${c.fila}`);
    lista.push({ ...c, dias, desvio, detalle, usada, buena: buena && !usada });
  }
  return lista.sort((x, y) => y.buena - x.buena || (x.usada ? 1 : 0) - (y.usada ? 1 : 0)
    || (x.dias > 5) - (y.dias > 5) || x.desvio - y.desvio || x.dias - y.dias);
}

// ---------------------------------------------------------------- diálogo
function abrirClasificador(fila, tipo = null, pareja = null) {
  if (pareja) {
    const posible = tipoDeDos(fila, pareja);
    if (posible.error) { avisar(posible.error); return; }
    tipo = posible.tipo;
    // En un overnight manda el abono: de él se elige el cargo.
    if (tipo === "OVERNIGHT" && fila.lado === "HABER") [fila, pareja] = [pareja, fila];
  }
  const id = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;
  const elegido = { tipo, pareja, dato: "" };
  const dlg = $("clasificador");
  dlg.innerHTML = "";

  const titulo = el("h2", "", "¿Qué operación es?");
  const resumenFila = filaResumen(fila);
  const tipos = el("div", "opciones-tipo");
  const zonaPareja = el("div");
  const previa = el("div", "previa");
  const botones = el("div", "botones-dialogo");
  const cancelar = el("button", "secundario", "Cancelar");
  const guardar = el("button", "", "Guardar");
  cancelar.type = guardar.type = "button";
  cancelar.addEventListener("click", () => dlg.close());
  botones.append(cancelar, guardar);
  dlg.append(titulo, resumenFila, tipos, zonaPareja, previa, botones);

  // Una fila está en una sola clasificación: la nueva reemplaza a la anterior.
  const listaNueva = () => {
    const filas = [fila, elegido.pareja].filter(Boolean).map(soloFila);
    const nueva = { id, tipo: elegido.tipo, filas };
    if (elegido.dato) nueva[elegido.tipo === "CAMBIO" ? "tc" : "tasa"] = elegido.dato;
    const otras = manualesActuales().filter((m) =>
      !m.filas.some((x) => filas.some((y) => firma(x) === firma(y) && x.fila === y.fila)));
    return [...otras, nueva];
  };

  const pintarPrevia = () => {
    previa.innerHTML = "";
    guardar.disabled = true;
    if (!elegido.tipo) return;
    let r;
    try {
      r = calcular(listaNueva());
    } catch (err) {
      console.error(err);
      previa.appendChild(el("p", "aviso", "No pude armar el asiento con esos datos."));
      return;
    }
    const invalida = r.manuales_invalidos.find((m) => m.id === id);
    if (invalida) { previa.appendChild(el("p", "aviso", invalida.motivo)); return; }
    previa.appendChild(el("h3", "", "Así quedaría"));
    for (const a of r.asientos.filter((x) => x.manual === id)) {
      previa.appendChild(el("p", "previa-desc", a.descripcion));
      for (const aviso of a.avisos) previa.appendChild(el("p", "aviso", aviso));
      previa.appendChild(tablaLineas(a));
    }
    guardar.disabled = false;
  };

  const pintarPareja = () => {
    zonaPareja.innerHTML = "";
    if (!elegido.tipo) return;
    if (["OVERNIGHT", "CAMBIO"].includes(elegido.tipo)) {
      const esCambio = elegido.tipo === "CAMBIO";
      const campo = el("label", "campo dato-manual");
      const entrada = el("input");
      entrada.type = "text";
      entrada.inputMode = "decimal";
      entrada.placeholder = esCambio ? "p. ej. 3.4725" : "p. ej. 4.10";
      entrada.value = elegido.dato;
      entrada.addEventListener("input", () => {
        const limpio = entrada.value.trim().replace(",", ".").replace("%", "");
        const bien = limpio === "" || (/^\d+(\.\d+)?$/.test(limpio) && Number(limpio) > 0);
        entrada.classList.toggle("mal", !bien);
        elegido.dato = bien ? limpio : "";
        pintarPrevia();
        if (!bien) guardar.disabled = true;
      });
      campo.append(el("span", "", esCambio
        ? "TC (opcional: si lo dejas vacío sale de la glosa o de los montos)"
        : "Tasa anual % (opcional: si la dejas vacía sale de la glosa)"), entrada);
      zonaPareja.appendChild(campo);
    }
    // El cargo de un overnight no necesita otra fila.
    if (elegido.tipo === "OVERNIGHT" && fila.lado === "HABER") return;

    const todas = candidatas(fila, elegido.tipo);
    zonaPareja.appendChild(el("h3", "", elegido.tipo === "OVERNIGHT"
      ? "¿Cuál es su cargo?" : "¿Con qué fila va?"));
    const buscar = el("input", "buscar");
    buscar.type = "search";
    buscar.placeholder = "Buscar por glosa, pestaña, fecha o monto…";
    const caja = el("div", "candidatas");
    const pintarLista = () => {
      caja.innerHTML = "";
      const texto = buscar.value.trim().toUpperCase();
      const visibles = todas.filter((c) => !texto
        || `${c.hoja} ${c.fila} ${c.fecha} ${c.concepto} ${c.monto.toFixed(2)} ${formatoMonto.format(c.monto)}`
          .toUpperCase().includes(texto));
      const opcion = (c, contenido) => {
        const lab = el("label", "candidata");
        const radio = el("input");
        radio.type = "radio";
        radio.name = "pareja";
        radio.checked = c ? !!elegido.pareja && mismaFila(c, elegido.pareja) : !elegido.pareja;
        radio.addEventListener("change", () => { elegido.pareja = c; pintarPrevia(); });
        lab.append(radio, contenido);
        caja.appendChild(lab);
      };
      opcion(null, el("span", "", "Ninguna por ahora (la app intenta encontrarla sola)"));
      // La elegida siempre se ve, aunque no entre en la búsqueda.
      const fija = elegido.pareja && todas.find((c) => mismaFila(c, elegido.pareja));
      const mostradas = visibles.slice(0, MAX_CANDIDATAS);
      if (fija && !mostradas.includes(fija)) mostradas.unshift(fija);
      for (const c of mostradas) {
        const info = filaResumen(c);
        const nota = [c.detalle, c.dias ? `${c.dias} día${c.dias > 1 ? "s" : ""} de diferencia` : "mismo día",
          c.codigo && `lote ${c.codigo}`, c.usada && `ya está en ${c.usada}`].filter(Boolean).join(" · ");
        info.appendChild(el("span", `detalle ${c.buena ? "buena" : ""}`, `${c.buena ? "✓ " : ""}${nota}`));
        opcion(c, info);
      }
      if (visibles.length > MAX_CANDIDATAS) {
        caja.appendChild(el("p", "sub", `Hay ${visibles.length} filas posibles; escribe arriba para encontrar la tuya.`));
      }
      if (!visibles.length) caja.appendChild(el("p", "sub", "No hay otras filas que puedan ir con esta."));
    };
    buscar.addEventListener("input", pintarLista);
    pintarLista();
    zonaPareja.append(buscar, caja);
  };

  const elegirTipo = (nuevo) => {
    elegido.tipo = nuevo;
    elegido.dato = "";
    // La pareja ya elegida se mantiene si también sirve para el nuevo tipo.
    elegido.pareja = (elegido.pareja && candidatas(fila, nuevo).find((c) => mismaFila(c, elegido.pareja))) || null;
    // Si solo una fila calza en fecha y monto, se propone.
    if (!elegido.pareja && !(nuevo === "OVERNIGHT" && fila.lado === "HABER")) {
      const buenas = candidatas(fila, nuevo).filter((c) => c.buena);
      if (buenas.length === 1) elegido.pareja = buenas[0];
    }
    pintarTodo();
  };
  const pintarTodo = () => {
    tipos.innerHTML = "";
    for (const [clave, t] of Object.entries(TIPOS_MANUAL)) {
      const b = el("button", `opcion-tipo ${elegido.tipo === clave ? "elegida" : ""}`, nombreTipo(clave, fila));
      b.type = "button";
      b.title = t.ayuda;
      b.setAttribute("aria-pressed", elegido.tipo === clave);
      b.addEventListener("click", () => elegirTipo(clave));
      tipos.appendChild(b);
    }
    pintarPareja();
    pintarPrevia();
  };

  guardar.addEventListener("click", () => {
    const antes = manualesActuales();
    aplicarManuales(listaNueva());
    dlg.close();
    avisar("Asiento armado.", () => aplicarManuales(antes));
  });

  if (tipo && !pareja) elegirTipo(tipo);
  else pintarTodo();
  dlg.showModal();
}

function filaResumen(o) {
  const caja = el("div", "fila-resumen");
  const arriba = el("div", "fila-arriba");
  arriba.append(
    el("strong", "", o.concepto || "(sin glosa)"),
    el("span", `monto ${o.lado === "DEBE" ? "entra" : "sale"}`,
      `${o.lado === "DEBE" ? "Entra" : "Sale"} ${montoTexto(o)}`));
  caja.append(arriba, el("span", "sub", `${o.hoja} · fila ${o.fila} · ${o.fecha}`));
  return caja;
}

// --------------------------------------------------------------- arrastrar
let arrastrada = null;

function hacerArrastrable(nodo, fila) {
  nodo.draggable = true;
  nodo.addEventListener("dragstart", (e) => {
    arrastrada = fila;
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", fila.concepto);
    nodo.classList.add("arrastrando");
    document.body.classList.add("hay-arrastre");
  });
  nodo.addEventListener("dragend", () => {
    arrastrada = null;
    nodo.classList.remove("arrastrando");
    document.body.classList.remove("hay-arrastre");
  });
}

function recibirArrastre(nodo, alSoltar, acepta = () => true) {
  nodo.addEventListener("dragover", (e) => {
    if (!arrastrada || !acepta(arrastrada)) return;
    e.preventDefault();
    nodo.classList.add("encima");
  });
  nodo.addEventListener("dragleave", (e) => {
    if (!nodo.contains(e.relatedTarget)) nodo.classList.remove("encima");
  });
  nodo.addEventListener("drop", (e) => {
    nodo.classList.remove("encima");
    if (!arrastrada || !acepta(arrastrada)) return;
    e.preventDefault();
    alSoltar(arrastrada);
  });
}

// ------------------------------------------------- filas sin reconocer
function mostrarSinReconocer(resultado) {
  const caja = $("no-reconocidas");
  caja.innerHTML = "";
  const invalidas = resultado.manuales_invalidos || [];
  const filas = resultado.no_reconocidas;
  caja.hidden = !filas.length && !invalidas.length;

  for (const m of invalidas) {
    const aviso = el("p", "aviso", `No pude aplicar una clasificación tuya (${TIPOS_MANUAL[m.tipo]?.nombre || m.tipo}). ${m.motivo} `);
    const quitar = el("button", "mini", "Quitarla");
    quitar.addEventListener("click", () => quitarManual(m.id));
    aviso.appendChild(quitar);
    caja.appendChild(aviso);
  }
  if (!filas.length) return;

  caja.appendChild(el("h2", "", `Filas sin reconocer (${filas.length})`));
  caja.appendChild(el("p", "sub",
    "Arrastra una fila hasta el tipo de operación, encima de la otra fila con la que va, o " +
    "encima de un asiento al que le falta una cuenta. También puedes usar el botón Clasificar."));
  const zonas = el("div", "zonas");
  for (const [clave, t] of Object.entries(TIPOS_MANUAL)) {
    const zona = el("div", "zona");
    zona.append(el("strong", "", t.nombre), el("span", "", t.ayuda));
    recibirArrastre(zona, (fila) => abrirClasificador(fila, clave));
    zonas.appendChild(zona);
  }
  caja.appendChild(zonas);
  for (const o of filas) {
    const tarjetaFila = el("div", "fila-suelta");
    const boton = el("button", "mini", "Clasificar");
    boton.addEventListener("click", () => abrirClasificador(o));
    const asa = el("span", "asa", "⠿");
    asa.setAttribute("aria-hidden", "true");
    tarjetaFila.append(asa, filaResumen(o), boton);
    hacerArrastrable(tarjetaFila, o);
    recibirArrastre(tarjetaFila, (otra) => abrirClasificador(otra, null, o), (otra) => !mismaFila(otra, o));
    caja.appendChild(tarjetaFila);
  }
}

// Botones y zona de arrastre en la tarjeta de un asiento.
function accionesClasificar(art, pie, asiento) {
  const filas = filasConLote(asiento);
  const acciones = el("span", "acciones-pie");
  if (asiento.manual) {
    acciones.appendChild(el("span", "etiqueta-manual", "Clasificado a mano"));
    const deshacer = el("button", "mini", "Deshacer");
    deshacer.addEventListener("click", () => quitarManual(asiento.manual));
    acciones.appendChild(deshacer);
  }
  const corregir = el("button", "mini", "Corregir tipo o pareja");
  corregir.title = "Si la app se equivocó de tipo o de fila";
  corregir.addEventListener("click", () => abrirClasificador(filas[0]));
  acciones.appendChild(corregir);
  pie.appendChild(acciones);
  if (filas.length === 1) {
    recibirArrastre(art, (otra) => abrirClasificador(otra, null, filas[0]));
    art.classList.add("recibe");
  }
}
