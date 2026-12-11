"use strict";

/* ================= Yordamchilar ================= */
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

function el(teg, sinf, matn) {
  const e = document.createElement(teg);
  if (sinf) e.className = sinf;
  if (matn != null) e.textContent = matn;
  return e;
}
function ikonka(nom) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", "#i-" + nom);
  svg.appendChild(use);
  return svg;
}
// Brauzerlar o'zbekcha oy nomlarini har xil (ba'zan "M12") chiqaradi, shuning uchun o'zimiz yozamiz
const OYLAR = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"];
const ikki = (n) => String(n).padStart(2, "0");
const soatMinut = (iso) => {
  if (!iso) return "";
  const d = new Date(iso);
  return `${ikki(d.getHours())}:${ikki(d.getMinutes())}`;
};
const sana = (iso) => {
  const d = new Date(iso);
  return `${d.getDate()}-${OYLAR[d.getMonth()]}, ${soatMinut(iso)}`;
};
const davomiylik = (s) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const soniya = (ms) => (ms ? (ms / 1000).toFixed(1).replace(".", ",") + " s" : "—");

// Ruscha gaplashgan mijoz va suhbat belgisi
function tilBelgisi() {
  const b = el("span", "til-belgi", "RU");
  b.title = "Ruscha gaplashgan";
  return b;
}

function bildir(matn, turi = "") {
  const b = el("div", "bildirishnoma " + turi, matn);
  $("#bildirishnomalar").appendChild(b);
  setTimeout(() => b.remove(), turi === "xato" ? 6000 : 3000);
}

async function api(yol, opts = {}) {
  const r = await fetch(yol, { headers: { "Content-Type": "application/json" }, ...opts });
  if (r.status === 401) {  // sessiya tugagan: kirish sahifasiga, keyin shu joyga qaytadi
    location.href = "/kirish?keyin=" + encodeURIComponent(location.pathname + location.hash);
    throw new Error("Qaytadan kiring");
  }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Server xatosi: ${r.status}`);
  return r.json();
}

/* ================= Holat ================= */
const H = {
  ws: null,
  qongiroqId: null,
  boshlangan: 0,
  taymer: null,
  navbat: [],
  xizmat: { gemini: false, stt: false, tts: false },
  sozlama: {},
  mijozSoni: 0,
  kechikishlar: [],
  audioCtx: null,
  darajaManba: null,   // AnalyserNode (mikrofon yoki ijro) — shar shu bo'yicha "nafas oladi"
  serverHolat: "tayyor",
  // Ijro: javob gapma-gap keladi va uzluksiz navbat bilan ijro etiladi
  ijroManbalar: new Set(),
  ijroOxiri: 0,
  ijroZanjir: Promise.resolve(),
  ijroAnaliz: null,
  ijroEtilmoqda: false,
  audioN: 0,           // kelayotgan audio baytlari qaysi javobga tegishli
  oxirgiN: 0,          // eng so'nggi javob raqami
  bekorN: -1,          // shu raqamgacha bo'lgan javoblar audiosi tashlanadi (mijoz operatorni bo'ldi)
  oxirgiAudio: null,   // { n, bufs } — "Qayta eshitish" uchun
  // Mikrofon
  mik: null,
  mikOchilmoqda: null,
  ishchiYuklandi: false,
  yozuvchi: null,      // qo'lda yozish (tugma/probel): { kadrlar }
  avto: localStorage.getItem("avtoTinglash") !== "0",
  pauza: false,
  probel: false,
  yakun: null,         // server qo'ng'iroqni tugatishni so'radi: oxirgi gap eshittirilgach tugatiladi
  jimlikTaymer: null,
  // Gemini Live: mikrofon ovozi uzluksiz oqim bo'lib ketadi, AI ovozi PCM bo'laklarida keladi
  live: false,
  liveQoldiq: new Float32Array(0), // 16 kHz ga o'tkazishda kadrlar chegarasida qolgan namunalar
};

const LIVE_KIRISH_HZ = 16000;
const LIVE_CHIQISH_HZ = 24000;
const LIVE_JIMLIK_MS = 600; // shuncha jimlik — mijoz gapini tugatdi
// Yaqin ovoz filtri: mijoz ovozining odatiy darajasi o'rganiladi, undan ancha past ovoz (televizor,
// yondagi odamlar) gap hisoblanmaydi
const YAQIN_KARRA = 0.25;
const YAQIN_MAKS = 0.08;

const JIMLIK_MS = 10000; // qo'l bo'sh rejimda mijoz shuncha jim qolsa, operator "Meni eshityapsizmi?" deydi

// Ovoz faolligini aniqlash (VAD) holati: qo'l bo'sh rejimda mijoz gapini o'zi kesib oladi
const V = { shovqin: 0.004, mijozDaraja: 0, choqqi: 0, kalibrMs: 0, nutq: false, yuqoriMs: 0, pastMs: 0, nutqMs: 0, oldingi: [], kadrlar: [] };

const HOLAT_MATNI = {
  kutish: "Qo'ng'iroq boshlanmagan",
  ulanmoqda: "Ulanmoqda…",
  tayyor: "Tinglashga tayyor",
  eshitmoqda: "Gapiravering, tinglayapman",
  tinglayapti: "Sizni tinglayapman…",
  tanimoqda: "Nutq matnga o'girilmoqda…",
  oylayapti: "Javob tayyorlanmoqda…",
  ovozlashtirmoqda: "Javob ovozlashtirilmoqda…",
  gapiryapti: "Operator gapiryapti",
  pauza: "Mikrofon to'xtatib turilibdi",
};

const avtoFaolmi = () => !!H.mik && (H.live || (H.avto && H.xizmat.stt));

/** Sahnadagi holat, shar va mikrofon tugmasini joriy holatga moslaydi. */
function holatniYangila() {
  let holat;
  if (!H.ws) holat = "kutish";
  else if (!H.qongiroqId) holat = "ulanmoqda";
  else if (H.yozuvchi || V.nutq) holat = "tinglayapti";
  else if (H.ijroEtilmoqda) holat = "gapiryapti";
  else if (H.serverHolat !== "tayyor") holat = H.serverHolat;
  else if (avtoFaolmi()) holat = H.pauza ? "pauza" : "eshitmoqda";
  else holat = "tayyor";
  $("#sahna").dataset.holat = holat;
  $("#holatMatn").textContent = HOLAT_MATNI[holat] || holat;
  jimlikniKuzat(holat === "eshitmoqda");
  yozishBelgisi(holat === "oylayapti" || holat === "tanimoqda");

  const mikEshitadi = H.mik && (H.yozuvchi || (avtoFaolmi() && !H.pauza));
  H.darajaManba = H.ijroEtilmoqda ? H.ijroAnaliz : mikEshitadi ? H.mik.analiz : null;
  mikTugmasiniYangila();
}

function jimlikniKuzat(tinglanmoqda) {
  if (!tinglanmoqda || H.yakun) {
    clearTimeout(H.jimlikTaymer);
    H.jimlikTaymer = null;
  } else if (!H.jimlikTaymer) {
    H.jimlikTaymer = setTimeout(() => {
      H.jimlikTaymer = null;
      if ($("#sahna").dataset.holat === "eshitmoqda" && H.ws?.readyState === WebSocket.OPEN) {
        H.ws.send(JSON.stringify({ type: "jimlik" }));
      }
    }, JIMLIK_MS);
  }
}

/** Server tugatishni so'ragan bo'lsa va operator gapini tugatgan bo'lsa, qo'ng'iroqni yopadi. */
function yakunniTekshir() {
  if (!H.yakun || !H.ws || H.ijroEtilmoqda) return;
  const sabab = H.yakun;
  setTimeout(() => {
    if (H.yakun !== sabab || !H.ws || H.ijroEtilmoqda) return;
    H.yakun = null;
    bildir(sabab === "jimlik" ? "Mijoz javob bermadi, qo'ng'iroq yakunlandi." : "Mijoz xayrlashdi, qo'ng'iroq yakunlandi.");
    qongiroqTugat();
  }, 700);
}

function mikTugmasiniYangila() {
  const t = $("#mikTugma");
  let bosilgan = false;
  let matn = "Gapirish";
  if (H.yozuvchi) [bosilgan, matn] = [true, "Yuborish"];
  else if (H.ws && avtoFaolmi()) [bosilgan, matn] = H.pauza ? [false, "Tinglash"] : [true, "To'xtatib turish"];
  t.setAttribute("aria-pressed", String(bosilgan));
  t.lastElementChild.textContent = matn;
}

function izohniYangila() {
  const avto = H.avto && H.xizmat.stt;
  $("#avtoAlmash").checked = avto || H.live;
  $("#avtoAlmash").disabled = !H.xizmat.stt || H.live;
  $("#sahnaIzoh").innerHTML = H.live
    ? "Jonli rejim: shunchaki gapiring, AI darhol javob beradi. Uni gapirayotganda ham bo'lishingiz mumkin. Quloqchin bilan eng yaxshi ishlaydi."
    : avto
    ? "Shunchaki gapiring: jim bo'lsangiz, javob o'zi keladi. Operatorni bo'lish uchun gapirib yuboring. Quloqchin bilan eng yaxshi ishlaydi."
    : "Gapirish uchun tugmani bosing yoki <kbd>Probel</kbd>ni bosib turing.";
}

/* ================= Router ================= */
const SAHIFALAR = ["qongiroq", "mijozlar", "murojaatlar", "tarix", "hisobot", "mahsulotlar", "crm", "bilim", "xodimlar"];
const adminmi = () => H.men?.rol === "admin";

function router() {
  const [nom, idMatn] = (location.hash.replace("#/", "") || "qongiroq").split("/");
  let sahifa = SAHIFALAR.includes(nom) ? nom : "qongiroq";
  if (sahifa === "xodimlar" && !adminmi()) sahifa = "qongiroq";
  const id = Number(idMatn) || null;
  SAHIFALAR.forEach((s) => ($("#sahifa-" + s).hidden = s !== sahifa));
  $$(".menyu a").forEach((a) =>
    a.dataset.sahifa === sahifa ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")
  );
  if (sahifa === "tarix") tarixniYukla(id);
  if (sahifa === "bilim") bilimniYukla();
  if (sahifa === "mijozlar") mijozlarSahifasi(id);
  if (sahifa === "murojaatlar") murojaatlarSahifasi();
  if (sahifa === "mahsulotlar") mahsulotlarSahifasi();
  if (sahifa === "hisobot") hisobotSahifasi();
  if (sahifa === "crm") crmSahifasi();
  if (sahifa === "xodimlar") xodimlarSahifasi();
  murojaatHisobiniYangila();
}
window.addEventListener("hashchange", router);

function crmSahifasi() {
  const url = H.xizmat.crm_url || `${location.protocol}//${location.hostname}:8002`;
  const freym = $("#crmFreym");
  const havola = $("#crmTashqiHavola");
  if (havola) havola.href = url;
  if (freym && !freym.dataset.yuklangan) {
    freym.src = url;
    freym.dataset.yuklangan = "1";
  }
}

