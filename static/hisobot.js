"use strict";
/* Hisobot: qo'ng'iroqlar natijasi, javob tezligi, xarajat va chiquvchi qo'ng'iroqlar. */

const HIS = { kunlar: 7, taymer: null };
const SVG_NS = "http://www.w3.org/2000/svg";
const RANG = { q: "#3E57B8", b: "#17A2A0" };
const HOLAT_NOMI = {
  yangi: "Tasdiqlanmagan", tasdiqlangan: "Tasdiqlangan", yolda: "Yo'lda", yetkazildi: "Yetkazildi", bekor_qilindi: "Bekor qilingan",
};
const VAZIFA_HOLATI = { kutilmoqda: "Navbatda", qilinmoqda: "Qo'ng'iroq bo'lyapti", bajarildi: "Gaplashildi", javobsiz: "Javob bermadi", bekor: "Bekor" };

function svg(teg, attr = {}) {
  const e = document.createElementNS(SVG_NS, teg);
  for (const [k, v] of Object.entries(attr)) e.setAttribute(k, v);
  return e;
}
const summaQisqa = (n) => (n >= 1e9 ? (n / 1e9).toFixed(1) + " mlrd" : n >= 1e6 ? (n / 1e6).toFixed(1).replace(/\.0$/, "") + " mln" : Math.round(n).toLocaleString("ru-RU"));

async function hisobotSahifasi() {
  let d;
  try {
    d = await api(`/api/hisobot?kunlar=${HIS.kunlar}`);
  } catch (e) {
    return bildir("Hisobotni yuklab bo'lmadi: " + e.message, "xato");
  }
  plitkalar(d);
  kunlikGrafik(d.kunlik);
  gorizontal($("#yakunlar"), d.yakunlar.map((y) => [y.sabab, y.soni, ""]), "Qo'ng'iroq yo'q");
  const holatlar = Object.entries(d.buyurtmalar.holatlar).map(([k, v]) => [HOLAT_NOMI[k] || k, v.soni, summaQisqa(v.summa) + " so'm"]);
  gorizontal($("#buyurtmaHolati"), holatlar, "Bu davrda buyurtma yo'q");
  tashlanganlar(d.tashlanganlar);
  chiquvchiniYukla();
}

function plitka(nom, qiymat, izoh) {
  const div = el("div", "plitka");
  div.append(el("dt", "", nom), el("dd", "", qiymat));
  if (izoh) div.appendChild(el("small", "", izoh));
  return div;
}

function plitkalar(d) {
  const j = d.javob_ms;
  $("#hisobotPlitkalar").replaceChildren(
    plitka("Qo'ng'iroqlar", d.jami_qongiroqlar, `${d.kiruvchi} kiruvchi, ${d.chiquvchi} chiquvchi`),
    plitka("Buyurtma bilan tugadi", `${d.konversiya_foiz}%`, `${d.buyurtmali_qongiroqlar} ta qo'ng'iroq`),
    plitka("Javob vaqti", j.soni ? soniya(j.ortacha) : "—", j.soni ? `10 tadan 9 tasi ${soniya(j.p90)} gacha` : "Ma'lumot yo'q"),
    plitka("O'rtacha davomiylik", d.ortacha_davomiylik_s ? davomiylik(d.ortacha_davomiylik_s) : "—", `jami ${d.jami_daqiqa} daqiqa`),
    plitka("Gemini xarajati", `≈ $${d.xarajat_usd.toFixed(2)}`, `taxminiy, daqiqasi $${d.narx_daqiqa_usd}`),
  );
}

