#!/usr/bin/env bash
# Serverni bir marta tayyorlaydi (Ubuntu 22.04/24.04). Serverda: sudo bash ornatish.sh <TASHQI_IP>
# Kod va ma'lumotlarni keyin kompyuterdan deploy/yuklash.sh ko'chiradi.
set -euo pipefail
IP="${1:?Ishlatish: sudo bash ornatish.sh <serverning tashqi IP manzili>}"
[ "$(id -u)" = 0 ] || { echo "sudo bilan ishga tushiring"; exit 1; }

echo "== Paketlar"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q python3-venv python3-pip rsync sqlite3 ffmpeg unattended-upgrades

echo "== Vaqt mintaqasi: Toshkent (hisobot, ish vaqti, eslatmalar shunga qarab)"
timedatectl set-timezone Asia/Tashkent

echo "== Swap (2 GB RAM'da xotira yetmay qolsa, server qulamasin)"
if ! swapon --show | grep -q .; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "== Foydalanuvchi va papkalar"
id sado >/dev/null 2>&1 || useradd --system --home-dir /opt/sado --shell /usr/sbin/nologin sado
mkdir -p /opt/sado /opt/Proekt
chown -R sado:sado /opt/sado /opt/Proekt

echo "== Serverga xos sozlamalar: /etc/sado.env"
if [ ! -f /etc/sado.env ]; then
  PAROL="$(head -c 18 /dev/urandom | base64 | tr -d '/+=' | cut -c1-20)"
  cat > /etc/sado.env <<ENV
# Serverga xos sozlamalar. /opt/sado/.env dagidan ustun turadi.
CRM_PROJECT_DIR=/opt/Proekt
PROEKT_URL=http://localhost:8002
# Zoiper bilan sinov (provayder ulanguncha): server $IP, port 5070, login sado
SINOV_SIP=1
SINOV_SIP_PORT=5070
SINOV_SIP_IP=$IP
SINOV_SIP_LOGIN=sado
SINOV_SIP_PAROL=$PAROL
AUDIOSOCKET_OCHIQ=0
ENV
  chmod 640 /etc/sado.env && chgrp sado /etc/sado.env
  echo "   Zoiper paroli yaratildi. Ko'rish: sudo grep SINOV_SIP_PAROL /etc/sado.env"
else
  sed -i "s/^SINOV_SIP_IP=.*/SINOV_SIP_IP=$IP/" /etc/sado.env
  echo "   /etc/sado.env bor edi, faqat IP yangilandi"
fi

echo "== systemd xizmatlari"
DIR="$(cd "$(dirname "$0")" && pwd)"
install -m 644 "$DIR/sado.service" "$DIR/sado-crm.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable sado sado-crm >/dev/null

echo
echo "Tayyor. Endi kompyuterdan: deploy/yuklash.sh $IP --birinchi"