/* ================= Xizmatlar holati ================= */
async function xizmatlarniYukla() {
  try {
    H.xizmat = await api("/api/holat");
    H.sozlama = await api("/api/sozlamalar");
  } catch {
    return;
  }
  for (const li of $$("#xizmatlar li")) {
    const bor = !!H.xizmat[li.dataset.x];
    li.classList.toggle("bor", bor);
    li.classList.toggle("yoq", !bor);
    li.title = bor ? "Ulangan" : "Ulanmagan: .env faylini to'ldiring";
  }
  $("#modelNomi").textContent = H.xizmat.model || "";
  $("#ttsAlmash").checked = H.xizmat.tts;
  izohniYangila();
}

/* ================= Telefondan sinov (Zoiper) ================= */
// Mac'ning Wi-Fi manzili qayta ulanganda o'zgaradi: Zoiper'ga yoziladigan hozirgi manzilni ko'rsatib turamiz
async function sipniYangila() {
  let s;
  try {
    s = await api("/api/sip");
  } catch {
    return;
  }
  $("#sipBolim").hidden = !s.yoqilgan;
  if (!s.yoqilgan) return;
  $("#sipManzil").textContent = s.manzil;
  const yangi = s.royxatdan_s !== null && s.royxatdan_s < 600;
  const matn = yangi
    ? `Telefon ulangan (${s.telefon_ip}), ${s.oxirgi_aloqa_s} s oldin aloqada bo'ldi`
    : s.oxirgi_aloqa_s !== null
      ? `Telefon ${s.oxirgi_aloqa_s} s oldin yozgan, lekin ro'yxatdan o'tmagan. Zoiper'da manzilni tekshiring`
      : "Telefon hali ulanmagan. Zoiper'ga yuqoridagi manzilni yozing";
  $("#sipHolat").classList.toggle("bor", yangi);
  $("#sipHolat").lastElementChild.textContent = matn;
}
$("#sipNusxa").addEventListener("click", () => {
  navigator.clipboard?.writeText($("#sipManzil").textContent).then(() => bildir("Manzil nusxalandi", "ok"));
});
sipniYangila();
setInterval(sipniYangila, 5000);

/* ================= Qo'ng'iroq ================= */
function audioCtx() {
  if (!H.audioCtx) H.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  if (H.audioCtx.state === "suspended") H.audioCtx.resume();
  return H.audioCtx;
}

function qongiroqBoshla() {
  if (H.ws) return;
  audioCtx();
  $("#xabarlar").replaceChildren();
  H.mijozSoni = 0;
  H.kechikishlar = [];
  H.serverHolat = "tayyor";
  H.oxirgiN = 0;
  H.bekorN = -1;
  H.pauza = false;
  H.yakun = null;
  H.live = false;
  H.liveQoldiq = new Float32Array(0);
  H.liveFaza = 0;
  V.mijozDaraja = 0; // har qo'ng'iroqda mijoz ovozi qaytadan o'rganiladi
  olchovlarniYangila();

  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ovoz = $("#ttsAlmash").checked ? 1 : 0;
  const ws = new WebSocket(`${proto}://${location.host}/ws/call?ovoz=${ovoz}&live=1`);
  ws.binaryType = "arraybuffer";
  H.ws = ws;

  ws.onmessage = (e) => {
    if (!(e.data instanceof ArrayBuffer)) return serverXabari(JSON.parse(e.data));
    if (H.live) liveOvozKeldi(e.data);
    else audioKeldi(e.data);
  };
  ws.onclose = () => {
    if (H.ws === ws) qongiroqYopildi();
  };
  ws.onerror = () => bildir("Server bilan aloqa uzildi. Server ishlayotganini tekshiring.", "xato");

  const t = $("#qongiroqTugma");
  t.classList.replace("asosiy", "tugatish");
  t.lastElementChild.textContent = "Qo'ng'iroqni tugatish";
  holatniYangila();

  // Qo'l bo'sh rejimda mikrofon darhol ochiladi: mijoz salomlashuvdan keyin shunchaki gapiradi
  if (H.avto && H.xizmat.stt) mikrofonniOch().catch(mikXatosi);
}

