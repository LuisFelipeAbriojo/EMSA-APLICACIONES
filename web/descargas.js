// Descargar de una vez los Excel de las hojas de Google. Es el mismo archivo
// que da Archivo > Descargar: lo baja el navegador con la sesión de Google que
// ya está abierta, así que la app no ve ni la clave ni las hojas.

const CLAVE_ENLACES = "hojas:enlaces"; // {empresa: enlace}, solo en este navegador
const leerEnlaces = () => JSON.parse(localStorage.getItem(CLAVE_ENLACES) || "{}");

// Enlace para bajar la hoja como Excel, o null si no es de una hoja de Google.
function enlaceDescarga(texto) {
  const m = /^https:\/\/docs\.google\.com\/spreadsheets\/(?:u\/(\d+)\/)?d\/([\w-]{20,})/.exec(texto.trim());
  if (!m) return null;
  const [, cuenta, id] = m;
  // Un .xlsx subido a Drive (no convertido a hoja de Google) se baja tal cual.
  if (/[?&]rtpof=true/.test(texto)) {
    return `https://drive.google.com/uc?export=download&id=${id}${cuenta ? `&authuser=${cuenta}` : ""}`;
  }
  return `https://docs.google.com/spreadsheets/${cuenta ? `u/${cuenta}/` : ""}d/${id}/export?format=xlsx`;
}

// Cada hoja va en su propia ventana.
// En una sola pestaña, pedir la siguiente cancelaría las hojas grandes, que
// Google tarda varios segundos en preparar.
function descargarHojas(empresas) {
  const enlaces = leerEnlaces();
  const bloqueadas = empresas.filter((empresa) =>
    !window.open(enlaceDescarga(enlaces[empresa]), `hoja-${empresa}`));
  if (bloqueadas.length) {
    estadoDescargas(`El navegador bloqueó ${bloqueadas.join(", ")}. Solo la primera vez: en el aviso de la barra de `
      + "direcciones elige permitir siempre las ventanas emergentes de esta página, y vuelve a pulsar el botón.", true);
    return;
  }
  estadoDescargas(`Pedí ${empresas.length === 1 ? "1 archivo" : `${empresas.length} archivos`}; los grandes tardan unos segundos. `
    + "Cuando terminen, arrástralos abajo junto con los del banco. Si queda una ventana "
    + "en blanco, ciérrala cuando el archivo haya bajado; si dice algo, puede ser que Google te pida iniciar sesión.");
}

function estadoDescargas(texto, error = false) {
  const nodo = $("descargas").querySelector(".estado");
  nodo.textContent = texto;
  nodo.classList.toggle("error", error);
}

function mostrarDescargas() {
  const caja = $("descargas");
  const enlaces = leerEnlaces();
  const listas = Object.keys(config.empresas).filter((e) => enlaces[e]);
  caja.innerHTML = "";
  caja.appendChild(el("summary", "", "Descargar las hojas de Google"));

  const acciones = el("div", "acciones-hoja");
  const todas = el("button", "", `Descargar ${listas.length === 1 ? "la hoja" : `las ${listas.length} hojas`}`);
  todas.addEventListener("click", () => descargarHojas(listas));
  if (listas.length) acciones.appendChild(todas);
  caja.append(acciones, el("p", "estado", listas.length ? "" : "Pega una sola vez el enlace de cada hoja y guárdalos."));

  const det = el("details", "enlaces");
  det.open = !listas.length;
  det.appendChild(el("summary", "", `Enlaces (${listas.length} de ${Object.keys(config.empresas).length})`));
  det.appendChild(el("p", "sub", "Copia la dirección de la barra del navegador con la hoja abierta. "
    + "Los enlaces se guardan solo en este navegador."));
  const campos = {};
  for (const empresa of Object.keys(config.empresas)) {
    const fila = el("div", "fila-enlace");
    const etiqueta = el("label");
    const entrada = el("input");
    entrada.type = "url";
    entrada.placeholder = "https://docs.google.com/spreadsheets/d/…";
    entrada.value = enlaces[empresa] || "";
    entrada.addEventListener("input", () => entrada.classList.toggle("mal",
      !!entrada.value.trim() && !enlaceDescarga(entrada.value)));
    etiqueta.append(el("strong", "", empresa), entrada);
    fila.appendChild(etiqueta);
    if (enlaces[empresa]) {
      const una = el("button", "mini", "Descargar solo esta");
      una.addEventListener("click", () => descargarHojas([empresa]));
      fila.appendChild(una);
    }
    campos[empresa] = entrada;
    det.appendChild(fila);
  }
  const guardar = el("button", "", "Guardar enlaces");
  guardar.addEventListener("click", () => {
    const nuevos = {}, vistos = new Map();
    for (const [empresa, entrada] of Object.entries(campos)) {
      const texto = entrada.value.trim();
      if (!texto) continue;
      const enlace = enlaceDescarga(texto);
      if (!enlace) { estadoDescargas(`El enlace de ${empresa} no es de una hoja de Google.`, true); entrada.focus(); return; }
      if (vistos.has(enlace)) { estadoDescargas(`${empresa} y ${vistos.get(enlace)} tienen el mismo enlace.`, true); entrada.focus(); return; }
      vistos.set(enlace, empresa);
      nuevos[empresa] = texto;
    }
    localStorage.setItem(CLAVE_ENLACES, JSON.stringify(nuevos));
    mostrarDescargas();
    caja.open = true;
    avisar("Enlaces guardados.");
  });
  det.appendChild(guardar);
  caja.appendChild(det);
}
