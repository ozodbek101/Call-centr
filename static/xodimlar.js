"use strict";
/* Xodimlar (faqat admin): panelga kirish huquqlari va amallar jurnali. app.js yordamchilaridan foydalanadi. */

const X = { royxat: [], joriy: null };

async function xodimlarSahifasi() {
  try {
    const [royxat, amallar] = await Promise.all([api("/api/foydalanuvchilar"), api("/api/amallar?limit=100")]);
    X.royxat = royxat;
    xodimlarniChiz(royxat);
    amallarniChiz(amallar);
  } catch (e) {
    bildir("Xodimlarni yuklab bo'lmadi: " + e.message, "xato");
  }
}

function xodimlarniChiz(royxat) {
  const tb = $("#xodimlarRoyxat");
  tb.replaceChildren();
  for (const f of royxat) {
    const tr = el("tr");
    const ism = el("td", "ism-katak", f.ism || f.login);
    if (f.id === H.men.id) ism.appendChild(el("span", "siz", "(siz)"));
    const rol = el("td");
    rol.appendChild(el("span", `belgi r-${f.rol}`, f.rol === "admin" ? "Admin" : "Menejer"));
    const holat = el("td");
    holat.appendChild(el("span", `belgi ${f.faol ? "h-faol" : "h-ochiq"}`, f.faol ? "Faol" : "O'chirilgan"));
    const amal = el("td");
    const tahrir = el("button", "tugma chiziqli kichik-matn", "Tahrirlash");
    tahrir.type = "button";
    tahrir.onclick = () => xodimOynasiniOch(f);
    amal.appendChild(tahrir);
    tr.append(ism, el("td", "", f.login), rol, holat, el("td", "muted", f.oxirgi_kirish ? sana(f.oxirgi_kirish) : "Hali kirmagan"), amal);
    tb.appendChild(tr);
  }
}

// Jurnaldagi so'rov yo'lini odam tushunadigan gapga aylantiradi
const AMAL_NOMLARI = [
  [/^PUT \/api\/sozlamalar$/, "Bilim bazasini o'zgartirdi"],
  [/^PUT \/api\/men\/parol$/, "O'z parolini almashtirdi"],
  [/^POST \/api\/foydalanuvchilar$/, "Xodim qo'shdi"],
  [/^PUT \/api\/foydalanuvchilar\/(\d+)$/, "Xodim #$1 ni o'zgartirdi"],
  [/^POST \/api\/mijozlar$/, "Mijoz qo'shdi"],
  [/^PUT \/api\/mijozlar\/(\d+)$/, "Mijoz #$1 ni tahrirladi"],
  [/^DELETE \/api\/mijozlar\/(\d+)$/, "Mijoz #$1 ni o'chirdi"],
  [/^POST \/api\/murojaatlar$/, "Murojaat qo'shdi"],
  [/^PUT \/api\/murojaatlar\/(\d+)$/, "Murojaat #$1 ni tahrirladi"],
  [/^DELETE \/api\/murojaatlar\/(\d+)$/, "Murojaat #$1 ni o'chirdi"],
  [/^DELETE \/api\/qongiroqlar\/(\d+)$/, "Qo'ng'iroq #$1 ni o'chirdi"],
  [/^POST \/api\/qongiroqlar\/(\d+)\/tahlil$/, "Qo'ng'iroq #$1 ni tahlil qildirdi"],
  [/^PUT \/api\/mahsulotlar\/(\d+)$/, "Mahsulot #$1 tafsilotini o'zgartirdi"],
  [/^POST \/api\/mahsulotlar\/(\d+)\/rasm$/, "Mahsulot #$1 rasmini yukladi"],
  [/^DELETE \/api\/mahsulotlar\/(\d+)\/rasm$/, "Mahsulot #$1 rasmini o'chirdi"],
  [/^POST \/api\/chiquvchi$/, "Chiquvchi qo'ng'iroq rejalashtirdi"],
  [/^POST \/api\/chiquvchi\/(\d+)\/qongiroq$/, "Chiquvchi qo'ng'iroqni hozir boshladi"],
  [/^DELETE \/api\/chiquvchi\/(\d+)$/, "Chiquvchi qo'ng'iroqni bekor qildi"],
  [/^POST \/api\/chiqish$/, "Paneldan chiqdi"],
];
function amalNomi(a) {
  const k = `${a.usul} ${a.yol}`;
  for (const [re, nom] of AMAL_NOMLARI) if (re.test(k)) return k.replace(re, nom);
  return null;
}

