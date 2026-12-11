"use strict";
/* CRM: mijozlar va murojaatlar. app.js dagi yordamchilardan ($, el, api, bildir, sana ...) foydalanadi. */

const MIJOZ_HOLAT = { lid: "Yangi lid", qiziqqan: "Qiziqqan", mijoz: "Mijoz", rad: "Rad etgan" };
const MUROJAAT_HOLAT = { yangi: "Yangi", jarayonda: "Jarayonda", hal_qilindi: "Hal qilindi" };

const CRM = { filtr: "", qidiruvTaymer: null, joriyMijoz: null, joriyMurojaat: null };

function holatBelgisi(holat) {
  return el("span", `belgi b-${holat}`, MIJOZ_HOLAT[holat] || holat);
}
const bugunISO = () => new Date().toISOString().slice(0, 10);
function muddatMatni(muddat) {
  if (!muddat) return "";
  const [y, m, d] = muddat.split("-").map(Number);
  return `${d}-${OYLAR[m - 1]}${y !== new Date().getFullYear() ? " " + y : ""}`;
}

/* ================= Mijozlar ro'yxati ================= */
async function mijozlarSahifasi(id) {
  $("#mijozRoyxatKorinish").hidden = !!id;
  $("#mijozTafsilot").hidden = !id;
  if (id) return mijozTafsiloti(id);
  await mijozlarniYukla();
}

async function mijozlarniYukla() {
  const q = $("#mijozQidiruv").value.trim();
  let royxat;
  try {
    royxat = await api(`/api/mijozlar?q=${encodeURIComponent(q)}&holat=${CRM.filtr}`);
  } catch (e) {
    return bildir("Mijozlarni yuklab bo'lmadi: " + e.message, "xato");
  }
  const tbody = $("#mijozJadval");
  tbody.replaceChildren();
  if (!royxat.length) {
    const tr = el("tr", "bosh-qator");
    const td = el("td");
    td.colSpan = 6;
    td.textContent = q || CRM.filtr
      ? "Bu shartga mos mijoz topilmadi."
      : "Hali mijozlar yo'q. Qo'ng'iroqdan keyin AI ularni o'zi qo'shadi yoki «Mijoz qo'shish» tugmasini bosing.";
    tr.appendChild(td);
    return tbody.appendChild(tr);
  }
  for (const m of royxat) {
    const tr = el("tr");
    tr.tabIndex = 0;
    tr.onclick = () => (location.hash = `#/mijozlar/${m.id}`);
    tr.onkeydown = (e) => e.key === "Enter" && tr.onclick();
    const ism = el("td", "ism-katak", m.ism || "Ismsiz mijoz");
    if (!m.ism) ism.classList.add("muted");
    if (m.til === "ru") ism.append(" ", tilBelgisi());
    const holat = el("td");
    holat.appendChild(holatBelgisi(m.holat));
    const ochiq = el("td", "raqam", m.ochiq_murojaatlar || "—");
    if (m.ochiq_murojaatlar) ochiq.classList.add("ajratilgan");
    tr.append(
      ism,
      el("td", "telefon", m.telefon || "—"),
      holat,
      el("td", "raqam", m.qongiroqlar_soni),
      ochiq,
      el("td", "muted", m.oxirgi_qongiroq ? sana(m.oxirgi_qongiroq) : "—")
    );
    tbody.appendChild(tr);
  }
}

$("#mijozQidiruv").addEventListener("input", () => {
  clearTimeout(CRM.qidiruvTaymer);
  CRM.qidiruvTaymer = setTimeout(mijozlarniYukla, 250);
});
$("#mijozFiltr").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  CRM.filtr = b.dataset.holat;
  $$("#mijozFiltr button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
  mijozlarniYukla();
});
$("#mijozQoshTugma").onclick = () => mijozOynasiniOch();