function qongiroqTugat() {
  const ws = H.ws;
  const saqlanadi = H.mijozSoni > 0;
  qongiroqYopildi();
  ws?.close();
  if (saqlanadi) {
    bildir("Qo'ng'iroq saqlandi. AI uni tahlil qilib, mijoz va murojaatni CRM'ga yozadi.");
    setTimeout(murojaatHisobiniYangila, 5000);
  }
}

function qongiroqYopildi() {
  H.ws = null;
  H.qongiroqId = null;
  H.live = false;
  H.navbat = [];
  H.yozuvchi = null;
  clearInterval(H.taymer);
  ijroniToxtat();
  mikrofonniYop();
  const t = $("#qongiroqTugma");
  t.classList.replace("tugatish", "asosiy");
  t.lastElementChild.textContent = "Qo'ng'iroqni boshlash";
  holatniYangila();
}

function yubor(payload) {
  H.yakun = null; // mijoz yana gapirdi: qo'ng'iroq davom etadi
  if (!H.ws) qongiroqBoshla();
  if (H.qongiroqId && H.ws.readyState === WebSocket.OPEN) H.ws.send(payload);
  else H.navbat.push(payload);
}

function serverXabari(m) {
  switch (m.type) {
    case "boshlandi":
      H.qongiroqId = m.qongiroq_id;
      if (m.live) {
        H.live = true;
        mikrofonniOch().catch(mikXatosi); // jonli rejimda mikrofon doim ochiq
        izohniYangila();
      }
      H.boshlangan = Date.now();
      $("#taymer").textContent = "00:00";
      clearInterval(H.taymer);
      H.taymer = setInterval(() => ($("#taymer").textContent = davomiylik((Date.now() - H.boshlangan) / 1000)), 500);
      holatniYangila();
      H.navbat.splice(0).forEach((p) => H.ws.send(p));
      break;
    case "holat":
      H.serverHolat = m.holat;
      holatniYangila();
      break;
    case "stt":
      H.mijozSoni++;
      xabarChiz($("#xabarlar"), m.xabar);
      olchovlarniYangila();
      break;
    case "javob_qism": // javob matni gapma-gap: birinchi gap darhol ko'rinadi
      H.oxirgiN = Math.max(H.oxirgiN, m.n);
      if (m.n > H.bekorN) xabarChiz($("#xabarlar"), { rol: "operator", matn: m.matn, vaqt: new Date().toISOString() }, m.n, true);
      break;
    case "javob":
      H.oxirgiN = Math.max(H.oxirgiN, m.n ?? 0);
      xabarChiz($("#xabarlar"), m.xabar, m.n);
      if (m.xabar.kechikish_ms) H.kechikishlar.push(m.xabar.kechikish_ms);
      olchovlarniYangila();
      break;
    case "audio":
      H.audioN = m.n ?? 0;
      H.oxirgiN = Math.max(H.oxirgiN, H.audioN);
      break;
    case "yakun":
      H.yakun = m.sabab || "xayrlashuv";
      holatniYangila();
      // Live: xayrlashuv ovozi funksiya chaqiruvidan keyin ham kelishi mumkin — biroz kutamiz
      if (H.live) setTimeout(yakunniTekshir, 1500);
      else H.ijroZanjir.then(yakunniTekshir); // oxirgi gap dekodlanib, ijro boshlangach tekshiriladi
      break;
    case "bolindi": // Live: mijoz AI'ni bo'ldi — eshittirilmagan ovoz tashlanadi
      H.yakun = null;
      ijroniToxtat();
      break;
    case "rejim": // Live aloqasi uzildi: oddiy rejimga o'tildi
      H.live = !!m.live;
      if (!H.live) {
        ijroniToxtat();
        bildir("Jonli aloqa uzildi, oddiy rejimga o'tildi");
        if (!(H.avto && H.xizmat.stt)) mikrofonniYop();
      }
      izohniYangila();
      holatniYangila();
      break;
    case "tanilmadi":
      // Qo'l bo'sh rejimda bu odatda shovqin: suhbatni buzmaymiz
      if (!avtoFaolmi()) xatoChiz("Ovoz tanilmadi. Mikrofonga yaqinroq gapirib, qayta urinib ko'ring");
      break;
    case "xato":
      xatoChiz(m.text);
      break;
  }
}

function olchovlarniYangila() {
  const k = H.kechikishlar;
  $("#olXabar").textContent = H.mijozSoni;
  $("#olKechikish").textContent = k.length ? soniya(k.reduce((a, b) => a + b, 0) / k.length) : "—";
  $("#olOxirgi").textContent = k.length ? soniya(k[k.length - 1]) : "—";
}

/* ================= Xabarlarni chizish ================= */
/** n berilsa, shu javobning mavjud pufakchasi yangilanadi (javob gapma-gap keladi). */
function xabarChiz(ro, x, n = null, jonli = false) {
  $(".bosh-holat", ro)?.remove();
  yozishBelgisi(false);
  const mijoz = x.rol === "mijoz";
  const li = el("li", "xabar " + (mijoz ? "mijoz" : "operator") + (jonli ? " jonli" : ""));
  const kim = el("div", "kim");
  if (x.manba === "ovoz" && mijoz) kim.appendChild(ikonka("mic"));
  kim.appendChild(el("span", "", mijoz ? "Mijoz" : H.sozlama.operator_ismi || "Operator"));
  kim.appendChild(el("span", "", soatMinut(x.vaqt)));
  if (!mijoz && x.kechikish_ms) kim.appendChild(el("span", "tezlik", soniya(x.kechikish_ms)));
  li.append(kim, el("div", "tana", x.matn));

  const eski = n != null ? $(`.xabar.operator[data-n="${n}"]`, ro) : null;
  if (n != null) li.dataset.n = n;
  if (eski) eski.replaceWith(li);
  else ro.appendChild(li);
  ro.scrollTop = ro.scrollHeight;
  return li;
}

function xatoChiz(matn) {
  yozishBelgisi(false);
  const ro = $("#xabarlar");
  $(".bosh-holat", ro)?.remove();
  const li = el("li", "xabar xato");
  li.appendChild(el("div", "tana", matn));
  ro.appendChild(li);
  ro.scrollTop = ro.scrollHeight;
}

