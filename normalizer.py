"""O'zbekcha TTS uchun matnni tozalash.

TTS modellari raqam, belgi va markdownni ko'pincha noto'g'ri o'qiydi.
Bu modul matnni "faqat so'zlar"dan iborat ko'rinishga keltiradi:

    >>> tts_uchun_tozala("Narxi **150 000** so'm, chegirma 20%")
    "Narxi bir yuz ellik ming so'm, chegirma yigirma foiz"
"""

from __future__ import annotations

import re

__all__ = ["tts_uchun_tozala", "son_sozga", "rus_tts_tozala"]

# --- Sonlarni so'zga o'girish ----------------------------------------------

BIRLAR = ["", "bir", "ikki", "uch", "to'rt", "besh", "olti", "yetti", "sakkiz", "to'qqiz"]
ONLAR = ["", "o'n", "yigirma", "o'ttiz", "qirq", "ellik", "oltmish", "yetmish", "sakson", "to'qson"]
DARAJALAR = [
    (10**12, "trillion"),
    (10**9, "milliard"),
    (10**6, "million"),
    (10**3, "ming"),
]
# Bundan uzun raqamlar (ID, karta raqami va h.k.) raqamma-raqam o'qiladi.
MAKS_UZUNLIK = 15
UNLILAR = "aeiouAEIOU"


def _uch_xonali(n: int) -> list[str]:
    """1..999 oralig'idagi sonni so'zlar ro'yxatiga o'giradi."""
    sozlar: list[str] = []
    yuz, qoldiq = divmod(n, 100)
    if yuz:
        sozlar += [BIRLAR[yuz], "yuz"]
    on, bir = divmod(qoldiq, 10)
    if on:
        sozlar.append(ONLAR[on])
    if bir:
        sozlar.append(BIRLAR[bir])
    return sozlar


def son_sozga(n: int) -> str:
    """Butun sonni o'zbekcha so'zga o'giradi: 150000 -> 'bir yuz ellik ming'."""
    if n == 0:
        return "nol"
    if n < 0:
        return "minus " + son_sozga(-n)
    sozlar: list[str] = []
    for qiymat, nom in DARAJALAR:
        if n >= qiymat:
            k, n = divmod(n, qiymat)
            sozlar += (son_sozga(k).split() if k >= 1000 else _uch_xonali(k)) + [nom]
    if n:
        sozlar += _uch_xonali(n)
    return " ".join(sozlar)


def _tartib_son(n: int) -> str:
    """Tartib son: 1 -> 'birinchi', 2 -> 'ikkinchi', 40 -> 'qirqinchi'."""
    soz = son_sozga(n)
    return soz + ("nchi" if soz[-1] in UNLILAR else "inchi")


def _raqamlab(raqamlar: str) -> str:
    """'007' -> 'nol nol yetti'."""
    return " ".join(son_sozga(int(r)) for r in raqamlar)


def _son_matni(raqamlar: str) -> str:
    """Raqamlar qatorini o'qiladigan matnga aylantiradi."""
    if len(raqamlar) > MAKS_UZUNLIK or (len(raqamlar) > 1 and raqamlar[0] == "0"):
        return _raqamlab(raqamlar)
    return son_sozga(int(raqamlar))


# --- Regex qoidalar ---------------------------------------------------------

_BOSHLIQLAR = re.compile(r"[    ]")
_MD_HAVOLA = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_MD_SARLAVHA_ROYXAT = re.compile(r"^\s*(?:#{1,6}|[-*+•]|\d+[.)])\s+", re.MULTILINE)
_MD_BELGILAR = re.compile(r"[*#_`~]")

_TELEFON = re.compile(
    r"(?:\+?998[\s\-]*\(?\d{2}\)?[\s\-]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}"
    r"|(?<![\d+])\d{2}[ \-]\d{3}[ \-]\d{2}[ \-]\d{2}(?!\d))"
)
_VAQT = re.compile(r"(?:\bsoat\s+)?(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])", re.IGNORECASE)

_SON = r"\d+(?: \d{3})*(?:[.,]\d+)?"
_FOIZ_OLDIN = re.compile(rf"%\s*({_SON})")         # %50  -> 50 foiz
_DOLLAR_OLDIN = re.compile(rf"\$\s*({_SON})")      # $100 -> 100 dollar

_MINGLIK_PROBEL = re.compile(r"(?<![\d.,])\d{1,3}(?: \d{3})+(?![\d])")
_MINGLIK_NUQTA = re.compile(r"(?<![\d.,])\d{1,3}(?:([.,])\d{3})(?:\1\d{3})+(?![\d.,])")
_TARTIB = re.compile(r"(\d+)-(?=[^\W\d_])")
_KASR = re.compile(r"(\d+)[.,](\d+)")
_BUTUN = re.compile(r"\d+")