function amallarniChiz(amallar) {
  const tb = $("#amallarRoyxat");
  tb.replaceChildren();
  if (!amallar.length) {
    const tr = el("tr", "bosh-qator");
    const td = el("td", "", "Hali hech kim hech narsani o'zgartirmagan.");
    td.colSpan = 4;
    tr.appendChild(td);
    return tb.appendChild(tr);
  }
  for (const a of amallar) {
    const tr = el("tr");
    const nom = amalNomi(a);
    const amal = el("td", "", nom || "");
    if (!nom) amal.appendChild(el("code", "", `${a.usul} ${a.yol}`));
    tr.append(el("td", "muted", sana(a.vaqt)), el("td", "", a.login), amal, el("td", "muted", a.ip));
    tb.appendChild(tr);
  }
}

function xodimOynasiniOch(f = null) {
  X.joriy = f;
  const forma = $("#xodimForma");
  forma.reset();
  $("#xodimOynaSarlavha").textContent = f ? `${f.ism || f.login}` : "Yangi xodim";
  forma.login.value = f ? f.login : "";
  forma.login.readOnly = !!f;
  forma.ism.value = f ? f.ism : "";
  forma.rol.value = f ? f.rol : "menejer";
  forma.faol.checked = f ? !!f.faol : true;
  $("#xodimFaolQator").hidden = !f;
  forma.parol.required = !f;
  $("#xodimParolSarlavha").textContent = f ? "Yangi parol" : "Parol";
  forma.parol.placeholder = f ? "Almashtirmaslik uchun bo'sh qoldiring" : "Kamida 8 belgi";
  $("#xodimParolIzoh").textContent = f
    ? "Parol almashtirilsa, xodimning barcha kirishlari yopiladi."
    : "Parolni xodimga o'zingiz ayting. U keyin o'zi almashtira oladi.";
  // O'zini o'chirib qo'yish yoki adminlikdan chiqarishning oldini olamiz (server ham tekshiradi)
  const o_zi = f && f.id === H.men.id;
  forma.rol.disabled = o_zi;
  forma.faol.disabled = o_zi;
  $("#xodimOyna").showModal();
}

$("#xodimQoshTugma").onclick = () => xodimOynasiniOch();

$("#xodimForma").addEventListener("submit", async (e) => {
  e.preventDefault();
  const forma = e.target;
  const f = X.joriy;
  const data = { ism: forma.ism.value.trim(), rol: forma.rol.value };
  if (forma.parol.value) data.parol = forma.parol.value;
  try {
    if (f) {
      if (f.id === H.men.id) delete data.rol;
      else data.faol = forma.faol.checked;
      await api(`/api/foydalanuvchilar/${f.id}`, { method: "PUT", body: JSON.stringify(data) });
      bildir(`${data.ism || f.login} saqlandi`);
    } else {
      data.login = forma.login.value.trim().toLowerCase();
      await api("/api/foydalanuvchilar", { method: "POST", body: JSON.stringify(data) });
      bildir(`${data.ism || data.login} qo'shildi`);
    }
    $("#xodimOyna").close();
    xodimlarSahifasi();
    if (f && f.id === H.men.id) menniYukla();
  } catch (err) {
    bildir(err.message, "xato");
  }
});