function yozishBelgisi(kor) {
  const ro = $("#xabarlar");
  let b = $("#yozmoqda", ro);
  if (!kor) return b?.remove();
  if (b) return;
  b = el("li", "xabar operator");
  b.id = "yozmoqda";
  const n = el("span", "yozish-nuqtalar");
  n.setAttribute("aria-label", "Operator javob yozmoqda");
  n.append(el("i"), el("i"), el("i"));
  b.appendChild(n);
  ro.appendChild(b);
  ro.scrollTop = ro.scrollHeight;
}

/* ================= Audio ijro ================= */
// Javob gapma-gap WAV bo'laklarida keladi. Har bir bo'lak oldingisi tugagan zahoti (uzilishsiz) boshlanadi.
function ijroAnalizi() {
  if (!H.ijroAnaliz) {
    const ctx = audioCtx();
    H.ijroAnaliz = ctx.createAnalyser();
    H.ijroAnaliz.fftSize = 512;
    H.ijroAnaliz.connect(ctx.destination);
  }
  return H.ijroAnaliz;
}

function audioKeldi(buf) {
  const n = H.audioN;
  if (n <= H.bekorN) return; // mijoz bu javobni bo'lgan
  if (H.oxirgiAudio?.n !== n) H.oxirgiAudio = { n, bufs: [] };
  H.oxirgiAudio.bufs.push(buf);
  $("#qaytaTugma").disabled = false;
  ijroNavbatiga(buf, n);
}

function ijroNavbatiga(buf, n) {
  // Dekodlash asinxron: zanjir bo'laklar tartibini saqlaydi
  H.ijroZanjir = H.ijroZanjir.then(async () => {
    if (n <= H.bekorN) return;
    const ctx = audioCtx();
    let audioBuf;
    try {
      audioBuf = await ctx.decodeAudioData(buf.slice(0));
    } catch {
      bildir("Audio javobni ijro etib bo'lmadi", "xato");
      return;
    }
    if (n <= H.bekorN) return;
    const src = ctx.createBufferSource();
    src.buffer = audioBuf;
    src.connect(ijroAnalizi());
    const boshlanish = Math.max(ctx.currentTime + 0.03, H.ijroOxiri);
    H.ijroOxiri = boshlanish + audioBuf.duration;
    H.ijroManbalar.add(src);
    src.onended = () => {
      H.ijroManbalar.delete(src);
      if (!H.ijroManbalar.size) {
        H.ijroEtilmoqda = false;
        holatniYangila();
        yakunniTekshir();
      }
    };
    src.start(boshlanish);
    H.ijroEtilmoqda = true;
    holatniYangila();
  });
}

/** Live: AI ovozining 24 kHz PCM bo'lagi — oldingisi tugagan zahoti uzilishsiz ijro etiladi. */
function liveOvozKeldi(buf) {
  if (V.nutq) return; // mijoz gapiryapti: AI bo'lingan
  const ctx = audioCtx();
  const pcm = new Int16Array(buf);
  if (!pcm.length) return;
  const audioBuf = ctx.createBuffer(1, pcm.length, LIVE_CHIQISH_HZ);
  const kanal = audioBuf.getChannelData(0);
  for (let i = 0; i < pcm.length; i++) kanal[i] = pcm[i] / 0x8000;
  const src = ctx.createBufferSource();
  src.buffer = audioBuf;
  src.connect(ijroAnalizi());
  // Birinchi bo'lak biroz kechiktiriladi: tarmoqdagi tebranishda ovoz uzilib qolmasin
  const boshlanish = Math.max(ctx.currentTime + (H.ijroManbalar.size ? 0.01 : 0.08), H.ijroOxiri);
  H.ijroOxiri = boshlanish + audioBuf.duration;
  H.ijroManbalar.add(src);
  src.onended = () => {
    H.ijroManbalar.delete(src);
    if (!H.ijroManbalar.size) {
      H.ijroEtilmoqda = false;
      holatniYangila();
      yakunniTekshir();
    }
  };
  src.start(boshlanish);
  if (!H.ijroEtilmoqda) {
    H.ijroEtilmoqda = true;
    holatniYangila();
  }
}

/** 7 kHz past chastota filtri (Hamming oynali sinc): 16 kHz ga o'tishda ovoz buzilmasin. */
let LIVE_FIR = null;
function liveFir(sr) {
  if (LIVE_FIR?.sr === sr) return LIVE_FIR.t;
  const N = 47, fc = 7000 / sr, t = new Float32Array(N);
  let yig = 0;
  for (let i = 0; i < N; i++) {
    const m = i - (N - 1) / 2;
    const sinc = m === 0 ? 2 * fc : Math.sin(2 * Math.PI * fc * m) / (Math.PI * m);
    t[i] = sinc * (0.54 - 0.46 * Math.cos((2 * Math.PI * i) / (N - 1)));
    yig += t[i];
  }
  for (let i = 0; i < N; i++) t[i] /= yig;
  LIVE_FIR = { sr, t };
  return t;
}

/** Live: mikrofon kadri (Float32, ctx.sampleRate) -> 16 kHz Int16 PCM. Holat kadrlar orasida saqlanadi. */
function livePcm(kadr) {
  const sr = audioCtx().sampleRate;
  const t = liveFir(sr);
  const N = t.length;
  if (H.liveQoldiq.length !== N - 1) H.liveQoldiq = new Float32Array(N - 1);
  const x = new Float32Array(N - 1 + kadr.length);
  x.set(H.liveQoldiq);
  x.set(kadr, N - 1);
  H.liveQoldiq = x.slice(kadr.length);
  const r = sr / LIVE_KIRISH_HZ;
  const chiq = [];
  let p = H.liveFaza || 0;
  for (; p < kadr.length; p += r) {
    const k = Math.floor(p);
    let y = 0;
    for (let i = 0; i < N; i++) y += t[i] * x[k + i];
    y = Math.max(-1, Math.min(1, y));
    chiq.push(y < 0 ? y * 0x8000 : y * 0x7fff);
  }
  H.liveFaza = p - kadr.length;
  return Int16Array.from(chiq).buffer;
}

function ijroniToxtat() {
  for (const src of H.ijroManbalar) {
    src.onended = null;
    try {
      src.stop();
    } catch {}
  }
  H.ijroManbalar.clear();
  H.ijroOxiri = 0;
  H.ijroEtilmoqda = false;
  holatniYangila();
}

/** Mijoz operator gapirayotganda (yoki javob tayyorlanayotganda) gapira boshladi. */
function operatorniBol() {
  H.yakun = null; // mijoz xayrlashuvdan keyin ham gapirsa, qo'ng'iroq davom etadi
  const javobTayyorlanmoqda = ["oylayapti", "ovozlashtirmoqda"].includes(H.serverHolat);
  if (!H.ijroEtilmoqda && !javobTayyorlanmoqda) return;
  H.bekorN = H.oxirgiN;
  ijroniToxtat();
  $$("#xabarlar .jonli").forEach((li) => li.classList.remove("jonli"));
  // Server qolgan gaplarni ovozlashtirmasin (vaqt va kredit tejaladi)
  if (javobTayyorlanmoqda && H.ws?.readyState === WebSocket.OPEN) H.ws.send(JSON.stringify({ type: "toxta" }));
}