/* ================= Mijoz kartasi ================= */
async function mijozTafsiloti(id) {
  let m;
  try {
    m = await api(`/api/mijozlar/${id}`);
  } catch (e) {
    bildir(e.message, "xato");
    location.hash = "#/mijozlar";
    return;
  }
  CRM.joriyMijoz = m;
  const ildiz = $("#mijozTafsilot");

  const orqaga = el("a", "orqaga");
  orqaga.href = "#/mijozlar";
  orqaga.append(ikonka("back"), el("span", "", "Barcha mijozlar"));

  const bosh = el("header", "mijoz-bosh");
  const nom = el("div");
  const h1 = el("h1", "", m.ism || "Ismsiz mijoz");
  const qator = el("p", "mijoz-meta");
  qator.append(holatBelgisi(m.holat), el("span", "telefon", m.telefon || "Telefon kiritilmagan"));
  if (m.til === "ru") qator.appendChild(el("span", "belgi b-lid", "Ruscha gaplashadi"));
  nom.append(h1, qator);
  const amallar = el("div", "tafsilot-tugmalar");
  const tahrir = el("button", "tugma chiziqli", "Tahrirlash");
  tahrir.type = "button";
  tahrir.onclick = () => mijozOynasiniOch(m);
  const ochir = el("button", "tugma xavfli faqat-admin");
  ochir.type = "button";
  ochir.append(ikonka("trash"), el("span", "", "O'chirish"));
  ochir.onclick = async () => {
    if (!confirm(`${m.ism || "Bu mijoz"} va uning barcha murojaatlari butunlay o'chirilsinmi? Qo'ng'iroqlar tarixda qoladi. Buni qaytarib bo'lmaydi.`)) return;
    await api(`/api/mijozlar/${m.id}`, { method: "DELETE" });
    bildir("Mijoz o'chirildi");
    location.hash = "#/mijozlar";
    murojaatHisobiniYangila();
  };
  amallar.append(tahrir, ochir);
  bosh.append(nom, amallar);

  // Chap: izoh + murojaatlar; o'ng: qo'ng'iroqlar
  const panjara = el("div", "mijoz-panjara");

  const chap = el("div", "mijoz-ustun");
  if (m.izoh) {
    const izoh = el("section", "karta");
    izoh.append(el("h2", "", "Izoh"), el("p", "izoh-matn", m.izoh));
    chap.appendChild(izoh);
  }
  const murSek = el("section", "karta");
  const murBosh = el("div", "karta-bosh");
  const murQosh = el("button", "tugma chiziqli kichik-matn");
  murQosh.type = "button";
  murQosh.append(ikonka("plus"), el("span", "", "Murojaat"));
  murQosh.onclick = () => murojaatOynasiniOch(null, { mijoz_id: m.id }, () => mijozTafsiloti(m.id));
  murBosh.append(el("h2", "", "Murojaatlar"), murQosh);
  murSek.appendChild(murBosh);
  if (!m.murojaatlar.length) murSek.appendChild(el("p", "muted", "Murojaatlar yo'q."));
  const murUl = el("ul", "ixcham-royxat");
  for (const r of m.murojaatlar) murUl.appendChild(murojaatQatori(r, () => mijozTafsiloti(m.id)));
  murSek.appendChild(murUl);
  chap.appendChild(murSek);

  const ong = el("section", "karta");
  ong.appendChild(el("h2", "", `Qo'ng'iroqlar (${m.qongiroqlar.length})`));
  if (!m.qongiroqlar.length) ong.appendChild(el("p", "muted", "Bu mijoz bilan qo'ng'iroq hali bog'lanmagan."));
  const qUl = el("ul", "ixcham-royxat");
  for (const q of m.qongiroqlar) {
    const li = el("li");
    const a = el("a", "qongiroq-havola");
    a.href = `#/tarix/${q.id}`;
    a.append(el("span", "muted", `${sana(q.boshlangan)}, ${q.xabarlar_soni} ta xabar`), el("span", "", q.xulosa || q.birinchi_gap || ""));
    li.appendChild(a);
    qUl.appendChild(li);
  }
  ong.appendChild(qUl);

  panjara.append(chap, ong);
  ildiz.replaceChildren(orqaga, bosh, panjara);
}

