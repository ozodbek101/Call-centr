#!/usr/bin/env bash
# Kompyuterdan serverga kodni yuklaydi va xizmatlarni qayta ishga tushiradi.
#
#   deploy/yuklash.sh <IP>              — faqat kod (ma'lumotlar serverda qoladi)
#   deploy/yuklash.sh <IP> --birinchi   — birinchi marta: kod + .env + bazalar, yozuvlar, rasmlar
#
# SSH: foydalanuvchi SADO_SSH_USER (sukut: ubuntu), kalit SADO_SSH_KALIT (sukut: ~/.ssh/sado-server.pem)
set -euo pipefail
IP="${1:?Ishlatish: deploy/yuklash.sh <IP> [--birinchi]}"
BIRINCHI=0; [ "${2:-}" = "--birinchi" ] && BIRINCHI=1
SADO="$(cd "$(dirname "$0")/.." && pwd)"
PROEKT="${PROEKT_DIR:-$SADO/../Proekt}"
KALIT="${SADO_SSH_KALIT:-$HOME/.ssh/sado-server.pem}"
SERVER="${SADO_SSH_USER:-ubuntu}@$IP"
SSH=(ssh -i "$KALIT" -o StrictHostKeyChecking=accept-new "$SERVER")
RSYNC=(rsync -az --rsync-path="sudo rsync" -e "ssh -i $KALIT -o StrictHostKeyChecking=accept-new")
[ -f "$KALIT" ] || { echo "SSH kalit topilmadi: $KALIT"; exit 1; }
[ -f "$PROEKT/database.py" ] || { echo "CRM papkasi topilmadi: $PROEKT"; exit 1; }

if [ $BIRINCHI = 1 ] && "${SSH[@]}" "sudo test -s /opt/sado/data/callcenter.db"; then
  echo "Serverda baza allaqachon bor. --birinchi uni ustidan yozib yuboradi — to'xtatildi."
  echo "(Server endi asosiy: undagi mijozlar va buyurtmalar kompyuterdagidan yangiroq.)"
  exit 1
fi

echo "== Kod: Sado"
"${RSYNC[@]}" --delete \
  --exclude .git --exclude .venv --exclude __pycache__ --exclude .pytest_cache \
  --exclude /data --exclude /logs --exclude /ovoz-namunalar --exclude .env --exclude '*.db' \
  "$SADO/" "$SERVER:/opt/sado/"
echo "== Kod: CRM"
"${RSYNC[@]}" --delete \
  --exclude .git --exclude .venv --exclude __pycache__ --exclude .env --exclude '*.db' --exclude '*.db-*' \
  "$PROEKT/" "$SERVER:/opt/Proekt/"

if [ $BIRINCHI = 1 ]; then
  echo "== Ma'lumotlar (bazalardan izchil nusxa olinadi)"
  T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
  mkdir -p "$T/data"
  sqlite3 "$SADO/data/callcenter.db" ".backup '$T/data/callcenter.db'"
  sqlite3 "$PROEKT/crm_ombor.db" ".backup '$T/crm_ombor.db'"
  for d in yozuvlar mahsulot_rasmlari; do [ -d "$SADO/data/$d" ] && cp -R "$SADO/data/$d" "$T/data/"; done
  "${RSYNC[@]}" "$T/data/" "$SERVER:/opt/sado/data/"
  "${RSYNC[@]}" "$T/crm_ombor.db" "$SERVER:/opt/Proekt/crm_ombor.db"
  echo "== .env fayllari (kalitlar shifrlangan SSH orqali ketadi)"
  "${RSYNC[@]}" --chmod=F600 "$SADO/.env" "$SERVER:/opt/sado/.env"
  "${RSYNC[@]}" --chmod=F600 "$PROEKT/.env" "$SERVER:/opt/Proekt/.env"
fi

echo "== Kutubxonalar va qayta ishga tushirish"
"${SSH[@]}" 'sudo bash -s' <<'REMOTE'
set -euo pipefail
for d in /opt/sado /opt/Proekt; do
  [ -x "$d/.venv/bin/python" ] || python3 -m venv "$d/.venv"
  "$d/.venv/bin/pip" install -q --disable-pip-version-check -r "$d/requirements.txt"
done
mkdir -p /opt/sado/data /opt/sado/logs
chown -R sado:sado /opt/sado /opt/Proekt
systemctl restart sado-crm sado
sleep 4
systemctl is-active --quiet sado-crm && echo "CRM: ishlayapti" || { echo "CRM ishga tushmadi:"; journalctl -u sado-crm -n 20 --no-pager; }
systemctl is-active --quiet sado && echo "Sado: ishlayapti" || { echo "Sado ishga tushmadi:"; journalctl -u sado -n 30 --no-pager; }
curl -s -o /dev/null -w "Panel javobi: %{http_code}\n" http://127.0.0.1:8001/kirish || true
grep -E "Sinov SIP|Telegram|ERROR" /opt/sado/logs/sado.log 2>/dev/null | tail -5 || true
REMOTE