_KASR_MAXRAJ = {1: "o'ndan", 2: "yuzdan", 3: "mingdan"}

_BELGILAR = {
    "%": " foiz ",
    "$": " dollar ",
    "&": " va ",
    "№": " raqam ",
}


def _telefon(m: re.Match) -> str:
    guruhlar = re.findall(r"\d+", m.group(0))
    return ", ".join(_son_matni(g) for g in guruhlar)


def _vaqt(m: re.Match) -> str:
    soat, daqiqa = int(m.group(1)), m.group(2)
    matn = "soat " + son_sozga(soat)
    if daqiqa != "00":
        matn += " " + _son_matni(daqiqa)
    return matn


def _kasr(m: re.Match) -> str:
    butun, kasr = m.group(1), m.group(2)
    if set(kasr) == {"0"}:
        return _son_matni(butun)
    maxraj = _KASR_MAXRAJ.get(len(kasr))
    if maxraj is None:
        return f"{_son_matni(butun)} butun {_raqamlab(kasr)}"
    return f"{_son_matni(butun)} butun {maxraj} {son_sozga(int(kasr))}"


# --- Asosiy funksiya --------------------------------------------------------


def tts_uchun_tozala(matn: str) -> str:
    """Matnni o'zbekcha TTS xatosiz o'qishi uchun tozalaydi."""
    if not matn:
        return ""

    t = _BOSHLIQLAR.sub(" ", matn)

    # 1) Markdown: havolalar, sarlavha/ro'yxat belgilari, *#_`~
    t = _MD_HAVOLA.sub(r"\1", t)
    t = _MD_SARLAVHA_ROYXAT.sub("", t)
    t = _MD_BELGILAR.sub("", t)

    # 2) Telefon raqamlari va vaqt (minglik birlashtirishdan oldin!)
    t = _TELEFON.sub(_telefon, t)
    t = _VAQT.sub(_vaqt, t)

    # 3) Belgi son oldida kelsa, o'zbekcha tartibga keltiramiz: $100 -> 100 dollar
    t = _FOIZ_OLDIN.sub(r"\1 foiz", t)
    t = _DOLLAR_OLDIN.sub(r"\1 dollar", t)

    # 4) Minglik ajratgichlarni olib tashlash: 150 000 -> 150000, 1.250.000 -> 1250000
    t = _MINGLIK_PROBEL.sub(lambda m: m.group(0).replace(" ", ""), t)
    t = _MINGLIK_NUQTA.sub(lambda m: re.sub(r"[.,]", "", m.group(0)), t)

    # 5) Tartib sonlar, kasrlar, butun sonlar
    t = _TARTIB.sub(lambda m: _tartib_son(int(m.group(1))) + " ", t)
    t = _KASR.sub(_kasr, t)
    t = _BUTUN.sub(lambda m: _son_matni(m.group(0)), t)

    # 6) Qolgan maxsus belgilar
    for belgi, soz in _BELGILAR.items():
        t = t.replace(belgi, soz)

    # 7) Bo'shliqlarni tartibga keltirish
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s+([,.!?;:])", r"\1", t)
    return t.strip()


def rus_tts_tozala(matn: str) -> str:
    """Ruscha matn uchun faqat belgilarni tozalaydi: rus ovozi sonlarni o'zi to'g'ri o'qiydi."""
    if not matn:
        return ""
    t = _BOSHLIQLAR.sub(" ", matn)
    t = _MD_HAVOLA.sub(r"\1", t)
    t = _MD_SARLAVHA_ROYXAT.sub("", t)
    t = _MD_BELGILAR.sub("", t)
    t = _MINGLIK_PROBEL.sub(lambda m: m.group(0).replace(" ", ""), t)  # 1 500 000 -> 1500000 (bir son)
    t = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]", "", t)  # emoji
    t = re.sub(r"\s+", " ", t)
    return re.sub(r"\s+([,.!?;:])", r"\1", t).strip()


if __name__ == "__main__":
    namunalar = [
        "Narxi **150 000** so'm, chegirma 20%",
        "## Tarif: $25 yoki 1.250.000 so'm",
        "2025-yil 3-dekabr, soat 14:30 da qo'ng'iroq qiling: +998 90 123 45 67",
        "Kafolat 1,5 yil, buyurtma raqami 007",
    ]
    for n in namunalar:
        print(f"{n!r}\n  -> {tts_uchun_tozala(n)!r}")