/* Ikki seriyali ustunli grafik: kun bo'yicha qo'ng'iroqlar va buyurtmalar */
function kunlikGrafik(kunlik) {
  const ildiz = $("#kunlikGrafik");
  ildiz.replaceChildren();
  const afsona = el("div", "afsona");
  for (const [k, nom] of [["q", "Qo'ng'iroqlar"], ["b", "Buyurtmalar"]]) {
    const s = el("span");
    const i = el("i");
    i.style.background = RANG[k];
    s.append(i, nom);
    afsona.appendChild(s);
  }
  ildiz.appendChild(afsona);

  const W = Math.max(320, ildiz.clientWidth || 640), H = 240, chap = 32, past = 26, tepa = 10;
  const maks = Math.max(1, ...kunlik.map((k) => Math.max(k.qongiroqlar, k.buyurtmalar)));
  const qadam = maks <= 5 ? 1 : maks <= 10 ? 2 : maks <= 25 ? 5 : maks <= 50 ? 10 : Math.ceil(maks / 50) * 10;
  const yuqori = Math.ceil(maks / qadam) * qadam;
  const y = (v) => tepa + (H - tepa - past) * (1 - v / yuqori);
  const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Kunlik qo'ng'iroqlar va buyurtmalar" });
  for (let v = 0; v <= yuqori; v += qadam) {
    s.appendChild(svg("line", { x1: chap, x2: W, y1: y(v), y2: y(v), class: "tor-chiziq" }));
    const t = svg("text", { x: chap - 6, y: y(v) + 4, "text-anchor": "end", class: "oq-matn" });
    t.textContent = v;
    s.appendChild(t);
  }
  const tasma = (W - chap) / kunlik.length;
  const en = Math.min(24, Math.max(3, (tasma - 6) / 2 - 1));
  const belgiHar = Math.ceil(kunlik.length / Math.floor((W - chap) / 46));
  const maslahat = el("div", "maslahat");
  maslahat.hidden = true;

  kunlik.forEach((k, i) => {
    const markaz = chap + tasma * (i + 0.5);
    [["q", k.qongiroqlar, -1], ["b", k.buyurtmalar, 1]].forEach(([tur, qiymat, tomon]) => {
      if (!qiymat) return;
      const x = tomon < 0 ? markaz - 1 - en : markaz + 1;  // ikki ustun orasida 2px oraliq
      const balandlik = Math.max(2, y(0) - y(qiymat));
      const r = Math.min(4, en / 2, balandlik);
      // Tepasi 4px yumaloq, pasti (asos) to'g'ri
      s.appendChild(svg("path", {
        d: `M${x},${y(0)} V${y(0) - balandlik + r} Q${x},${y(0) - balandlik} ${x + r},${y(0) - balandlik} H${x + en - r} ` +
           `Q${x + en},${y(0) - balandlik} ${x + en},${y(0) - balandlik + r} V${y(0)} Z`,
        fill: RANG[tur],
      }));
    });
    if (i % belgiHar === 0) {
      const t = svg("text", { x: markaz, y: H - 8, "text-anchor": "middle", class: "oq-matn" });
      const [, oy, kun] = k.sana.split("-").map(Number);
      t.textContent = `${kun}-${OYLAR[oy - 1].slice(0, 3)}`;
      s.appendChild(t);
    }
    // Ko'rinmas keng nishon: sichqoncha butun kun tasmasida bo'lsa maslahat chiqadi
    const nishon = svg("rect", { x: chap + tasma * i, y: tepa, width: tasma, height: H - tepa - past, class: "nishon" });
    nishon.addEventListener("mouseenter", () => {
      const [, oy, kun] = k.sana.split("-").map(Number);
      maslahat.replaceChildren(el("strong", "", `${kun}-${OYLAR[oy - 1]}`), el("br"));
      for (const [tur, nom, q] of [["q", "Qo'ng'iroqlar", k.qongiroqlar], ["b", "Buyurtmalar", k.buyurtmalar]]) {
        const i2 = el("i");
        i2.style.background = RANG[tur];
        maslahat.append(i2, `${nom}: ${q}`, el("br"));
      }
      maslahat.lastChild.remove();
      const quti = s.getBoundingClientRect();
      maslahat.hidden = false;
      // Markazda, lekin grafik chetidan chiqmasin
      const yarim = maslahat.offsetWidth / 2;
      maslahat.style.left = `${Math.min(quti.width - yarim, Math.max(yarim, (markaz / W) * quti.width))}px`;
      maslahat.style.top = `${(y(Math.max(k.qongiroqlar, k.buyurtmalar)) / H) * quti.height + afsona.offsetHeight - 6}px`;
    });
    nishon.addEventListener("mouseleave", () => (maslahat.hidden = true));
    s.appendChild(nishon);
  });
  ildiz.append(s, maslahat);

  // Jadval ko'rinishi (rangsiz o'qish, ekran o'qigichlar uchun)
  const det = el("details");
  det.appendChild(el("summary", "", "Jadval ko'rinishida"));
  const t = el("table");
  const bosh = el("tr");
  for (const x of ["Kun", "Qo'ng'iroqlar", "Buyurtmalar"]) bosh.appendChild(el("th", "", x));
  t.appendChild(bosh);
  for (const k of kunlik) {
    const tr = el("tr");
    tr.append(el("td", "", k.sana), el("td", "", k.qongiroqlar), el("td", "", k.buyurtmalar));
    t.appendChild(tr);
  }
  det.appendChild(t);
  ildiz.appendChild(det);
}

function gorizontal(ul, qatorlar, bosh) {
  ul.replaceChildren();
  if (!qatorlar.length) return ul.appendChild(el("li", "muted", bosh));
  const maks = Math.max(...qatorlar.map((q) => q[1]));
  for (const [nom, soni, izoh] of qatorlar) {
    const li = el("li");
    const ch = el("span", "chiziqcha");
    ch.style.width = `${(100 * soni) / maks}%`;
    const qiymat = el("span");
    qiymat.append(el("b", "", soni), izoh ? el("span", "muted", ` · ${izoh}`) : "");
    li.append(el("span", "", nom), el("span", "", ""), qiymat);
    li.children[1].appendChild(ch);
    ul.appendChild(li);
  }
}