/* ================= Mikrofon ================= */
// AudioWorklet mikrofondan xom PCM kadrlarini (~21 ms) beradi: MediaRecorder kodlash/dekodlashsiz, tezroq
const ISHCHI_KODI = `
class Yozuvchi extends AudioWorkletProcessor {
  constructor() { super(); this.b = new Float32Array(1024); this.i = 0; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) for (let k = 0; k < ch.length; k++) {
      this.b[this.i++] = ch[k];
      if (this.i === this.b.length) { this.port.postMessage(this.b); this.b = new Float32Array(1024); this.i = 0; }
    }
    return true;
  }
}
registerProcessor("yozuvchi", Yozuvchi);`;

function mikrofonniOch() {
  if (H.mik) return Promise.resolve(H.mik);
  if (H.mikOchilmoqda) return H.mikOchilmoqda;
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) {
    return Promise.reject(new Error("qollanmaydi"));
  }
  H.mikOchilmoqda = (async () => {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    const ctx = audioCtx();
    if (!H.ishchiYuklandi) {
      const url = URL.createObjectURL(new Blob([ISHCHI_KODI], { type: "application/javascript" }));
      await ctx.audioWorklet.addModule(url);
      URL.revokeObjectURL(url);
      H.ishchiYuklandi = true;
    }
    const manba = ctx.createMediaStreamSource(stream);
    const analiz = ctx.createAnalyser();
    analiz.fftSize = 512;
    const tugun = new AudioWorkletNode(ctx, "yozuvchi");
    const jim = ctx.createGain(); // ishchi ishlashi uchun grafga ulanadi, lekin ovoz chiqmaydi
    jim.gain.value = 0;
    manba.connect(analiz);
    manba.connect(tugun).connect(jim).connect(ctx.destination);
    tugun.port.onmessage = (e) => kadrKeldi(e.data);
    H.mik = { stream, manba, tugun, jim, analiz };
    vadniTozala();
    V.kalibrMs = 400; // dastlabki lahzalarda xona shovqini o'lchanadi
    if (!H.ws) mikrofonniYop(); // ochilguncha qo'ng'iroq tugatilgan bo'lsa
    holatniYangila();
    return H.mik;
  })().finally(() => (H.mikOchilmoqda = null));
  return H.mikOchilmoqda;
}

function mikrofonniYop() {
  const m = H.mik;
  if (!m) return;
  H.mik = null;
  m.tugun.port.onmessage = null;
  m.manba.disconnect();
  m.tugun.disconnect();
  m.jim.disconnect();
  m.stream.getTracks().forEach((t) => t.stop());
  vadniTozala();
}

function mikXatosi(e) {
  if (e?.message === "qollanmaydi") bildir("Bu brauzer ovoz yozishni qo'llamaydi. Chrome, Edge yoki Safari'ning yangi versiyasidan foydalaning.", "xato");
  else bildir("Mikrofonga ruxsat berilmadi. Brauzer manzil satridagi belgidan ruxsat bering.", "xato");
  holatniYangila();
}

function kadrKeldi(kadr) {
  if (H.live) {
    if (!H.qongiroqId || H.pauza || H.ws?.readyState !== WebSocket.OPEN) return;
    liveVad(kadr, livePcm(kadr));
    return;
  }
  if (H.yozuvchi) {
    H.yozuvchi.kadrlar.push(kadr);
    return;
  }
  if (H.qongiroqId && avtoFaolmi() && !H.pauza) vadKadr(kadr);
}

/* ---- Qo'l bo'sh rejim: nutq boshlanishi va tugashini aniqlash (VAD) ---- */
const VAD = {
  boshlashMs: 160,   // shuncha davom etgan ovoz — nutq boshlandi
  bolishMs: 300,     // operator gapirayotganda bo'lish uchun uzoqroq (aks-sado tufayli adashmaslik)
  jimlikMs: 750,     // shuncha jimlik — mijoz gapini tugatdi
  oldinMs: 350,      // nutq boshidan oldingi qism ham qo'shiladi (birinchi bo'g'in kesilmasin)
  minNutqMs: 250,    // bundan qisqasi (taqillash) yuborilmaydi; "Xayr!" ~0,3 s
  maksMs: 25000,
  minChegara: 0.012,
  ijroChegara: 0.06,
  liveIjroChegara: 0.035,
};

function vadniTozala() {
  Object.assign(V, { nutq: false, yuqoriMs: 0, pastMs: 0, nutqMs: 0, oldingi: [], kadrlar: [] });
}

/**
 * Live: gap qachon boshlanib, qachon tugaganini o'zimiz aniqlaymiz va serverga aytamiz.
 * Gemini'ga faqat mijoz gapi (va undan oldingi 350 ms) yuboriladi; jimlikda hech narsa ketmaydi.
 */
function liveVad(kadr, pcm) {
  const ms = (kadr.length / audioCtx().sampleRate) * 1000;
  let yig = 0;
  for (let i = 0; i < kadr.length; i++) yig += kadr[i] * kadr[i];
  const rms = Math.sqrt(yig / kadr.length);

  if (V.kalibrMs > 0) {
    V.kalibrMs -= ms;
    V.shovqin += (rms - V.shovqin) * 0.2;
    return;
  }
  const ijroda = H.ijroEtilmoqda;
  // AI ovozini brauzerning aks-sado o'chirgichi olib tashlaydi, shuning uchun bo'lish chegarasi pastroq
  let chegara = Math.max(V.shovqin * 3.5, ijroda ? VAD.liveIjroChegara : VAD.minChegara);
  if (!V.nutq && V.mijozDaraja) chegara = Math.max(chegara, Math.min(V.mijozDaraja * YAQIN_KARRA, YAQIN_MAKS));

  if (!V.nutq) {
    V.oldingi.push(pcm);
    while (V.oldingi.length * ms > VAD.oldinMs) V.oldingi.shift();
    // Qisqa so'zlarda bo'g'inlar 100-140 ms: ular orasidagi pauzada hisob sekin kamayadi
    if (rms > chegara) V.yuqoriMs += ms;
    else if (rms < chegara * 0.5) V.yuqoriMs = Math.max(0, V.yuqoriMs - ms * 0.4);
    if (V.yuqoriMs >= (ijroda ? VAD.bolishMs : VAD.boshlashMs)) {
      Object.assign(V, { nutq: true, yuqoriMs: 0, pastMs: 0, nutqMs: 0, choqqi: rms });
      H.yakun = null;
      ijroniToxtat(); // AI gapirayotgan bo'lsa, darhol jim bo'ladi
      H.ws.send(JSON.stringify({ type: "nutq", holat: "boshlandi" }));
      V.oldingi.forEach((b) => H.ws.send(b));
      V.oldingi = [];
      clearTimeout(H.jimlikTaymer);
      H.jimlikTaymer = null;
      holatniYangila();
      return;
    }
    if (!ijroda) V.shovqin = Math.max(0.001, V.shovqin + (rms - V.shovqin) * (rms < V.shovqin ? 0.1 : 0.01));
    return;
  }

  H.ws.send(pcm);
  V.nutqMs += ms;
  V.choqqi = Math.max(V.choqqi, rms);
  V.pastMs = rms > chegara * 0.5 ? 0 : V.pastMs + ms;
  if (V.pastMs >= LIVE_JIMLIK_MS || V.nutqMs >= VAD.maksMs) {
    H.ws.send(JSON.stringify({ type: "nutq", holat: "tugadi" }));
    if (V.nutqMs - V.pastMs > 600) V.mijozDaraja = V.mijozDaraja ? V.mijozDaraja * 0.7 + V.choqqi * 0.3 : V.choqqi;
    vadniTozala();
    holatniYangila();
  }
}

