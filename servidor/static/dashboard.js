// dashboard.js - Actualiza el dashboard cada 2 s y envía comandos al ESP32.
"use strict";

const UMBRALES_INICIALES = {            // mismos valores que config.py del ESP32
  clase:  { aviso: 60, alerta: 70, critico: 80 },
  examen: { aviso: 45, alerta: 55, critico: 65 },
};
const ESCALA = { min: 30, max: 110 };   // rango de la barra y del gráfico
const COLOR = { normal: "var(--normal)", aviso: "var(--aviso)", alerta: "var(--alerta)", critico: "var(--critico)" };
const $ = (id) => document.getElementById(id);

let dispositivo = "esp32_01";
let modoActual = "clase";
let formularioTocado = false;

// ---------- utilidades ----------
const fmtHora = (iso) => iso ? new Date(iso).toLocaleString("es-PA", { hour12: false }) : "—";
function fmtUptime(s) {
  if (s == null) return "—";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${m} min` : `${m} min ${s % 60} s`;
}
const pct = (db) => Math.max(0, Math.min(100, (db - ESCALA.min) / (ESCALA.max - ESCALA.min) * 100));

function umbralesDe(disp, modo) {
  const u = { ...UMBRALES_INICIALES[modo] };
  const v = disp?.ultimos_comandos?.cambiar_umbral;       // "examen:45/55/65"
  if (v && v.startsWith(modo + ":")) {
    const [a, b, c] = v.split(":")[1].split("/").map(Number);
    Object.assign(u, { aviso: a, alerta: b, critico: c });
  }
  return u;
}

function mensaje(texto, error = false) {
  const m = $("msg");
  m.textContent = texto;
  m.style.color = error ? "var(--critico)" : "var(--normal)";
  clearTimeout(mensaje.t);
  mensaje.t = setTimeout(() => (m.textContent = ""), 6000);
}

// ---------- estado en vivo ----------
async function actualizar() {
  let datos;
  try {
    const r = await fetch("/api/estado");
    if (r.status === 401) return (location.href = "/login");
    datos = await r.json();
  } catch {
    $("pill-mqtt").className = "pastilla mal";
    $("pill-mqtt").textContent = "servidor sin respuesta";
    return;
  }
  $("pill-mqtt").className = "pastilla " + (datos.modo_demo || datos.mqtt_conectado ? "ok" : "mal");
  $("pill-mqtt").textContent = datos.modo_demo ? "Simulación local" :
    (datos.mqtt_conectado ? "MQTT conectado" : "MQTT desconectado");

  const d = datos.dispositivos.find((x) => x.id === dispositivo) || datos.dispositivos[0];
  if (!d) return;
  dispositivo = d.id;
  const t = d.telemetria || {};
  const reciente = d.recibido && (Date.now() - new Date(d.recibido)) < 10000;
  const online = d.estado === "online" && reciente;

  $("device").textContent = d.id;
  $("ubicacion").textContent = d.ubicacion || "—";
  $("pill-disp").className = "pastilla " + (online ? "ok" : "mal");
  $("pill-disp").textContent = online ? "En línea" : (d.estado === "online" ? "Sin datos recientes" : "Desconectado");
  $("ultima").textContent = fmtHora(d.ultima_conexion);

  modoActual = t.modo || d.modo_bd || modoActual;
  const u = umbralesDe(d, modoActual);
  const nivel = d.estado_alarma || "normal";

  // nivel
  $("db").textContent = online && t.db_promedio != null ? t.db_promedio.toFixed(1) : "—";
  $("dbmax").textContent = t.db_maximo != null ? t.db_maximo.toFixed(1) : "—";
  $("modo").textContent = modoActual;
  $("barra").style.width = online ? pct(t.db_promedio) + "%" : "0";
  $("barra").style.background = COLOR[nivel];
  $("marcas").innerHTML = ["aviso", "alerta", "critico"]
    .map((k) => `<span style="left:${pct(u[k])}%;color:${COLOR[k]}">${u[k]}</span>`).join("");

  // alarma
  $("alarma").textContent = nivel;
  $("alarma").className = "estado-alarma n-" + nivel;
  $("voz").classList.toggle("on", !!(online && t.voz_detectada));
  $("voz").lastElementChild.textContent = online && t.voz_detectada ? "Voz detectada" : "Sin voz";
  $("confirmada").textContent = nivel !== "normal" ? (d.confirmada ? "✔ Confirmada" : "Sin confirmar") : "";
  const armado = t.armado ?? (d.ultimos_comandos?.desarmar && !d.ultimos_comandos?.armar ? false : true);
  $("armado").innerHTML = armado ? "" : '<b style="color:var(--aviso)">DESARMADO</b>';

  // salud
  $("uptime").textContent = fmtUptime(t.uptime_s);
  $("rssi").textContent = t.rssi != null ? t.rssi + " dBm" : "—";
  $("mem").textContent = t.mem_libre != null ? Math.round(t.mem_libre / 1024) + " KB" : "—";
  $("ip").textContent = d.ip_local || "—";

  // formulario: refleja el modo y umbrales actuales hasta que el usuario lo edite
  if (!formularioTocado) {
    $("sel-modo").value = modoActual;
    for (const k of ["aviso", "alerta", "critico"]) $("u-" + k).value = u[k];
  }
  dibujarGrafico(d.historial, u);
}

// ---------- gráfico SVG (sin librerías: funciona sin internet) ----------
function dibujarGrafico(hist, u) {
  const svg = $("grafico");
  const W = svg.clientWidth || 600, H = svg.clientHeight || 220, I = 34, A = 6, B = 18;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const y = (db) => A + (1 - pct(db) / 100) * (H - A - B);
  let s = "";
  for (let v = 40; v <= 100; v += 20)
    s += `<line class="eje" x1="${I}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text x="4" y="${y(v) + 4}">${v}</text>`;
  for (const k of ["aviso", "alerta", "critico"])
    s += `<line x1="${I}" x2="${W}" y1="${y(u[k])}" y2="${y(u[k])}" stroke="${COLOR[k]}" stroke-opacity=".55" stroke-dasharray="6 4"/>`;
  if (hist && hist.length > 1) {
    const t0 = Date.now() - 5 * 60 * 1000;
    const x = (iso) => I + Math.max(0, (new Date(iso) - t0) / (5 * 60 * 1000)) * (W - I);
    const pts = hist.filter((p) => new Date(p[0]) >= t0);
    const linea = (i) => pts.map((p) => `${x(p[0]).toFixed(1)},${y(p[i]).toFixed(1)}`).join(" ");
    s += `<polyline class="max" points="${linea(2)}"/><polyline class="prom" points="${linea(1)}"/>`;
  }
  s += `<text x="${I}" y="${H - 3}">−5 min</text><text x="${W - 30}" y="${H - 3}">ahora</text>`;
  svg.innerHTML = s;
}