function tashlanganlar(royxat) {
  const ul = $("#tashlanganlar");
  ul.replaceChildren();
  if (!royxat.length) return ul.appendChild(el("li", "muted", "Bu davrda bunday qo'ng'iroq yo'q."));
  for (const q of royxat) {
    const li = el("li");
    const a = el("a", "tashlangan");
    a.href = `#/tarix/${q.id}`;
    a.append(
      el("span", "muted kichik", `${sana(q.boshlangan)} · ${davomiylik(q.davomiylik_s)} · ${q.yakun} · mijoz ${q.mijoz_gaplari} marta gapirdi`),
      el("span", "ai-gap", q.oxirgi_ai ? `AI oxirgi gapi: «${q.oxirgi_ai}»` : "AI gapirmagan"),
    );
    li.appendChild(a);
    ul.appendChild(li);
  }
}

/* ================= Chiquvchi qo'ng'iroqlar ================= */
async function chiquvchiniYukla() {
  clearTimeout(HIS.taymer);
  let d;
  try {
    d = await api("/api/chiquvchi");
  } catch (e) {
    return bildir(e.message, "xato");
  }
  const sel = $("#chiquvchiForma").elements.maqsad;
  if (!sel.options.length) for (const [k, v] of Object.entries(d.maqsadlar)) sel.add(new Option(v, k));
  $("#chiquvchiHolat").textContent = d.liniya
    ? (d.avtomatik ? `Avtomatik: ${d.ish_vaqti[0]}:00–${d.ish_vaqti[1]}:00` : "Liniya bor · avtomatik o'chiq (CHIQUVCHI=1)")
    : "Liniya yo'q: sinov uchun Zoiper ulangan bo'lsin";
  const tb = $("#chiquvchiJadval");
  tb.replaceChildren();
  if (!d.vazifalar.length) {
    const tr = el("tr", "bosh-qator");
    const td = el("td", "", "Hozircha vazifa yo'q. Buyurtmalar holatiga qarab avtomatik paydo bo'ladi.");
    td.colSpan = 5;
    tr.appendChild(td);
    tb.appendChild(tr);
  }
  for (const v of d.vazifalar) {
    const tr = el("tr");
    const amal = el("td");
    if (v.holat === "kutilmoqda") {
      const b = el("button", "tugma asosiy kichik-matn", "Qo'ng'iroq qilish");
      b.type = "button";
      b.disabled = !d.liniya;
      b.onclick = async () => {
        try {
          await api(`/api/chiquvchi/${v.id}/qongiroq`, { method: "POST" });
          bildir("Qo'ng'iroq qilinmoqda");
          setTimeout(chiquvchiniYukla, 1500);
        } catch (e) {
          bildir(e.message, "xato");
        }
      };
      const x = el("button", "tugma chiziqli kichik-matn", "Bekor");
      x.type = "button";
      x.onclick = async () => {
        await api(`/api/chiquvchi/${v.id}`, { method: "DELETE" }).catch((e) => bildir(e.message, "xato"));
        chiquvchiniYukla();
      };
      amal.append(b, " ", x);
    } else if (v.qongiroq_id) {
      const a = el("a", "", "Suhbatni ochish");
      a.href = `#/tarix/${v.qongiroq_id}`;
      amal.appendChild(a);
    }
    tr.append(
      el("td", "", `${v.ism || "—"} · #${v.sotuv_id}`),
      el("td", "", d.maqsadlar[v.maqsad] || v.maqsad),
      (() => { const td = el("td"); td.appendChild(el("span", `v-holat ${v.holat}`, VAZIFA_HOLATI[v.holat] || v.holat)); return td; })(),
      el("td", "muted", [v.natija, v.urinish ? `${v.urinish} urinish` : ""].filter(Boolean).join(", ")),
      amal,
    );
    tb.appendChild(tr);
  }
  // Qo'ng'iroq davom etayotgan bo'lsa, holatni yangilab turamiz
  if (d.vazifalar.some((v) => v.holat === "qilinmoqda") && location.hash.startsWith("#/hisobot")) {
    HIS.taymer = setTimeout(chiquvchiniYukla, 3000);
  }
}

$("#chiquvchiForma").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/chiquvchi", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(e.target))) });
    bildir("Navbatga qo'shildi");
    e.target.reset();
    chiquvchiniYukla();
  } catch (err) {
    bildir(err.message, "xato");
  }
});

$("#hisobotDavr").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  HIS.kunlar = Number(b.dataset.kun);
  $$("#hisobotDavr button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
  hisobotSahifasi();
});
