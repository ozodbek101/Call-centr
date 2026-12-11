# Telefon raqamini ulash

Mijoz oddiy telefondan qo'ng'iroq qiladi — AI operator javob beradi, suhbat va mijoz CRMga yoziladi.

```
Mijoz → sizning mobil raqamingiz → (yo'naltirish) → 71 raqam (SIP provayder)
      → server: Asterisk → Sado (telefon.py) → STT → AI → TTS → mijozga ovoz
```

Kodda hammasi tayyor va simulyatorda sinalgan:

- `telefon.py` — Asterisk ko'prigi (AudioSocket, 127.0.0.1:9092). Sado ishga tushganda o'zi ochiladi.
- Mijoz gapi qayerda tugashini server o'zi aniqlaydi, operatorni bo'lish mumkin. Xayrlashuvda yoki uzoq jimlikda go'shak o'zi qo'yiladi.
- Qo'ng'iroq qilgan raqam CRMga yoziladi. AI raqamni so'ramaydi. Avval qo'ng'iroq qilgan mijozning ismini biladi.
- `asterisk/` — Asterisk sozlamalari. `deploy/` — serverga o'rnatish skriptlari va xizmat fayllari.

## Tekin sinov: Wi-Fi + Zoiper (server va raqamsiz)

Sado'ning ichida kichik sinov SIP serveri bor. Telefoningizdagi Zoiper shu Mac'ga Wi-Fi orqali qo'ng'iroq qiladi. Bu bepul va 5 daqiqada ishlaydi.

1. `.env` da `SINOV_SIP=1` bo'lsin va Sado'ni ishga tushiring. Logda manzil chiqadi: `Sinov SIP server: Zoiper'da server manzili 192.168.x.x:5060`.
2. Telefon va Mac **bitta Wi-Fi** da bo'lsin. Mehmon (guest) Wi-Fi'da qurilmalar bir-birini ko'rmaydi.
3. Telefonga **Zoiper** (yoki Linphone) o'rnating. Yangi hisob → SIP:
   - Foydalanuvchi: `sinov` (istalgan nom)
   - Parol: istalgan narsa (sinov serveri parol tekshirmaydi)
   - Domain / server: logdagi manzil, masalan `192.168.1.5:5060`
   - Transport: UDP
4. Istalgan raqamni tering (masalan `100`). AI operator salom beradi.
5. Mac «Python kiruvchi ulanishlarga ruxsat berilsinmi?» deb so'rasa: **Ruxsat berish**.

Cheklovlar: faqat shu Wi-Fi tarmog'ida ishlaydi. Parol yo'q, shuning uchun jamoat Wi-Fi'da yoqib qo'ymang. Ish tugagach `.env` da `SINOV_SIP=0` qiling.

## Jonli rejim (Gemini Live)

`.env` da `SUHBAT_REJIMI=live` bo'lsa, ovoz to'g'ridan-to'g'ri Gemini Live'ga oqim bo'lib boradi va AI ovoz bilan javob beradi. Mijoz gapi tugagandan javobgacha odatda ~1 soniya ketadi (oddiy rejimda 4–9 s).