function vadKadr(kadr) {
  const ms = (kadr.length / audioCtx().sampleRate) * 1000;
  let yig = 0;
  for (let i = 0; i < kadr.length; i++) yig += kadr[i] * kadr[i];
  const rms = Math.sqrt(yig / kadr.length);

  if (V.kalibrMs > 0) {
    V.kalibrMs -= ms;
    V.shovqin += (rms - V.shovqin) * 0.2;
    return;
  }
  const ijroda = H.ijroEtilmoqda;
  const chegara = Math.max(V.shovqin * 3.5, ijroda ? VAD.ijroChegara : VAD.minChegara);

  if (!V.nutq) {
    V.oldingi.push(kadr);
    while (V.oldingi.length * ms > VAD.oldinMs) V.oldingi.shift();
    // Bo'g'inlar orasidagi qisqa pasayishlar hisobni nolga tushirmaydi, faqat sekin kamaytiradi
    if (rms > chegara) V.yuqoriMs += ms;
    else if (rms < chegara * 0.5) V.yuqoriMs = Math.max(0, V.yuqoriMs - ms);
    if (V.yuqoriMs >= (ijroda ? VAD.bolishMs : VAD.boshlashMs)) {
      nutqBoshlandi(ms);
      return;
    }
    // Xona shovqini darajasini kuzatamiz: pasayishiga tez, ko'tarilishiga sekin moslashadi
    if (!ijroda) V.shovqin = Math.max(0.001, V.shovqin + (rms - V.shovqin) * (rms < V.shovqin ? 0.1 : 0.01));
    return;
  }

  V.kadrlar.push(kadr);
  V.nutqMs += ms;
  V.pastMs = rms > chegara * 0.5 ? 0 : V.pastMs + ms;
  if (V.pastMs >= VAD.jimlikMs || V.nutqMs >= VAD.maksMs) nutqTugadi(ms);
}

function nutqBoshlandi(kadrMs) {
  V.nutq = true;
  V.kadrlar = V.oldingi;
  V.oldingi = [];
  V.nutqMs = V.kadrlar.length * kadrMs;
  V.pastMs = 0;
  V.yuqoriMs = 0;
  operatorniBol();
  holatniYangila();
}

function nutqTugadi(kadrMs) {
  const { kadrlar, nutqMs, pastMs } = V;
  vadniTozala();
  holatniYangila();
  if (nutqMs - pastMs < VAD.minNutqMs) return;
  // Oxirgi jimlikning 200 ms dan ortig'ini kesamiz: yuklash va tanish tezroq
  const kesish = Math.max(0, Math.floor((pastMs - 200) / kadrMs));
  wavYasa(kadrlar.slice(0, kadrlar.length - kesish), audioCtx().sampleRate)
    .then(yubor)
    .catch((err) => bildir("Ovozni tayyorlashda xato: " + err.message, "xato"));
}

/* ---- Qo'lda yozish: tugma yoki probel ---- */
async function yozishniBoshla(probeldan = false) {
  if (H.yozuvchi || H.live) return; // jonli rejimda mikrofon doim ochiq
  if (!H.xizmat.stt) {
    bildir("Ovozni tanish (STT) ulanmagan. .env faylida UZ_SPEECH_API_KEY ni to'ldiring. Hozircha matn yozib sinang.", "xato");
    return;
  }
  qongiroqBoshla();
  try {
    await mikrofonniOch();
  } catch (e) {
    return mikXatosi(e);
  }
  if (probeldan && !H.probel) return; // probel ruxsat kutilayotganda qo'yib yuborilgan
  vadniTozala();
  operatorniBol();
  H.yozuvchi = { kadrlar: [] };
  holatniYangila();
}

function yozishniTugat(yuborilsin = true) {
  const y = H.yozuvchi;
  if (!y) return;
  H.yozuvchi = null;
  holatniYangila();
  if (!yuborilsin) return;
  const hz = audioCtx().sampleRate;
  if ((y.kadrlar.length * 1024) / hz < 0.3) return bildir("Juda qisqa yozildi. Tugmani bosib turib gapiring.");
  wavYasa(y.kadrlar, hz)
    .then(yubor)
    .catch((err) => bildir("Ovozni tayyorlashda xato: " + err.message, "xato"));
}

/** Float32 kadrlarni 16 kHz mono WAV ga aylantiradi (STT uchun yetarli va kichik). */
async function wavYasa(kadrlar, kirishHz, chiqishHz = 16000) {
  const uzunlik = kadrlar.reduce((a, k) => a + k.length, 0);
  let pcm = new Float32Array(uzunlik);
  let o = 0;
  for (const k of kadrlar) {
    pcm.set(k, o);
    o += k.length;
  }
  if (kirishHz !== chiqishHz) {
    const offline = new OfflineAudioContext(1, Math.ceil((uzunlik * chiqishHz) / kirishHz), chiqishHz);
    const buf = offline.createBuffer(1, uzunlik, kirishHz);
    buf.copyToChannel(pcm, 0);
    const src = offline.createBufferSource();
    src.buffer = buf;
    src.connect(offline.destination);
    src.start();
    pcm = (await offline.startRendering()).getChannelData(0);
  }

  const buf = new ArrayBuffer(44 + pcm.length * 2);
  const v = new DataView(buf);
  const yoz = (off, str) => [...str].forEach((c, i) => v.setUint8(off + i, c.charCodeAt(0)));
  yoz(0, "RIFF"); v.setUint32(4, 36 + pcm.length * 2, true); yoz(8, "WAVE");
  yoz(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, chiqishHz, true); v.setUint32(28, chiqishHz * 2, true);
  v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  yoz(36, "data"); v.setUint32(40, pcm.length * 2, true);
  for (let i = 0; i < pcm.length; i++) {
    const x = Math.max(-1, Math.min(1, pcm[i]));
    v.setInt16(44 + i * 2, x < 0 ? x * 0x8000 : x * 0x7fff, true);
  }
  return buf;
}

/* Shar: ovoz balandligiga qarab "nafas oladi" */
(function darajaTsikli() {
  const shar = $(".shar");
  const data = new Uint8Array(256);
  let silliq = 0;
  (function kadr() {
    let lvl = 0;
    if (H.darajaManba) {
      H.darajaManba.getByteTimeDomainData(data);
      let yig = 0;
      for (const d of data) yig += ((d - 128) / 128) ** 2;
      lvl = Math.min(1, Math.sqrt(yig / data.length) * 4);
    }
    silliq += (lvl - silliq) * 0.3;
    shar.style.setProperty("--lvl", silliq.toFixed(3));
    requestAnimationFrame(kadr);
  })();
})();

