"""Sinov SIP serveri internetda: parolsiz ro'yxatdan o'tib ham, qo'ng'iroq qilib ham bo'lmaydi."""
import re

import pytest

import sip_sinov as S

PAROL = "sinov-sip-parol"


class Transport:
    def __init__(self):
        self.yuborilgan = []

    def sendto(self, paket, addr):
        self.yuborilgan.append(paket.decode())


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(S, "SIP_PAROL", PAROL)
    sv = S.SipServer()
    sv.connection_made(Transport())
    return sv


def sorov(usul, avtorizatsiya="", cseq=1, call_id="abc"):
    return (
        f"{usul} sip:100@1.2.3.4:5070 SIP/2.0\r\nVia: SIP/2.0/UDP 10.0.0.5:5060;branch=z9hG4bK1;rport\r\n"
        f"From: <sip:sado@1.2.3.4>;tag=1\r\nTo: <sip:100@1.2.3.4>\r\nCall-ID: {call_id}\r\nCSeq: {cseq} {usul}\r\n"
        f"Contact: <sip:sado@10.0.0.5:5060>\r\n{avtorizatsiya}Content-Length: 0\r\n\r\n"
    ).encode()


def oxirgi(sv):
    return sv.transport.yuborilgan[-1]


def javob(sv, addr, usul="REGISTER", parol=PAROL, login="sado", cseq=2):
    nonce = re.search(r'nonce="([^"]+)"', oxirgi(sv)).group(1)
    uri = "sip:100@1.2.3.4:5070"
    r = S.digest_javob(usul, uri, nonce, login, parol, "00000001", "xyz", "auth")
    a = (f'Authorization: Digest username="{login}", realm="sado", nonce="{nonce}", uri="{uri}", '
         f'response="{r}", algorithm=MD5, qop=auth, nc=00000001, cnonce="xyz"\r\n')
    sv.datagram_received(sorov(usul, a, cseq), addr)
    return oxirgi(sv)


def test_parolsiz_register_rad(server):
    addr = ("5.6.7.8", 5060)
    server.datagram_received(sorov("REGISTER"), addr)
    assert oxirgi(server).startswith("SIP/2.0 401") and "WWW-Authenticate: Digest" in oxirgi(server)
    assert not S._HOLAT["addr"] or S._HOLAT["addr"] != addr


def test_togri_parol_register(server):
    addr = ("5.6.7.9", 5060)
    server.datagram_received(sorov("REGISTER"), addr)
    assert javob(server, addr).startswith("SIP/2.0 200 OK")


def test_qop_siz_digest(server):
    addr = ("5.6.7.10", 5060)
    server.datagram_received(sorov("REGISTER"), addr)
    nonce = re.search(r'nonce="([^"]+)"', oxirgi(server)).group(1)
    r = S.digest_javob("REGISTER", "sip:1.2.3.4", nonce, "sado", PAROL)
    a = f'Authorization: Digest username="sado",realm="sado",nonce="{nonce}",uri="sip:1.2.3.4",response="{r}"\r\n'
    server.datagram_received(sorov("REGISTER", a, 2), addr)
    assert oxirgi(server).startswith("SIP/2.0 200 OK")


def test_parolsiz_invite_qongiroq_ochmaydi(server):
    server.datagram_received(sorov("INVITE", call_id="begona"), ("9.9.9.9", 5060))
    assert oxirgi(server).startswith("SIP/2.0 401")
    assert "begona" not in server.qongiroqlar


def test_notogri_parol_va_bloklash(server):
    addr = ("6.6.6.6", 5060)
    server.datagram_received(sorov("REGISTER"), addr)
    for i in range(S.XATO_SONI):
        javob(server, addr, parol="taxmin-" + str(i), cseq=i + 2)
    n = len(server.transport.yuborilgan)
    server.datagram_received(sorov("REGISTER", cseq=99), addr)
    assert len(server.transport.yuborilgan) == n  # bloklangan: javob ham yo'q
    # boshqa manzil ishlayveradi
    server.datagram_received(sorov("REGISTER"), ("7.7.7.7", 5060))
    assert javob(server, ("7.7.7.7", 5060)).startswith("SIP/2.0 200 OK")


def test_serverda_parolsiz_ishga_tushmaydi(monkeypatch):
    import asyncio

    monkeypatch.setenv("SINOV_SIP", "1")
    monkeypatch.setattr(S, "TASHQI_IP", "203.0.113.5")
    monkeypatch.setattr(S, "SIP_PAROL", "")
    assert asyncio.run(S.ishga_tushir()) is None


def test_tashqi_ip_sdp_da(monkeypatch):
    monkeypatch.setattr(S, "TASHQI_IP", "203.0.113.5")
    assert S._mening_ip("8.8.8.8") == "203.0.113.5"
