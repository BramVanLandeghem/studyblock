#!/usr/bin/env bash
set -euo pipefail
[ "$EUID" -eq 0 ] || { echo "Voer uit met: sudo ./uninstall.sh"; exit 1; }

/usr/bin/python3 /usr/local/lib/studyblock/studyblock.py cleanup "$@"
systemctl disable --now studyblock || true
rm -f /etc/systemd/system/studyblock.service /usr/local/bin/studyblock
rm -rf /usr/local/lib/studyblock /etc/studyblock
systemctl daemon-reload
echo "studyblock verwijderd (je statistieken staan nog in /var/lib/studyblock)."