/* ================= Tarix ================= */
async function tarixniYukla(tanlanganId) {
  try {
    const [stat, royxat] = await Promise.all([api("/api/statistika"), api("/api/qongiroqlar")]);
    for (const dd of $$("#statQator dd")) {
      const k = dd.dataset.s;
      dd.textContent = k === "ortacha_davomiylik_s" ? (stat[k] ? davomiylik(stat[k]) : "—")
        : k === "ortacha_kechikish_ms" ? soniya(stat[k]) : stat[k];
    }
    const ul = $("#tarixRoyxat");
    ul.replaceChildren();
    if (!royxat.length) {
      const bo = el("li", "bosh-holat");
      bo.append(el("p", "", "Hali qo'ng'iroqlar yo'q."));
      const a = el("a", "", "Birinchi qo'ng'iroqni boshlang");
      a.href = "#/qongiroq";
      bo.append(a);
      ul.appendChild(bo);
      $("#tarixTafsilot").replaceChildren(el("p", "bosh-holat", "Qo'ng'iroqlar shu yerda saqlanadi."));
      return;
    }
    for (const q of royxat) {
      const li = el("li");
      const b = el("button");
      b.type = "button";
      b.dataset.id = q.id;
      const yuqori = el("span", "t-yuqori");
      yuqori.append(el("span", "", sana(q.boshlangan)), el("span", "", q.tugagan ? davomiylik((new Date(q.tugagan) - new Date(q.boshlangan)) / 1000) : "davom etmoqda"));
      if (q.til === "ru") yuqori.appendChild(tilBelgisi());
      const kim = [q.rejim === "telefon" ? `Telefon ${q.telefon || ""}`.trim() : "", q.mijoz_ismi, `${q.xabarlar_soni} ta xabar`];
      b.append(yuqori, el("span", "t-gap", q.birinchi_gap || "(matn yo'q)"), el("span", "muted", kim.filter(Boolean).join(", ")));
      b.onclick = () => tafsilotniOch(q.id);
      li.appendChild(b);
      ul.appendChild(li);
    }
    tafsilotniOch(tanlanganId && royxat.some((q) => q.id === tanlanganId) ? tanlanganId : royxat[0].id);
  } catch (e) {
    bildir("Tarixni yuklab bo'lmadi: " + e.message, "xato");
  }
}

async function tafsilotniOch(id) {
  $$("#tarixRoyxat button").forEach((b) => b.setAttribute("aria-current", String(+b.dataset.id === id)));
  const q = await api(`/api/qongiroqlar/${id}`);
  const bolim = $("#tarixTafsilot");
  const bosh = el("div", "tafsilot-bosh");
  const chap = el("div");
  chap.append(
    el("h2", "", `Qo'ng'iroq #${q.id}`),
    el("p", "", `${q.rejim === "telefon" ? `Telefon orqali${q.telefon ? " (" + q.telefon + ")" : ""}, ` : ""}${sana(q.boshlangan)}, ${q.xabarlar_soni} ta xabar, o'rtacha javob vaqti ${soniya(q.ortacha_kechikish_ms)}`)
  );
  const tugmalar = el("div", "tafsilot-tugmalar");
  const yukla = el("button", "tugma chiziqli");
  yukla.type = "button";
  yukla.append(ikonka("down"), el("span", "", "Matnni yuklab olish"));
  yukla.onclick = () => matnniYukla(q);
  const ochir = el("button", "tugma xavfli faqat-admin");
  ochir.type = "button";
  ochir.append(ikonka("trash"), el("span", "", "O'chirish"));
  ochir.onclick = async () => {
    if (!confirm(`Qo'ng'iroq #${q.id} butunlay o'chirilsinmi? Buni qaytarib bo'lmaydi.`)) return;
    await api(`/api/qongiroqlar/${q.id}`, { method: "DELETE" });
    bildir(`Qo'ng'iroq #${q.id} o'chirildi`);
    tarixniYukla();
  };
  tugmalar.append(yukla, ochir);
  bosh.append(chap, tugmalar);

  const ro = el("ol", "xabarlar");
  q.xabarlar.forEach((x) => xabarChiz(ro, x));
  const qismlar = [bosh, aiXulosaBloki(q)];
  if (q.audio_bor) {
    const audioQuti = el("div", "tarix-audio");
    const audio = el("audio");
    audio.controls = true;
    audio.preload = "none";
    audio.src = `/api/qongiroqlar/${q.id}/audio`;
    audioQuti.append(audio);
    qismlar.push(audioQuti);
  }
  qismlar.push(ro);
  bolim.replaceChildren(...qismlar);
  ro.scrollTop = 0;
}

function aiXulosaBloki(q) {
  const blok = el("div", "ai-xulosa");
  const matn = el("div", "ai-xulosa-matn");
  if (q.xulosa) {
    matn.append(el("p", "ai-sarlavha", "AI xulosasi"), el("p", "", q.xulosa));
    if (q.mijoz_id) {
      const a = el("a", "", `Mijoz kartasi: ${q.mijoz_ismi || "nomsiz mijoz"}`);
      a.href = `#/mijozlar/${q.mijoz_id}`;
      matn.append(a);
    }
  } else {
    matn.append(el("p", "muted", "Bu qo'ng'iroq hali tahlil qilinmagan."));
  }
  const tugma = el("button", "tugma chiziqli");
  tugma.type = "button";
  tugma.append(ikonka("spark"), el("span", "", q.xulosa ? "Qayta tahlil qilish" : "AI bilan tahlil qilish"));
  tugma.onclick = async () => {
    tugma.disabled = true;
    tugma.lastElementChild.textContent = "Tahlil qilinmoqda…";
    try {
      const n = await api(`/api/qongiroqlar/${q.id}/tahlil`, { method: "POST" });
      bildir(n.murojaat ? "Tahlil tayyor, murojaat CRM'ga yozildi" : "Tahlil tayyor");
      await tarixniYukla(q.id);
      murojaatHisobiniYangila();
    } catch (e) {
      bildir(e.message, "xato");
      tugma.disabled = false;
      tugma.lastElementChild.textContent = "Qayta urinish";
    }
  };
  blok.append(matn, tugma);
  return blok;
}

function matnniYukla(q) {
  const ism = H.sozlama.operator_ismi || "Operator";
  const qatorlar = q.xabarlar.map((x) => `[${soatMinut(x.vaqt)}] ${x.rol === "mijoz" ? "Mijoz" : ism}: ${x.matn}`);
  const matn = `Qo'ng'iroq #${q.id} — ${sana(q.boshlangan)}\n\n${qatorlar.join("\n")}\n`;
  const a = el("a");
  a.href = URL.createObjectURL(new Blob([matn], { type: "text/plain;charset=utf-8" }));
  a.download = `qongiroq-${q.id}.txt`;
  a.click();
  URL.revokeObjectURL(a.href);
}

/* ================= Bilim bazasi ================= */
async function bilimniYukla() {
  try {
    H.sozlama = await api("/api/sozlamalar");
  } catch (e) {
    return bildir("Sozlamalarni yuklab bo'lmadi: " + e.message, "xato");
  }
  await Promise.all([ovozlarniYukla(H.sozlama.ovoz_id), liveOvozlarniYukla(H.sozlama.live_ovoz)]);
  for (const [k, v] of Object.entries(H.sozlama)) {
    const f = $(`#bilimForma [name="${k}"]`);
    if (f) f.value = v;
  }
  $$("#bilimForma input, #bilimForma textarea, #bilimForma select").forEach((f) => (f.disabled = !adminmi()));
  $("#saqlashHolat").textContent = "";
}