function murojaatQatori(r, yangilangach) {
  const li = el("li");
  const b = el("button", "murojaat-qator");
  b.type = "button";
  const yuqori = el("span", "mq-yuqori");
  yuqori.append(el("span", `belgi m-${r.holat}`, MUROJAAT_HOLAT[r.holat]), el("strong", "", r.mavzu));
  b.appendChild(yuqori);
  if (r.keyingi_qadam) b.appendChild(el("span", "muted", r.keyingi_qadam));
  if (r.muddat) b.appendChild(muddatBelgisi(r));
  b.onclick = () => murojaatOynasiniOch(r, null, yangilangach);
  li.appendChild(b);
  return li;
}

function muddatBelgisi(r) {
  const otgan = r.holat !== "hal_qilindi" && r.muddat < bugunISO();
  const bugun = r.muddat === bugunISO();
  return el("span", "muddat" + (otgan ? " otgan" : bugun ? " bugun" : ""),
    otgan ? `Muddati o'tgan: ${muddatMatni(r.muddat)}` : bugun ? "Bugun" : `Muddat: ${muddatMatni(r.muddat)}`);
}

/* ================= Mijoz oynasi ================= */
function mijozOynasiniOch(m = null) {
  const f = $("#mijozForma");
  f.reset();
  $("#mijozOynaSarlavha").textContent = m ? "Mijozni tahrirlash" : "Yangi mijoz";
  if (m) for (const k of ["ism", "telefon", "holat", "izoh"]) f.elements[k].value = m[k] || "";
  CRM.joriyMijoz = m;
  $("#mijozOyna").showModal();
  f.elements.ism.focus();
}

$("#mijozForma").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  const m = CRM.joriyMijoz;
  try {
    const natija = m
      ? await api(`/api/mijozlar/${m.id}`, { method: "PUT", body: JSON.stringify(data) })
      : await api("/api/mijozlar", { method: "POST", body: JSON.stringify(data) });
    $("#mijozOyna").close();
    bildir(m ? "Mijoz saqlandi" : "Mijoz qo'shildi");
    if (m) mijozTafsiloti(m.id);
    else location.hash = `#/mijozlar/${natija.id}`;
  } catch (err) {
    bildir(err.message, "xato");
  }
});

/* ================= Murojaatlar doskasi ================= */
async function murojaatlarSahifasi() {
  let royxat;
  try {
    royxat = await api("/api/murojaatlar");
  } catch (e) {
    return bildir("Murojaatlarni yuklab bo'lmadi: " + e.message, "xato");
  }
  for (const ustun of $$("#doska .ustun")) {
    const holat = ustun.dataset.holat;
    const ul = $("ul", ustun);
    const kartalar = royxat.filter((r) => r.holat === holat);
    $(".son", ustun).textContent = kartalar.length;
    ul.replaceChildren();
    if (!kartalar.length) ul.appendChild(el("li", "ustun-bosh", holat === "yangi" ? "Yangi murojaatlar yo'q" : "Bo'sh"));
    for (const r of kartalar) ul.appendChild(murojaatKartasi(r));
  }
}

function murojaatKartasi(r) {
  const li = el("li", "mkarta");
  li.draggable = true;
  li.dataset.id = r.id;
  li.tabIndex = 0;
  li.append(el("strong", "", r.mavzu));
  const kim = el("span", "mkarta-kim", r.mijoz_ismi || r.mijoz_telefoni || "Mijoz bog'lanmagan");
  if (!r.mijoz_id) kim.classList.add("muted");
  li.append(kim);
  if (r.keyingi_qadam) li.append(el("span", "mkarta-qadam", r.keyingi_qadam));
  if (r.muddat) li.append(muddatBelgisi(r));
  li.onclick = () => murojaatOynasiniOch(r, null, murojaatlarSahifasi);
  li.onkeydown = (e) => e.key === "Enter" && li.onclick();
  li.addEventListener("dragstart", (e) => {
    e.dataTransfer.setData("text/plain", r.id);
    li.classList.add("sudralmoqda");
  });
  li.addEventListener("dragend", () => li.classList.remove("sudralmoqda"));
  return li;
}

