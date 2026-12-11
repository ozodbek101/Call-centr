"""AI gapirayotganda mijoz gapi (bo'lish): qisqa "xayr" ham eshitilsin, karnay aks-sadosi esa AI'ni to'xtatmasin."""
import array
import random

import telefon

CHIQISH = 7000.0  # AI ovozi darajasi (biz telefonga yuborayotgan ovozning RMS)


def kadr(rms: float) -> bytes:
    """Berilgan o'rtacha balandlikdagi 20 ms shovqin kadri (nutq o'rnida)."""
    return array.array("h", (max(-32767, min(32767, int(random.gauss(0, rms)))) for _ in range(160))).tobytes()


def vad_tayyor() -> telefon.NutqAjratgich:
    random.seed(1)
    v = telefon.NutqAjratgich()
    for _ in range(20):  # 400 ms kalibrlash: liniya sokin
        v.kadr(kadr(50), False)
    return v


def ai_gapiryapti(v, soniya: float, mijoz_rms) -> list:
    """AI gapirayotganda mijoz tomondan keladigan ovoz: mijoz_rms(i) — i-kadrdagi balandlik."""
    return [v.kadr(kadr(mijoz_rms(i)), True, chiqish=CHIQISH) for i in range(int(soniya * 50))]


def test_aks_sadosiz_qisqa_xayr_eshitiladi():
    v = vad_tayyor()
    assert "boshlandi" not in ai_gapiryapti(v, 2.0, lambda i: 50)  # AI gapiryapti, mijoz jim
    # "Xayr": ~300 ms, o'rtacha balandlik 2000 (AI ovozining 35% idan past)
    assert "boshlandi" in ai_gapiryapti(v, 0.3, lambda i: 2000)


def test_karnay_aks_sadosi_ai_ni_bolmaydi():
    v = vad_tayyor()
    # Karnay: AI ovozining 30% i mikrofonga qaytadi, bir necha soniya davomida
    assert "boshlandi" not in ai_gapiryapti(v, 4.0, lambda i: CHIQISH * 0.3)


def test_karnayda_ham_baland_gap_boladi():
    v = vad_tayyor()
    ai_gapiryapti(v, 2.0, lambda i: CHIQISH * 0.3)
    assert "boshlandi" in ai_gapiryapti(v, 0.5, lambda i: CHIQISH * 0.9)


def test_ai_jim_bolganda_oddiy_chegara():
    v = vad_tayyor()
    natija = [v.kadr(kadr(1200), False) for _ in range(10)]  # 200 ms, AI gapirmayapti
    assert "boshlandi" in natija
