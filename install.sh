#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -eq 0 ]]; then
  echo "Bitte als normaler Benutzer ausfuehren, nicht mit sudo." >&2
  exit 1
fi

QUELLVERZEICHNIS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ZIELVERZEICHNIS="${HOME}/kuechenwaechter"
DIENSTVERZEICHNIS="${HOME}/.config/systemd/user"

sudo apt update
sudo apt install --yes python3 mpv ffmpeg alsa-utils curl i2c-tools python3-smbus

if [[ "${QUELLVERZEICHNIS}" != "${ZIELVERZEICHNIS}" ]]; then
  mkdir -p "${ZIELVERZEICHNIS}"
  install -m 0755 "${QUELLVERZEICHNIS}/kuechenwaechter.py" "${ZIELVERZEICHNIS}/kuechenwaechter.py"
  install -m 0644 "${QUELLVERZEICHNIS}/lcd.py" "${ZIELVERZEICHNIS}/lcd.py"
  install -m 0644 "${QUELLVERZEICHNIS}/telegram_bot.py" "${ZIELVERZEICHNIS}/telegram_bot.py"
  install -m 0644 "${QUELLVERZEICHNIS}/audio_formate.py" "${ZIELVERZEICHNIS}/audio_formate.py"
  install -m 0644 "${QUELLVERZEICHNIS}/telegram.example.json" "${ZIELVERZEICHNIS}/telegram.example.json"
  install -m 0755 "${QUELLVERZEICHNIS}/alarm.py" "${ZIELVERZEICHNIS}/alarm.py"
  mkdir -p "${ZIELVERZEICHNIS}/audio/alarm"
  find "${QUELLVERZEICHNIS}/audio/alarm" -maxdepth 1 -type f \
    \( -iname '*.wav' -o -iname '*.mp3' -o -iname '*.aac' -o -iname '*.m4a' -o -iname '*.mp4' \
       -o -iname '*.ogg' -o -iname '*.oga' -o -iname '*.opus' -o -iname '*.flac' -o -iname '*.wma' \
       -o -iname '*.aif' -o -iname '*.aiff' \) \
    -exec install -m 0644 {} "${ZIELVERZEICHNIS}/audio/alarm/" \;
  install -m 0644 "${QUELLVERZEICHNIS}/alarm_ende.wav" "${ZIELVERZEICHNIS}/alarm_ende.wav"
  install -m 0644 "${QUELLVERZEICHNIS}/test_kuechenwaechter.py" "${ZIELVERZEICHNIS}/test_kuechenwaechter.py"
  install -m 0644 "${QUELLVERZEICHNIS}/test_telegram.py" "${ZIELVERZEICHNIS}/test_telegram.py"
  install -m 0644 "${QUELLVERZEICHNIS}/test_audio_formate.py" "${ZIELVERZEICHNIS}/test_audio_formate.py"
fi

if [[ ! -f "${ZIELVERZEICHNIS}/config.json" ]]; then
  install -m 0600 "${QUELLVERZEICHNIS}/config.json" "${ZIELVERZEICHNIS}/config.json"
  echo "Konfiguration angelegt: ${ZIELVERZEICHNIS}/config.json"
else
  echo "Vorhandene Konfiguration bleibt unveraendert."
fi

if [[ ! -f "${ZIELVERZEICHNIS}/telegram.json" ]]; then
  install -m 0600 "${QUELLVERZEICHNIS}/telegram.example.json" "${ZIELVERZEICHNIS}/telegram.json"
  echo "Deaktivierte Telegram-Konfiguration angelegt: ${ZIELVERZEICHNIS}/telegram.json"
fi

mkdir -p "${DIENSTVERZEICHNIS}"
install -m 0644 \
  "${QUELLVERZEICHNIS}/systemd/kuechenwaechter.service" \
  "${DIENSTVERZEICHNIS}/kuechenwaechter.service"

systemctl --user daemon-reload
sudo loginctl enable-linger "${USER}"
systemctl --user enable --now kuechenwaechter.service

echo
echo "Installation abgeschlossen. Naechste Schritte:"
echo "1. ${ZIELVERZEICHNIS}/config.json an das Geraet anpassen."
echo "2. Shelly-WLAN und Bluetooth-Musikbox verbinden."
echo "3. python3 ${ZIELVERZEICHNIS}/kuechenwaechter.py --pruefen"
echo "4. systemctl --user restart kuechenwaechter.service"
echo "5. systemctl --user status kuechenwaechter.service"