for (const ustun of $$("#doska .ustun")) {
  ustun.addEventListener("dragover", (e) => {
    e.preventDefault();
    ustun.classList.add("ustida");
  });
  ustun.addEventListener("dragleave", (e) => {
    if (!ustun.contains(e.relatedTarget)) ustun.classList.remove("ustida");
  });
  ustun.addEventListener("drop", async (e) => {
    e.preventDefault();
    ustun.classList.remove("ustida");
    const id = e.dataTransfer.getData("text/plain");
    if (!id) return;
    try {
      await api(`/api/murojaatlar/${id}`, { method: "PUT", body: JSON.stringify({ holat: ustun.dataset.holat }) });
      bildir(`«${MUROJAAT_HOLAT[ustun.dataset.holat]}» ustuniga o'tkazildi`);
    } catch (err) {
      bildir(err.message, "xato");
    }
    murojaatlarSahifasi();
    murojaatHisobiniYangila();
  });
}
$("#murojaatQoshTugma").onclick = () => murojaatOynasiniOch(null, {}, murojaatlarSahifasi);

/* ================= Murojaat oynasi ================= */
async function murojaatOynasiniOch(r = null, standart = {}, yangilangach = null) {
  const f = $("#murojaatForma");
  f.reset();
  CRM.joriyMurojaat = r;
  CRM.murojaatYangilangach = yangilangach;
  $("#murojaatOynaSarlavha").textContent = r ? "Murojaatni tahrirlash" : "Yangi murojaat";
  $("#murojaatOchir").hidden = !r;

  // Mijozlar ro'yxati
  const sel = f.elements.mijoz_id;
  sel.replaceChildren(new Option("Mijoz tanlanmagan", ""));
  try {
    for (const m of await api("/api/mijozlar")) sel.add(new Option(m.ism ? `${m.ism}${m.telefon ? ", " + m.telefon : ""}` : m.telefon, m.id));
  } catch { /* ro'yxatsiz ham ishlaydi */ }

  const qiymat = r || standart || {};
  for (const k of ["mavzu", "holat", "muddat", "keyingi_qadam", "xulosa"]) if (qiymat[k] != null) f.elements[k].value = qiymat[k];
  sel.value = qiymat.mijoz_id ? String(qiymat.mijoz_id) : "";

  const havola = $("#murojaatQongiroq");
  havola.hidden = !r?.qongiroq_id;
  if (r?.qongiroq_id) {
    const a = el("a", "", `Qo'ng'iroq #${r.qongiroq_id} matnini ochish`);
    a.href = `#/tarix/${r.qongiroq_id}`;
    a.onclick = () => $("#murojaatOyna").close();
    havola.replaceChildren(a);
  }
  $("#murojaatOyna").showModal();
  f.elements.mavzu.focus();
}

$("#murojaatForma").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  const r = CRM.joriyMurojaat;
  try {
    r
      ? await api(`/api/murojaatlar/${r.id}`, { method: "PUT", body: JSON.stringify(data) })
      : await api("/api/murojaatlar", { method: "POST", body: JSON.stringify(data) });
    $("#murojaatOyna").close();
    bildir(r ? "Murojaat saqlandi" : "Murojaat qo'shildi");
    CRM.murojaatYangilangach?.();
    murojaatHisobiniYangila();
  } catch (err) {
    bildir(err.message, "xato");
  }
});

$("#murojaatOchir").onclick = async () => {
  const r = CRM.joriyMurojaat;
  if (!r || !confirm(`«${r.mavzu}» murojaati butunlay o'chirilsinmi? Buni qaytarib bo'lmaydi.`)) return;
  await api(`/api/murojaatlar/${r.id}`, { method: "DELETE" });
  $("#murojaatOyna").close();
  bildir("Murojaat o'chirildi");
  CRM.murojaatYangilangach?.();
  murojaatHisobiniYangila();
};

// Oynalarni "Bekor qilish" tugmasi va fon ustiga bosish bilan yopish
for (const d of $$("dialog.oyna")) {
  d.addEventListener("click", (e) => {
    if (e.target === d || e.target.closest("[data-yop]")) d.close();
  });
}

/* Menyudagi ochiq murojaatlar soni */
async function murojaatHisobiniYangila() {
  try {
    const royxat = await api("/api/murojaatlar");
    const ochiq = royxat.filter((r) => r.holat !== "hal_qilindi").length;
    const b = $("#murojaatHisob");
    b.textContent = ochiq;
    b.hidden = !ochiq;
  } catch { /* jim */ }
}
