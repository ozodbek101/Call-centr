"""Telefon ovozi: 24->8 kHz filtr, AI ovozi buferi, suhbat yozuvi va tarmoq o'lchovi."""
import array
import math
import struct
import types
import wave

import pytest

import db
import live
import sip_sinov
import telefon


class Soat:
    """time.monotonic() o'rnida: testda vaqtni o'zimiz suramiz."""

    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def soat(monkeypatch):
    s = Soat()
    monkeypatch.setattr(telefon.time, "monotonic", s)
    return s


def ohang(hz: float, n: int, sr: int = 24000, kuch=10000) -> bytes:
    return array.array("h", (int(kuch * math.sin(2 * math.pi * hz * i / sr)) for i in range(n))).tobytes()


def rms(pcm: bytes) -> float:
    s = array.array("h", pcm)
    return math.sqrt(sum(x * x for x in s) / len(s))


def test_pasaytirgich_uzunlik_va_filtr():
    p = live.Pasaytirgich(3)
    past = p(ohang(1000, 2400))   # telefon diapazonida: o'tadi
    yuqori = live.Pasaytirgich(3)(ohang(6000, 2400))  # 3.4 kHz dan yuqori: so'nadi
    assert len(past) == 2 * 800
    assert rms(past[200:]) > 6000
    assert rms(yuqori[200:]) < 300


def test_pasaytirgich_bolaklarga_bolinsa_ham_bir_xil():
    toliq = ohang(800, 2400)
    bir = live.Pasaytirgich(3)(toliq)
    p = live.Pasaytirgich(3)
    bolak = p(toliq[:1001]) + p(toliq[1001:])  # toq bayt chegarasi ham
    assert bolak == bir[: len(bolak)] and len(bir) - len(bolak) <= 4


@pytest.fixture
def q(soat):
    q = telefon.TelefonQongiroq("+998900000000")
    q.live = types.SimpleNamespace(gapiryapti=True)
    return q


def test_bufer_gap_boshida_kutadi(q, soat):
    q.ijro.extend(bytes(320 * 5))  # 100 ms
    assert not q._bufer_tayyor()
    q.ijro.extend(bytes(320 * 8))  # jami 260 ms >= 240 ms
    assert q._bufer_tayyor()


def test_bufer_uzoq_kutmaydi(q, soat):
    q.ijro.extend(bytes(320))
    assert not q._bufer_tayyor()
    soat.t += telefon.BUFER_KUT_S + 0.01
    assert q._bufer_tayyor()


def test_bufer_gap_davomida_va_navbat_tugaganda_kutmaydi(q, soat):
    q.ijro.extend(bytes(320))
    q._oqimda = True
    assert q._bufer_tayyor()
    q._oqimda, q.live.gapiryapti = False, False  # AI gapi tugadi: qisqa qoldiq darhol aytiladi
    assert q._bufer_tayyor()


def test_yozuv_stereo_va_vaqt_boyicha(q, soat, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "YOZUV_PAPKA", tmp_path)
    mijoz, ai = b"\x10\x00" * 160, b"\x20\x00" * 160
    for _ in range(50):          # 1 s: mijoz gapiradi, AI jim
        soat.t += 0.02
        q._iz_qosh("mijoz", mijoz)
        q._iz_qosh("ai", bytes(320))
    soat.t += 0.5                # 0.5 s mijozdan paket kelmadi (yo'qolgan)
    for _ in range(25):
        q._iz_qosh("ai", ai)     # shu paytda AI gapirgan
        soat.t += 0.02
    q.yozuvni_saqla()
    with wave.open(str(tmp_path / f"{q.id}.wav")) as w:
        assert (w.getnchannels(), w.getframerate()) == (2, 8000)
        kadrlar = array.array("h", w.readframes(w.getnframes()))
    chap, ong = kadrlar[0::2], kadrlar[1::2]
    assert abs(len(chap) - 2.0 * 8000) < 400        # 1 s + 0.5 s oraliq + 0.5 s AI
    assert chap[4000] == 16 and ong[4000] == 0      # 0.5 s: mijoz gapirgan
    assert chap[10000] == 0 and ong[10000] == 0     # 1.25 s: paket kelmagan oraliq — jimlik
    assert chap[14000] == 0 and ong[14000] == 32    # 1.75 s: AI gapirgan, mijoz jim


def test_qisqa_yozuv_saqlanmaydi(q, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "YOZUV_PAPKA", tmp_path)
    q.yozuvni_saqla()
    assert not list(tmp_path.iterdir())


def rtp_paket(seq: int, ts: int) -> bytes:
    return struct.pack(">BBHII", 0x80, 0, seq, ts, 1) + bytes(160)


def test_rtp_olchovi_yaxshi_va_yomon_tarmoq(soat):
    q = types.SimpleNamespace(pt=0, rtp_manzil=None, kiruvchi=types.SimpleNamespace(put_nowait=lambda _: None))
    yaxshi = sip_sinov._Rtp(q)
    for i in range(100):
        soat.t += 0.02
        yaxshi.datagram_received(rtp_paket(i, i * 160), ("x", 1))
    assert yaxshi.hisobot().startswith("tarmoq yaxshi")

    yomon = sip_sinov._Rtp(q)
    for i in range(100):
        soat.t += 0.02 if i % 5 else 0.15   # har 5-paket 150 ms kechikadi
        if i % 10 != 3:                     # har 10-paketdan bittasi yo'qoladi
            yomon.datagram_received(rtp_paket(i, i * 160), ("x", 1))
    h = yomon.hisobot()
    assert "YOMON" in h and "yo'qolgan 10.0%" in h