- Telefon (Zoiper, Asterisk) va brauzer qo'ng'iroqlari ikkalasi ham shu rejimda ishlaydi.
- Live ulanmasa yoki uzilsa, qo'ng'iroq o'zi oddiy rejimga (STT → AI → TTS) o'tadi.
- Mijoz gapi qachon tugaganini brauzer va server o'zi aniqlaydi: 0,7 s jimlik — gap tugadi. Gemini'ning o'z aniqlagichiga qaytish: `LIVE_VAD=avto` (tavsiya etilmaydi: gap orasidagi pauzada javob berib yuboradi).
- Model va ovozni almashtirish: `LIVE_MODEL=gemini-4-live`, `LIVE_OVOZ=Kore`.
- Oddiy rejimga qaytish: `SUHBAT_REJIMI=` (bo'sh) qilib, serverni qayta ishga tushiring.

## Telegram bot: buyurtmani rasmiylashtirish

AI telefonda mahsulot, ism va telefon raqamini oladi (raqamni qaytarib aytib tasdiqlatadi) va buyurtmani CRM'ga yozadi.
Keyin mijozni Telegram botga yo'naltiradi. Botda mijoz:

1. «📱 Raqamni yuborish» tugmasini bosadi (Telegram raqamni o'zi tasdiqlaydi, begona buyurtmani ko'rib bo'lmaydi);
2. buyurtma ma'lumotlarini tasdiqlaydi yoki ismini tuzatadi, xohlasa bekor qiladi;
3. manzilni yozadi yoki joylashuvni yuboradi (avvalgi manzilni ham tanlash mumkin), yetkazib berish vaqtini tanlaydi;
4. to'lov usulini tanlaydi: yetkazilganda naqd yoki karta; Click/Payme sozlangan bo'lsa, onlayn to'lov tugmasi chiqadi.

Shundan keyin buyurtma «tasdiqlangan» bo'ladi. CRM'da holat (yo'lda, yetkazildi...) yoki to'lov o'zgarsa,
bot mijozga o'zi xabar yuboradi.

- Sozlash: `../Proekt/.env` da `TELEGRAM_BOT_TOKEN`. Bot Sado server bilan birga ishga tushadi.
- Menejerga xabar: `TELEGRAM_CHAT_ID` ga menejer (yoki guruh) chat ID sini yozing.
- Onlayn to'lov: `CLICK_*` yoki `PAYME_*` qiymatlari.
- Tasdiqlanmagan buyurtmalar: botga kirmagan mijozga darhol SMS ketadi (Eskiz.uz sozlangan bo'lsa),
  1 soatdan keyin mijozga eslatma (bot yoki SMS), 24 soatdan keyin menejerga «mijoz bilan bog'laning» xabari.
  Vaqtlar: `ESLATMA_DAQIQA`, `MENEJER_ESLATMA_SOAT`. SMS: `ESKIZ_EMAIL`, `ESKIZ_PAROL`, `ESKIZ_FROM`.
- Botni o'chirish: `TELEGRAM_BOT=0`.
- Bitta token bilan faqat bitta server ishlashi mumkin: ikkinchisi ishga tushsa, Telegram xato beradi.

## Chiquvchi qo'ng'iroqlar

AI mijozga o'zi qo'ng'iroq qiladi. Vazifalar CRM'dagi buyurtmalarga qarab avtomatik paydo bo'ladi
va panelning «Hisobot» sahifasida ko'rinadi:

- **Buyurtmani tasdiqlash:** buyurtma 2 soatdan beri Telegram botda tasdiqlanmagan va mijoz botga kirmagan.
- **Yetkazib berishni kelishish:** yetkazib berish kuni (botda «Bugun», «Ertaga» yoki «Indinga» tanlangan bo'lsa).
- **Fikr so'rash:** buyurtma «yetkazildi» bo'lganidan bir kun keyin.

Qo'ng'iroqlar faqat 10:00–20:00 da va bittadan qilinadi. Mijoz javob bermasa, 1 soatdan keyin yana urinadi
(ko'pi bilan 3 marta).

- Avtomatik qo'ng'iroq: `.env` da `CHIQUVCHI=1`. Sukut bo'yicha o'chiq, faqat paneldagi «Qo'ng'iroq qilish» tugmasi ishlaydi.
- **Sinovda** hamma chiquvchi qo'ng'iroqlar sinov SIP serveriga ulangan Zoiper'ga boradi, mijozning haqiqiy raqamiga emas.
- Haqiqiy raqamlarga qo'ng'iroq qilish uchun operatordan SIP liniya kerak. Bu hali qilinmagan.

## Hisobot

Panelning «Hisobot» sahifasida quyidagilar ko'rinadi:

- qo'ng'iroqlar soni va ulardan nechtasi buyurtma bilan tugagani;
- javob vaqti (o'rtacha va 90%);
- suhbatlar davomiyligi;
- Gemini xarajati (taxminiy, `LIVE_NARX_DAQIQA_USD`);
- qo'ng'iroq qanday tugagani;
- buyurtmasiz tugagan qo'ng'iroqlar va AI'ning oxirgi gapi: mijoz qayerda yo'qotilayotganini shundan ko'rasiz.

## Suhbat yozuvlari

Har bir telefon qo'ng'iroq'i `data/yozuvlar/<raqam>.wav` ga yoziladi. Faylda chap kanalda mijoz,
o'ng kanalda AI eshitiladi. Ovozlar vaqt bo'yicha mos keladi, ya'ni yozuv mijoz eshitgan suhbatning aynan o'zi.
Yozuvni panelning «Suhbatlar tarixi» sahifasida tinglaysiz.

90 kundan eski yozuvlar avtomatik o'chiriladi (`YOZUV_KUN`). Yozuvlarda shaxsiy ma'lumot bor,
shuning uchun ular git'ga tushmaydi.

## Operator ovozi

- **Ovozni tanlash.** «Bilim bazasi → Operator ovozi» da beshta ovoz bor: Kore, Despina, Achernar, Zephyr (ayol)
  va Orus (erkak). «▶ Tinglash» tugmasi tanlangan ovozni telefon sifatida eshittiradi. Bu ovozlar o'zbekchani
  eng aniq talaffuz qilgani uchun tanlangan.
- **Gapirish uslubi.** AI kundalik so'zlashuv tilida gapiradi va ohangini mijozga moslaydi: shikoyatga hamdardlik
  bilan, xursand mijozga quvnoq javob beradi. Omborga qarayotganda «Hozir qarab beraman» deydi, mijoz jim kutib
  qolmaydi.
- **Liniya foni.** AI jim turganda liniyada mutlaq jimlik o'rniga juda past xona foni (−58 dB) eshitiladi.
  Odatdagi qo'ng'iroqdagidek bo'ladi. `FON_SHOVQIN_DB=0` o'chiradi, masalan `-52` balandroq qiladi.
  Hozircha faqat SIP liniyada ishlaydi (Zoiper / sinov SIP server).

## Rus tili

AI o'zbek va rus tillarida gaplashadi.

- **Qo'ng'iroq.** Salom o'zbekcha aytiladi. Mijoz ruscha gapirsa, AI ham ruschaga o'tadi va suhbatni, narxlarni hamda
  buyurtmani ruscha olib boradi.
- **Til eslab qolinadi.** Har bir suhbatning tili saqlanadi. Ruscha gaplashgan suhbat va mijoz panelda «RU» belgisi bilan
  ko'rinadi.
- **Qayta qo'ng'iroq.** Avval ruscha gaplashgan mijoz qayta qo'ng'iroq qilsa, salom ruscha aytiladi. Matnni
  «Bilim bazasi → Ruscha salomlashuv» bo'limida o'zgartirasiz.
- **Telegram bot.** Mijoz telefonda ruscha gaplashgan bo'lsa yoki Telegram'i rus tilida bo'lsa, bot ruscha yozadi.
  Menyudagi «🌐 Русский язык / O'zbek tili» tugmasi bilan mijoz tilni o'zi almashtiradi.
- **SMS** ham mijoz tilida yuboriladi. SMS provayder (Eskiz, Playmobile) matnlarni oldindan tasdiqlaydi.
  Ruscha shablonni ham ularga yuboring: «… ваш заказ #… принят. Чтобы указать адрес и оплату: …».
- **Zaxira (oddiy) rejim:** ruscha nutq kirillda tanib olinadi, ruscha javob rus ovozida o'qiladi
  (Svetlana, operator ovozi erkak bo'lsa Dmitry).

## Jonli operator

Mijoz «odam bilan gaplashmoqchiman» desa, suhbat yozib olinishiga rozi bo'lmasa yoki AI bir savolga
ikki marta javob bera olmasa, AI shunday qiladi:

- mijozning ismi va raqamini aniqlaydi;
- menejerga Telegram'da (`TELEGRAM_CHAT_ID`) mijoz raqami, sababi va suhbatning oxirgi gaplarini yuboradi;
- panelning «Murojaatlar» sahifasida bugungi muddat bilan murojaat ochadi;
- mijozga menejer qachon qo'ng'iroq qilishini aytadi: ish vaqtida «15 daqiqa ichida», kechqurun «ertaga soat 9:00 dan keyin»
  (`OPERATOR_ISH_VAQTI`, `OPERATOR_JAVOB_DAQIQA`).

Qo'ng'iroqni menejer telefoniga to'g'ridan-to'g'ri ulash hali yo'q. Buning uchun server, Asterisk va menejer
uchun SIP liniya kerak. Shular tayyor bo'lganda qo'shiladi.

## Testlar

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

Testlar 1 soniyadan kam vaqtda o'tadi. Ular internetsiz ishlaydi, haqiqiy bazalarga tegmaydi va hech kimga
xabar yubormaydi: har safar vaqtinchalik baza va CRM nusxasi (`../Proekt/database.py`) ishlatiladi.

Gemini bilan haqiqiy qo'ng'iroq testi ham bor. U salom, javob tezligi, xayrlashuv, operator so'rovi va yozuvni
tekshiradi. Bitta ishga tushirish bir necha sent turadi:

```bash
SADO_JONLI=1 .venv/bin/python -m pytest -m jonli
```

## Kerakli narsalar

| Nima | Izoh |
|---|---|
| **VPS server** | Ubuntu 24.04, 2 GB RAM, statik IP. Hozir Amazon Lightsail Frankfurt. Real mijozlar ko'payganda shaxsiy ma'lumotlar qonuni uchun Toshkentdagi serverga ko'chiriladi, skriptlar o'sha-o'sha. |
| **SIP provayder** | 71 kodli raqam, kiruvchi qo'ng'iroqlar uchun SIP trunk, 2 ta liniya, G.711 kodek. |
| **Zoiper** | Telefoningizga bepul ilova — raqam olishdan oldin sinash uchun. |

## 1. Serverga o'rnatish (Amazon Lightsail)

### Server ochish

Lightsail → **Create instance**:

- **Region:** Frankfurt (eu-central-1). Toshkentgacha taxminan 70–90 ms.
- **Platform:** Linux, **Blueprint:** OS Only → **Ubuntu 24.04 LTS**.
- **SSH key:** standart kalitni yuklab oling (*Download default key*). Faylni kompyuterda
  `~/.ssh/sado-server.pem` deb saqlang va terminalda bajaring: `chmod 600 ~/.ssh/sado-server.pem`.
- **Plan:** 2 GB RAM.

Instance ochilgach:

1. **Networking → Static IP** yarating va shu serverga ulang. Ulangan statik IP tekin. Bu IP o'zgarmaydi.
2. **Networking → IPv4 Firewall:** SSH (22/tcp) allaqachon ochiq. Yana ikkita qoida qo'shing:
   - Custom, **UDP 5070**: Zoiper (SIP);
   - Custom, **UDP 10000–10199**: ovoz (RTP).

   80/443 va 8001/8002 portlarni ochmang. Panelga SSH tunnel orqali kiriladi.

### O'rnatish (kompyuterdan, «Call center» papkasida)

```bash
IP=SERVER_IP   # Lightsail'dagi Static IP
scp -i ~/.ssh/sado-server.pem deploy/* ubuntu@$IP:
ssh -i ~/.ssh/sado-server.pem ubuntu@$IP "sudo bash ornatish.sh $IP"
deploy/yuklash.sh $IP --birinchi
```

Bu buyruqlar quyidagilarni bajaradi:

- `ornatish.sh` serverni tayyorlaydi:
  - Python, ffmpeg va swap o'rnatiladi;
  - Toshkent vaqt mintaqasi qo'yiladi;
  - `sado` foydalanuvchisi yaratiladi;
  - ikkita xizmat ishga tushiriladi: `sado` (8001) va `sado-crm` (8002);
  - Zoiper uchun tasodifiy parol yaratiladi va `/etc/sado.env` ga yoziladi.
- `yuklash.sh --birinchi` kompyuterdan serverga ko'chiradi:
  - kod va CRM (`../Proekt`);
  - `.env` fayllari;
  - mijozlar bazasi, CRM bazasi, suhbat yozuvlari va mahsulot rasmlari.

**Muhim: shundan keyin asosiy nusxa serverdagisi.** Kompyuterdagi Sado'ni to'xtating, aks holda ikkita
Telegram bot bir-biriga xalaqit beradi (409 xatosi). Agar kompyuterda Sado sinov uchun kerak bo'lsa,
uning `.env` fayliga `TELEGRAM_BOT=0` qo'shing.

### Kodni yangilash

Kompyuterda o'zgartirib, git'ga saqlagandan keyin:

```bash
deploy/yuklash.sh SERVER_IP
```

Bu buyruq faqat kodni yuklaydi. Serverdagi bazalar, yozuvlar va `.env` fayllariga tegilmaydi.
`--birinchi` ikkinchi marta ishlamaydi: u serverdagi yangi mijozlarni eski nusxa bilan almashtirib yuborardi.

### Zoiper bilan qo'ng'iroq

Paroli: `ssh -i ~/.ssh/sado-server.pem ubuntu@SERVER_IP sudo grep SINOV_SIP_PAROL /etc/sado.env`

Zoiper → yangi hisob → SIP:

- Foydalanuvchi: `sado`
- Parol: yuqoridagi buyruq chiqargan parol
- Domain: `SERVER_IP:5070`
- Transport: UDP

Endi Zoiper uy Wi-Fi'siga emas, internetga ulanadi. Mobil internetda ham ishlaydi.

Parol himoyasi ham bor: 10 marta noto'g'ri parol yuborgan IP manzil 1 soatga bloklanadi.

### Kuzatish

```bash
ssh -i ~/.ssh/sado-server.pem ubuntu@SERVER_IP
sudo systemctl status sado sado-crm
sudo journalctl -u sado -f          # jonli log
tail -f /opt/sado/logs/sado.log
```

Zaxira nusxa: Telegram bot har kuni soat 22:00 da bazani menejer chatiga yuboradi (`BACKUP_SOAT`).
Lightsail'da qo'shimcha ravishda **Snapshots → Enable automatic snapshots** ni yoqing: butun serverning
kunlik nusxasi, oyiga taxminan 1–2 dollar.

## 1b. Asterisk (provayder ulanganda)

Raqam va SIP provayder bo'lguncha Asterisk kerak emas: Zoiper to'g'ridan-to'g'ri Sado'ga ulanadi.
Provayder ulanganda:

```bash
sudo apt install -y asterisk
asterisk -rx "module show like audiosocket"   # "app_audiosocket.so" va "res_audiosocket.so" ko'rinishi kerak
sudo sed -i 's/^SINOV_SIP=1/SINOV_SIP=0/; s/^AUDIOSOCKET_OCHIQ=0/AUDIOSOCKET_OCHIQ=1/' /etc/sado.env
sudo systemctl restart sado
```

Lightsail firewall'da 5070/udp o'rniga **5060/udp** ni oching.

## 2. Asterisk sozlamalari

```bash
cp /etc/asterisk/pjsip.conf /etc/asterisk/pjsip.conf.asl
cp /etc/asterisk/extensions.conf /etc/asterisk/extensions.conf.asl
cp /opt/sado/asterisk/{pjsip,extensions,rtp}.conf /etc/asterisk/
nano /etc/asterisk/pjsip.conf      # SERVER_IP va SINOV_PAROLI ni almashtiring
systemctl restart asterisk
```

Firewall:

```bash
ufw allow 22/tcp && ufw allow 5060/udp && ufw allow 10000:10200/udp && ufw enable
```

## 3. Zoiper bilan sinov (raqamsiz)

Zoiper → yangi hisob → **SIP**:

- Foydalanuvchi: `sinov`
- Parol: `pjsip.conf` dagi SINOV_PAROLI
- Server (domain): `SERVER_IP`
- Transport: UDP

Ixtiyoriy raqamni tering (masalan `100`). AI operator salom beradi. Suhbat «Suhbatlar tarixi»da paydo bo'ladi.

## 4. Provayderni ulash

Provayder bergan server, login va parolni `pjsip.conf` dagi «PROVAYDER» bo'limiga yozing va o'sha qatorlardagi `;` ni olib tashlang. Keyin:

```bash
asterisk -rx "core reload"
asterisk -rx "pjsip show registrations"   # "Registered" ko'rinishi kerak
```

71 raqamga qo'ng'iroq qilib tekshiring.

## 5. Mobil raqamdan yo'naltirish

Telefonda tering (`+99871XXXXXXX` o'rniga provayder bergan raqam):

| Qachon | Kod |
|---|---|
| 20 s ichida javob bermasam | `**61*+99871XXXXXXX**20#` |
| Band bo'lsam | `**67*+99871XXXXXXX#` |
| O'chiq yoki aloqa yo'q | `**62*+99871XXXXXXX#` |
| Doim | `**21*+99871XXXXXXX#` |
| Hammasini bekor qilish | `##002#` |

Yo'naltirilgan daqiqalar odatda sizning mobil tarifingizdan yechiladi.

## Veb-panelga kirish

Panelga faqat login va parol bilan kiriladi. Birinchi adminni server turgan kompyuterda, loyiha papkasida
yarating. Parol terminalda so'raladi va hech qayerda ochiq ko'rinmaydi:

```bash
.venv/bin/python auth.py admin <login>
```

Qolgan xodimlarni panelning «Xodimlar» sahifasida admin qo'shadi:

| | Admin | Menejer |
|---|---|---|
| Qo'ng'iroqlar, tarix, yozuvlarni tinglash, hisobot | ✓ | ✓ |
| Mijoz va murojaat qo'shish, tahrirlash | ✓ | ✓ |
| Chiquvchi qo'ng'iroq rejalashtirish va bekor qilish | ✓ | ✓ |
| Bilim bazasi va sozlamalar, mahsulot tafsiloti va rasmi | ✓ | — |
| Biror narsani o'chirish | ✓ | — |
| Xodimlar va amallar jurnali | ✓ | — |

- Parollar bazada scrypt xeshi ko'rinishida saqlanadi, ochiq holda emas.
- Kirish 12 soat harakatsiz qolsa tugaydi.
- 5 marta noto'g'ri parol kiritilsa, 5 daqiqa kutish kerak.
- Xodim o'chirilsa yoki paroli almashtirilsa, uning ochiq kirishlari darhol yopiladi.
- Brauzerdagi AI qo'ng'iroq ham faqat kirgan xodimga ishlaydi.

Admin parolini unutsa, terminaldan tiklanadi: `.venv/bin/python auth.py parol <login>`.

Internetga ochganda panelni HTTPS (masalan, Caddy yoki nginx + Let's Encrypt) orqasiga qo'ying:
parol tarmoqda ochiq ketmasin. Ungacha kompyuteringizdan SSH tunnel bilan kiring:

```bash
ssh -L 8001:localhost:8001 root@SERVER_IP
```

So'ng brauzerda `http://localhost:8001` ni oching.

«CRM Ombor» sahifasidagi CRM alohida dastur (8002-port). Uning kirishi bu yerdagi login bilan himoyalanmaydi,
shuning uchun 8002-portni internetga ochmang.

## Muammo bo'lsa

| Belgi | Nimani tekshirish |
|---|---|
| Zoiper ulanmaydi | Parol, `ufw status`, `asterisk -rx "pjsip show endpoints"` |
| Ulanadi, lekin ovoz yo'q yoki bir tomonlama | `external_media_address` = server IP, 10000-10200/udp ochiqmi |
| Qo'ng'iroq darhol uziladi | `journalctl -u sado -n 50` — Sado ishlayaptimi, «Telefon ko'prigi … tinglayapti» bormi |
| Jonli kuzatish | `asterisk -rvvv` va `journalctl -u sado -f` |

## Xavfsizlik

- Asterisk'da tashqariga qo'ng'iroq qilish yo'li yo'q: parol o'g'irlansa ham, hisobingizdan qo'ng'iroq qilib bo'lmaydi.
- SIP paroli uzun va tasodifiy bo'lsin: internetdagi botlar 5060 portini doim tekshiradi.
- Mijozga suhbat yozib olinishini salomlashuvda aytib qo'yish tavsiya etiladi.