// ---------- historial de eventos ----------
async function cargarEventos() {
  try {
    const r = await fetch("/api/eventos?limite=50");
    if (!r.ok) return;
    const ev = await r.json();
    $("eventos").innerHTML = ev.length ? ev.map((e) => `
      <tr><td>${fmtHora(e.fecha_hora)}</td>
      <td class="n-${e.nivel}"><b>${e.nivel}</b></td><td>${e.db.toFixed(1)}</td><td>${e.modo}</td>
      <td>${e.confirmada ? "✔ " + (e.confirmada_por || "") : '<span class="dato">no</span>'}</td></tr>`).join("")
      : '<tr><td colspan="5" class="dato">Sin eventos</td></tr>';
  } catch { /* se reintenta en el próximo ciclo */ }
}

// ---------- comandos ----------
async function enviar(cuerpo) {
  try {
    const r = await fetch("/api/comando", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dispositivo, ...cuerpo }),
    });
    const j = await r.json();
    if (!r.ok) return mensaje(j.error || "Error", true);
    mensaje(j.ok ? `Enviado ${j.comando.comando_id} (${cuerpo.tipo})` : j.aviso, !j.ok);
    formularioTocado = false;
    setTimeout(() => { actualizar(); cargarEventos(); }, 800);
  } catch {
    mensaje("No se pudo contactar al servidor", true);
  }
}

document.querySelectorAll("[data-cmd]").forEach((b) =>
  b.addEventListener("click", () => {
    if (b.dataset.cmd === "desarmar" && !confirm("¿Desarmar el sistema? No generará alarmas.")) return;
    enviar({ tipo: b.dataset.cmd });
  }));

$("btn-modo").addEventListener("click", () => enviar({ tipo: "cambiar_modo", modo: $("sel-modo").value }));
$("btn-umbral").addEventListener("click", () => enviar({
  tipo: "cambiar_umbral", modo: $("sel-modo").value,
  umbrales: { aviso: $("u-aviso").value, alerta: $("u-alerta").value, critico: $("u-critico").value },
  histeresis: $("histeresis").value, sostenido: $("sostenido").value, enfriamiento: $("enfriamiento").value,
}));
document.querySelectorAll(".controles input, .controles select").forEach((el) =>
  el.addEventListener("input", () => (formularioTocado = true)));
$("sel-modo").addEventListener("change", () => {     // al cambiar el modo, muestra sus umbrales
  const u = UMBRALES_INICIALES[$("sel-modo").value];
  for (const k of ["aviso", "alerta", "critico"]) $("u-" + k).value = u[k];
});

const potenciometro = $("potenciometro");
if (potenciometro) {
  let envioNivel;
  potenciometro.addEventListener("input", () => {
    $("valor-potenciometro").textContent = potenciometro.value;
    clearTimeout(envioNivel);
    envioNivel = setTimeout(async () => {
      try {
        const r = await fetch("/api/simulacion", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ db: Number(potenciometro.value) }),
        });
        if (!r.ok) mensaje("No se pudo actualizar el nivel simulado", true);
      } catch {
        mensaje("No se pudo contactar al servidor", true);
      }
    }, 100);
  });
}

document.querySelectorAll("[data-exportar]").forEach((b) =>
  b.addEventListener("click", () => {
    const q = new URLSearchParams({ desde: $("desde").value, hasta: $("hasta").value });
    location.href = `/exportar/${b.dataset.exportar}.csv?${q}`;
  }));

const hoy = new Date().toISOString().slice(0, 10);
$("desde").value = hoy; $("hasta").value = hoy;

actualizar(); cargarEventos();
setInterval(actualizar, 2000);
setInterval(cargarEventos, 5000);
