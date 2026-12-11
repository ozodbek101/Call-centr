"""AI buyurtma vositalari CRM bilan: chala raqam, ombor qoldig'i, bekor qilish."""
import services
from conftest import qoldiq, sotuvlar


def test_chala_raqam_bilan_buyurtma_yozilmaydi(crm):
    javob = services.buyurtmani_rasmiylashtirish(mahsulot_id=1, miqdor=1, mijoz_ismi="Sinov", mijoz_telefoni="94201111")
    assert javob.startswith("Xatolik: telefon raqami to'liq emas")
    assert sotuvlar(crm) == []
    assert qoldiq(crm, 1) == 10


def test_buyurtma_raqam_bir_xil_formatda(crm):
    javob = services.buyurtmani_rasmiylashtirish(mahsulot_id=1, miqdor=2, mijoz_ismi="Sinov", mijoz_telefoni="94 201 11 11")
    assert "rasmiylashtirildi" in javob
    [s] = sotuvlar(crm)
    assert s["mijoz_telefoni"] == "+998 94 201 11 11" and s["holat"] == "yangi"
    assert qoldiq(crm, 1) == 8


def test_bekor_qilinsa_ombor_qaytadi(crm):
    services.buyurtmani_rasmiylashtirish(mahsulot_id=2, miqdor=1, mijoz_ismi="Sinov", mijoz_telefoni="901112233")
    assert qoldiq(crm, 2) == 2
    javob = services.buyurtmani_bekor_qilish(mijoz_telefoni="+998 90 111 22 33")
    assert "bekor qilindi" in javob
    assert qoldiq(crm, 2) == 3


def test_omborda_yetmasa_xato(crm):
    javob = services.buyurtmani_rasmiylashtirish(mahsulot_id=2, miqdor=5, mijoz_ismi="Sinov", mijoz_telefoni="901112233")
    assert javob.startswith("Xatolik")
    assert sotuvlar(crm) == []