async function liveOvozlarniYukla(joriy) {
  const sel = $("#liveOvozTanlash");
  try {
    const { standart, ovozlar } = await api("/api/live-ovozlar");
    sel.replaceChildren(new Option(`Standart (${standart})`, ""), ...ovozlar.map((o) => new Option(o.nom, o.id)));
    sel.dataset.standart = standart;
  } catch (e) {
    sel.replaceChildren(new Option("Ovozlar yuklanmadi", ""));
  }
  sel.value = joriy || "";
}

// Tanlangan ovozni tinglash: server namunani bir marta yaratadi, keyin keshdan beradi
document.addEventListener("click", async (e) => {
  if (e.target.id !== "ovozTinglash") return;
  const sel = $("#liveOvozTanlash");
  const audio = $("#ovozNamuna");
  const tugma = e.target;
  if (!audio.paused) return audio.pause();
  const ovoz = sel.value || sel.dataset.standart;
  if (!ovoz) return;
  tugma.disabled = true;
  tugma.textContent = "Tayyorlanmoqda…";
  try {
    const javob = await fetch(`/api/live-ovozlar/${encodeURIComponent(ovoz)}/namuna`);
    if (!javob.ok) throw new Error((await javob.json().catch(() => ({}))).detail || "Namuna olinmadi");
    if (audio.src) URL.revokeObjectURL(audio.src);
    audio.src = URL.createObjectURL(await javob.blob());
    await audio.play();
    tugma.textContent = "■ To'xtatish";
    audio.onended = audio.onpause = () => (tugma.textContent = "▶ Tinglash");
  } catch (err) {
    bildir(err.message, "xato");
    tugma.textContent = "▶ Tinglash";
  } finally {
    tugma.disabled = false;
  }
});

async function ovozlarniYukla(joriy) {
  const sel = $("#ovozTanlash");
  const izoh = $("#ovozIzoh");
  sel.replaceChildren(new Option("Avtomatik (suhbat uchun mos ovoz)", ""));
  try {
    const ovozlar = await api("/api/ovozlar");
    ovozlar.forEach((o) => sel.add(new Option(o.tavsiya ? `${o.nom} — tavsiya` : o.nom, o.id)));
    izoh.textContent = ovozlar.length ? `${ovozlar.length} ta o'zbekcha ovoz mavjud.` : "O'zbekcha ovoz topilmadi.";
  } catch (e) {
    izoh.textContent = e.message;
  }
  // Saqlangan ovoz ro'yxatda bo'lmasa ham yo'qolmasin
  if (joriy && ![...sel.options].some((o) => o.value === joriy)) sel.add(new Option(joriy, joriy));
}

$("#bilimForma").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  try {
    H.sozlama = await api("/api/sozlamalar", { method: "PUT", body: JSON.stringify(data) });
    $("#saqlashHolat").textContent = "Saqlandi. Keyingi javobdan boshlab qo'llanadi.";
    bildir("Bilim bazasi saqlandi");
  } catch (err) {
    bildir("Saqlab bo'lmadi: " + err.message, "xato");
  }
});
$("#bilimForma").addEventListener("input", () => ($("#saqlashHolat").textContent = "Saqlanmagan o'zgarishlar bor"));

/* ================= Hodisalar ================= */
$("#qongiroqTugma").onclick = () => (H.ws ? qongiroqTugat() : qongiroqBoshla());
$("#mikTugma").onclick = () => {
  if (H.yozuvchi) return yozishniTugat();
  if (H.live || (H.avto && H.xizmat.stt)) {
    if (!H.ws) return qongiroqBoshla();
    if (!H.mik) return mikrofonniOch().catch(mikXatosi);
    H.pauza = !H.pauza; // qo'l bo'sh rejimda tugma tinglashni to'xtatib turadi
    vadniTozala();
    return holatniYangila();
  }
  yozishniBoshla();
};
$("#qaytaTugma").onclick = () => {
  if (!H.oxirgiAudio) return;
  ijroniToxtat();
  H.oxirgiAudio.bufs.forEach((b) => ijroNavbatiga(b, Infinity));
};
$("#avtoAlmash").addEventListener("change", (e) => {
  H.avto = e.target.checked;
  localStorage.setItem("avtoTinglash", H.avto ? "1" : "0");
  H.pauza = false;
  vadniTozala();
  if (H.avto && H.ws) mikrofonniOch().catch(mikXatosi);
  izohniYangila();
  holatniYangila();
});

function matnYubor(matn) {
  matn = matn.trim();
  if (!matn) return;
  yubor(JSON.stringify({ type: "text", text: matn, tts: $("#ttsAlmash").checked }));
}
$("#yozishForma").addEventListener("submit", (e) => {
  e.preventDefault();
  matnYubor($("#matnKirish").value);
  $("#matnKirish").value = "";
});
$("#iboralar").addEventListener("click", (e) => {
  if (e.target.matches("button")) matnYubor(e.target.textContent);
});

// Probelni bosib turib gapirish (matn maydonida emas)
const yozuvMaydonimi = (t) => t.closest("input, textarea, select, button, [contenteditable]");
document.addEventListener("keydown", (e) => {
  if (e.code !== "Space" || e.repeat || $("#sahifa-qongiroq").hidden || yozuvMaydonimi(e.target)) return;
  e.preventDefault();
  H.probel = true;
  yozishniBoshla(true);
});
document.addEventListener("keyup", (e) => {
  if (e.code !== "Space" || !H.probel) return;
  H.probel = false;
  e.preventDefault();
  if (H.yozuvchi) yozishniTugat();
});

/* ================= Kirgan xodim ================= */
async function menniYukla() {
  H.men = await api("/api/men");
  document.body.dataset.rol = H.men.rol;
  $("#menIsm").textContent = H.men.ism || H.men.login;
  $("#menRol").textContent = H.men.rol === "admin" ? "Admin" : "Menejer";
  $("#men").hidden = false;
}
$("#chiqishTugma").onclick = async () => {
  if (H.ws && !confirm("Qo'ng'iroq davom etyapti. Baribir chiqasizmi?")) return;
  await fetch("/api/chiqish", { method: "POST" }).catch(() => {});
  location.href = "/kirish";
};
$("#parolTugma").onclick = () => {
  $("#parolForma").reset();
  $("#parolOyna").showModal();
};
$("#parolForma").addEventListener("submit", async (e) => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target));
  if (d.yangi !== d.yangi2) return bildir("Yangi parollar bir xil emas", "xato");
  try {
    await api("/api/men/parol", { method: "PUT", body: JSON.stringify({ eski: d.eski, yangi: d.yangi }) });
    $("#parolOyna").close();
    bildir("Parol almashtirildi");
  } catch (err) {
    bildir(err.message, "xato");
  }
});

/* ================= Ishga tushirish ================= */
menniYukla().then(() => xizmatlarniYukla().finally(router), () => {});
