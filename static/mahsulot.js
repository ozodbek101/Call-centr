"use strict";
/* Mahsulotlar: CRM omboridagi mahsulotlar + AI va Telegram bot uchun rasm, tavsif, o'lcham, rang, kafolat. */

const narxMatni = (n) => Math.round(Number(n)).toLocaleString("ru-RU").replace(/ /g, " ") + " so'm";

async function mahsulotlarSahifasi() {
  const ildiz = $("#mahsulotRoyxat");
  let royxat;
  try {
    royxat = await api("/api/mahsulotlar");
  } catch (e) {
    return bildir("Mahsulotlarni yuklab bo'lmadi: " + e.message, "xato");
  }
  ildiz.replaceChildren();
  if (!royxat.length) {
    return ildiz.appendChild(el("p", "muted", "CRM omborida mahsulot yo'q yoki CRM bazasi ulanmagan."));
  }
  for (const m of royxat) ildiz.appendChild(mahsulotKartasi(m));
}

function mahsulotKartasi(m) {
  const karta = el("section", "karta mahsulot");

  // Rasm: bosilsa fayl tanlanadi
  const rasmTugma = el("button", "mahsulot-rasm");
  rasmTugma.type = "button";
  rasmTugma.title = m.rasm_bor ? "Rasmni almashtirish" : "Rasm yuklash";
  const fayl = el("input");
  fayl.type = "file";
  fayl.accept = "image/jpeg,image/png,image/webp";
  fayl.hidden = true;
  const rasmniKorsat = (bor) => {
    rasmTugma.replaceChildren();
    if (bor) {
      const img = el("img");
      img.src = `/api/mahsulotlar/${m.id}/rasm?t=${Date.now()}`;
      img.alt = m.nomi;
      rasmTugma.appendChild(img);
    } else {
      rasmTugma.append(ikonka("image"), el("span", "rasm-izoh", adminmi() ? "Rasm yuklash" : "Rasm yo'q"));
    }
    ochirTugma.hidden = !bor;
  };
  rasmTugma.onclick = () => adminmi() && fayl.click();
  rasmTugma.disabled = !adminmi() && !m.rasm_bor;
  fayl.onchange = async () => {
    const f = fayl.files[0];
    if (!f) return;
    if (f.size > 5 * 1024 * 1024) return bildir("Rasm hajmi 5 MB dan oshmasin", "xato");
    try {
      const r = await fetch(`/api/mahsulotlar/${m.id}/rasm`, { method: "POST", headers: { "Content-Type": f.type }, body: f });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Server xatosi: ${r.status}`);
      rasmniKorsat(true);
      bildir("Rasm saqlandi");
    } catch (e) {
      bildir(e.message, "xato");
    }
    fayl.value = "";
  };

  const bosh = el("div", "mahsulot-bosh");
  const qoldiq = Number(m.qoldiq);
  bosh.append(
    el("h2", "", m.nomi),
    el("span", "mahsulot-narx", `${narxMatni(m.narx)} / ${m.birlik}`),
    el("span", "mahsulot-qoldiq" + (qoldiq <= 0 ? " tugagan" : ""), qoldiq <= 0 ? "Tugagan" : `Omborda: ${qoldiq} ${m.birlik}`)
  );

  // Tafsilotlar formasi
  const forma = el("form", "mahsulot-forma");
  const maydon = (nom, sarlavha, ph, katta = false) => {
    const l = el("label", "", sarlavha);
    const k = el(katta ? "textarea" : "input");
    k.name = nom;
    k.value = m[nom] || "";
    k.placeholder = ph;
    k.maxLength = 1000;
    if (katta) k.rows = 2;
    l.appendChild(k);
    return l;
  };
  const qator = el("div", "qator-2");
  qator.append(maydon("olcham", "O'lcham", "Masalan: 180×60×200 sm"), maydon("rang", "Ranglar", "Masalan: oq, kumush"));
  const tugmalar = el("div", "mahsulot-tugmalar");
  const saqla = el("button", "tugma asosiy kichik-matn", "Saqlash");
  saqla.type = "submit";
  const ochirTugma = el("button", "tugma xavfli kichik-matn");
  ochirTugma.type = "button";
  ochirTugma.append(ikonka("trash"), el("span", "", "Rasmni o'chirish"));
  ochirTugma.onclick = async () => {
    if (!confirm(`«${m.nomi}» rasmi o'chirilsinmi?`)) return;
    try {
      await api(`/api/mahsulotlar/${m.id}/rasm`, { method: "DELETE" });
      rasmniKorsat(false);
      bildir("Rasm o'chirildi");
    } catch (e) {
      bildir(e.message, "xato");
    }
  };
  tugmalar.append(saqla, ochirTugma);
  tugmalar.classList.add("faqat-admin");
  forma.append(
    maydon("tavsif", "Tavsif", "Asosiy xususiyatlari: material, hajm, quvvat, model…", true),
    qator,
    maydon("kafolat", "Kafolat", "Masalan: 2 yil rasmiy kafolat"),
    tugmalar
  );
  forma.onsubmit = async (e) => {
    e.preventDefault();
    saqla.disabled = true;
    try {
      await api(`/api/mahsulotlar/${m.id}`, { method: "PUT", body: JSON.stringify(Object.fromEntries(new FormData(forma))) });
      bildir(`«${m.nomi}» saqlandi`);
    } catch (err) {
      bildir(err.message, "xato");
    }
    saqla.disabled = false;
  };

  rasmniKorsat(m.rasm_bor);
  if (!adminmi()) forma.querySelectorAll("input, textarea").forEach((k) => (k.readOnly = true));
  karta.append(rasmTugma, fayl, bosh, forma);
  return karta;
}
