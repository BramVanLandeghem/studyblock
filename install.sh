#!/usr/bin/env bash
set -euo pipefail
[ "$EUID" -eq 0 ] || { echo "Voer uit met: sudo ./install.sh"; exit 1; }
cd "$(dirname "$0")"

apt-get install -y python3-opencv python3-qrcode python3-matplotlib
apt-get install -y python3-pyzbar || echo "(pyzbar niet geïnstalleerd: alleen QR-codes, geen gewone barcodes)"

install -d /usr/local/lib/studyblock
install -m 755 studyblock.py /usr/local/lib/studyblock/studyblock.py
ln -sf /usr/local/lib/studyblock/studyblock.py /usr/local/bin/studyblock
install -m 644 studyblock.service /etc/systemd/system/studyblock.service

systemctl daemon-reload
systemctl enable --now studyblock

# meegeleverde, ondertekende Firefox-extensie installeren (indien aanwezig)
XPI=$(ls dist/*.xpi 2>/dev/null | head -n1 || true)
if [ -n "$XPI" ]; then
    /usr/bin/python3 /usr/local/lib/studyblock/studyblock.py install-extension "$XPI"
fi

echo
echo "Geïnstalleerd. Volgende stap:"
echo "  sudo studyblock init              # je bestaande Foqos-code scannen"
echo "  sudo studyblock init --generate   # of een nieuwe QR-code maken"
echo "  sudo studyblock phone-setup       # gegevens voor de koppeling met iPhone/iPad"
