# Küchenwächter für Raspberry Pi

Lokale Python-Anwendung für einen Shelly Plug S. Nach einer einstellbaren Verzögerung oberhalb des Leistungsschwellenwerts spielt sie einen Daueralarm ab. Sobald die Leistung unter den Schwellenwert fällt, stoppt der Alarm sofort und ein separater Endton ertönt einmal.

- Shelly Plug S Gen1 sowie Gen2/Gen3 werden automatisch erkannt.
- Kein Internet und keine Shelly-Cloud erforderlich.
- Netzwerkfehler werden protokolliert und nicht als Gerätelaufzeit gewertet.
- Autostart über einen systemd-Benutzerdienst.
- Optionales LCD 20x4 mit PCF8574-I²C-Adapter für Leistung, Schwellenwert und Alarmstatus.
- Optionaler Telegram-Bot für Status, Alarm- und Shelly-Steuerung sowie Wiedergabe hochgeladener Audiodateien mit Loop.

## Dateien

| Datei | Zweck |
|---|---|
| `kuechenwaechter.py` | Anwendung und Kommandozeilen-Prüfungen |
| `lcd.py` | Ansteuerung und Textdarstellung für das optionale LCD 20x4 |
| `telegram_bot.py` | Telegram-API, Zugriffskontrolle, Befehle und Audio-Upload |
| `telegram.example.json` | Deaktivierte Beispielkonfiguration für den Telegram-Bot |
| `config.json` | Shelly-Adresse, Schwellenwert, Zeiten und LCD-Einstellungen |
| `audio/alarm/` | Audiodateien für den Daueralarm; jeder Alarm wählt zufällig eine Datei |
| `audio_formate.py` | Unterstützte Formate, Prüfung per `ffprobe` und WAV-Umwandlung per `ffmpeg` für `aplay` |
| `alarm_ende.wav` | Einmaliger Endton nach Unterschreiten des Schwellenwerts |
| `test_kuechenwaechter.py` | Automatisierte Tests ohne reale Hardware |
| `test_telegram.py` | Telegram- und Fernsteuerungstests mit simulierten Schnittstellen |
| `install.sh` | Installation und Autostart auf Raspberry Pi OS |
| `systemd/kuechenwaechter.service` | Benutzerdienst für den Autostart |

## 1. Shelly und Raspberry Pi vorbereiten

1. Zulässige Last des Shelly und Anschlussleistung des Haushaltsgeräts prüfen.
2. Haushaltsgerät über den Shelly anschließen; den Shelly-Ausgang eingeschaltet lassen.
3. Raspberry Pi mit dem WLAN des Shelly verbinden. Im Auslieferungszustand ist der Shelly üblicherweise unter `192.168.33.1` erreichbar:

```bash
sudo nmcli device wifi list
sudo nmcli device wifi connect "SHELLY-WLAN-NAME"
ping -c 3 192.168.33.1
```

Falls für den Shelly ein Passwort gesetzt wurde:

```bash
sudo nmcli device wifi connect "SHELLY-WLAN-NAME" password "PASSWORT"
```

4. Bluetooth-Musikbox koppeln und verbinden:

```bash
bluetoothctl
```

In der Bluetooth-Konsole:

```text
power on
agent on
default-agent
scan on
pair AA:BB:CC:DD:EE:FF
trust AA:BB:CC:DD:EE:FF
connect AA:BB:CC:DD:EE:FF
scan off
quit
```

Danach den Bluetooth-Ausgang als Standard festlegen:

```bash
pactl list sinks short
pactl set-default-sink "NAME_DES_BLUETOOTH_AUSGANGS"
```

## 2. Direkter Test auf dem Mac

Die Anwendung kann vor der Übertragung auf den Pi direkt auf dem Mac getestet werden. `afplay` ist bereits in macOS enthalten; `audio_player` muss dafür auf `auto` stehen.

1. Mac mit dem Shelly-WLAN verbinden.
2. Im Terminal in das Projektverzeichnis wechseln:

```bash
cd "/Volumes/MacBookSDXC/Projects/STUDY/PD_Interaktion/PD_Interaktion"
python3 kuechenwaechter.py --alarm-test
python3 kuechenwaechter.py --pruefen
python3 kuechenwaechter.py
```

Beim Dauerbetrieb erscheinen die Messwerte im Terminal. Beenden mit `Strg+C`. Ohne Shelly-WLAN schlägt `--pruefen` mit einer Zeitüberschreitung fehl.

## 3. Installation auf dem Raspberry Pi

Die Projektdateien auf den Raspberry Pi kopieren, in das Projektverzeichnis wechseln und ausführen:

```bash
chmod +x install.sh
./install.sh
```

Das Skript installiert `python3`, `mpv`, `ffmpeg`, `alsa-utils`, `curl` sowie die optional benötigten I²C-Werkzeuge, kopiert die Anwendung nach `$HOME/kuechenwaechter` und aktiviert den Autostart. Eine dort vorhandene `config.json` wird bei einer späteren Installation nicht überschrieben. Für die Paketinstallation wird einmalig Internetzugang benötigt.

## 4. Konfiguration

```bash
nano "$HOME/kuechenwaechter/config.json"
```

Beispiel:

```json
{
  "shelly_url": "http://192.168.33.1",
  "schwellenwert_watt": 10.0,
  "alarm_nach_sekunden": 60,
  "abfrageintervall_sekunden": 2,
  "http_timeout_sekunden": 3,
  "alarm_datei": "audio/alarm",
  "alarm_ende_datei": "alarm_ende.wav",
  "audio_player": "aplay",
  "audio_geraet": "plughw:CARD=Headphones,DEV=0",
  "lcd_aktiviert": true,
  "lcd_i2c_bus": 1,
  "lcd_i2c_adresse": "0x27"
}
```

| Parameter | Bedeutung |
|---|---|
| `shelly_url` | Lokale HTTP-Adresse des Shelly |
| `schwellenwert_watt` | Leistung, ab der das Gerät als aktiv gilt |
| `alarm_nach_sekunden` | Durchgehende Aktivzeit bis zum Start des Daueralarms |
| `abfrageintervall_sekunden` | Abstand zwischen zwei Messungen |
| `http_timeout_sekunden` | Maximale Wartezeit einer HTTP-Anfrage |
| `alarm_datei` | Verzeichnis mit Alarmdateien oder eine einzelne Audiodatei, relativ zum Anwendungsverzeichnis oder absolut |
| `alarm_ende_datei` | Einmaliger Endton relativ zum Anwendungsverzeichnis oder absolut |
| `audio_player` | `auto` verwendet `afplay` auf macOS und `mpv` auf dem Pi; alternativ direkt `afplay`, `mpv` oder `aplay` |
| `audio_geraet` | Optional ein ALSA-Gerät für `aplay` oder ein Audiogerät für `mpv`; leer verwendet die Standardeinstellung |
| `lcd_aktiviert` | `true` aktiviert die LCD-Ausgabe; `false` deaktiviert sie |
| `lcd_i2c_bus` | I²C-Bus des Raspberry Pi, beim Pi 4 normalerweise `1` |
| `lcd_i2c_adresse` | Vom Scanner ermittelte Adresse, häufig `"0x27"` oder `"0x3F"` |

Mit `"alarm_datei": "audio/alarm"` werden alle Audiodateien aus `audio/alarm/` berücksichtigt (WAV, MP3, AAC, M4A/MP4, OGG, OPUS, FLAC, WMA und AIFF). Jeder neue automatische Alarm und jeder Aufruf von `/alarm_an` wählt zufällig eine Datei aus. Standardmäßig bleibt diese Auswahl während der Dauerwiedergabe gleich. Mit `/alarmton_rotation` wechselt der Alarm nach jedem Dateiende zum nächsten Ton (alphabetisch, am Ende wieder von vorn); `/alarmton_zufall` stellt das Standardverhalten wieder her. Die Umschaltung gilt sofort, auch für einen laufenden Alarm, und wird in `einstellungen.json` gespeichert, damit sie einen Neustart übersteht. Für die Loop-Wiedergabe hochgeladener Dateien gilt die Rotation nicht. Weitere Alarmtöne werden einfach in diesem Verzeichnis abgelegt. Ein Neustart ist dafür nicht erforderlich.

`mpv` spielt alle Formate direkt ab. Bei `"audio_player": "aplay"` wandelt `ffmpeg` Nicht-WAV-Dateien einmalig in eine PCM-WAV um und legt sie in `~/.cache/kuechenwaechter/wav/` ab. Beim Programmstart werden die Alarmtöne vorab umgewandelt, damit der Alarm ohne Verzögerung startet. Eine nicht lesbare Datei wird übersprungen und im Protokoll gemeldet; dann wird ein anderer Alarmton gewählt.

Die Werte müssen am realen Gerät kalibriert werden. Bei stark schwankender Leistung stoppt jeder Messwert unter dem Schwellenwert den Daueralarm sofort und löst den Endton aus. Der Schwellenwert sollte deshalb niedrig genug sein, um normale Programmpausen nicht als Ende zu werten.

### Ton über die 3,5-mm-Klinkenbuchse

Auf dem Raspberry Pi 4 wird die Buchse üblicherweise als ALSA-Karte `Headphones` erkannt. Das lässt sich mit `aplay -l` prüfen. Für die direkte Wiedergabe ohne PulseAudio oder PipeWire werden folgende Werte verwendet:

```json
"audio_player": "aplay",
"audio_geraet": "plughw:CARD=Headphones,DEV=0"
```

Lautstärke einstellen und Alarm direkt testen:

```bash
amixer -c 0 sset PCM 100%
aplay -D plughw:CARD=Headphones,DEV=0 "$HOME/kuechenwaechter/audio/alarm/alarm.wav"
python3 "$HOME/kuechenwaechter/kuechenwaechter.py" --alarm-test
```

Die Mixer-Prozentangabe ist nicht linear: Auf dem getesteten Pi entsprachen 70 % nur −27,92 dB und waren zu leise. Die Lautstärke sollte deshalb mit angeschlossenem Lautsprecher angepasst werden.

### LCD 20x4 mit I²C-Adapter

Für den PCF8574-Adapter werden SDA, SCL, GND und die passende Versorgungsspannung angeschlossen. Beim Raspberry Pi 4 sind SDA an GPIO 2 beziehungsweise Pin 3 und SCL an GPIO 3 beziehungsweise Pin 5. Die I²C-Pull-ups müssen auf 3,3 V liegen; die GPIOs des Pi sind nicht 5-V-tolerant.

I²C aktivieren und die Adresse ermitteln:

```bash
sudo apt update
sudo apt install i2c-tools python3-smbus
sudo raspi-config nonint do_i2c 0
sudo reboot
```

Nach dem Neustart:

```bash
i2cdetect -y 1
```

Die angezeigte Adresse in `lcd_i2c_adresse` eintragen. Der Treiber unterstützt die übliche PCF8574-Verdrahtung mit Hintergrundbeleuchtung und LCD im 4-Bit-Modus. Danach zeigt dieser Befehl ohne Shelly- oder Audioprüfung einen Beispieltext an:

```bash
python3 "$HOME/kuechenwaechter/kuechenwaechter.py" --lcd-test
```

Die vier Zeilen zeigen:

```text
Kuechenwaechter
Leistung: 123.4 W
Schwelle: 10.0 W
Alarm in 25 s
```

Das LCD aktualisiert Countdown und Alarmdauer jede Sekunde; die Shelly-Messwerte werden weiterhin im konfigurierten `abfrageintervall_sekunden` gelesen. Während eines Alarms erscheinen Alarmstatus und die seit dem tatsächlichen Alarmstart vergangene Zeit, beginnend bei `0 s`. Bei einem Messfehler zeigt das Display eine Netzwerk- beziehungsweise Shelly-Fehlermeldung. Ein LCD-Fehler wird protokolliert; die Leistungsüberwachung und der Alarm laufen im Normalbetrieb weiter.

### Optionaler Telegram-Bot

Für Telegram benötigt der Raspberry Pi Internet. Die lokale Messung, LCD-Anzeige und Alarmausgabe laufen bei einem Internetausfall weiter. Telegram-Nachrichten und hochgeladene Audiodateien werden über die Telegram-Server übertragen.

1. Bei `@BotFather` in Telegram mit `/newbot` einen Bot anlegen und das Token kopieren.
2. Im Projektverzeichnis eine geschützte Konfiguration anlegen:

   ```bash
   cd "$HOME/kuechenwaechter"
   cp -n telegram.example.json telegram.json
   chmod 600 telegram.json
   nano telegram.json
   ```

3. `aktiviert` auf `true` setzen und das Token eintragen. Die Benutzerliste kann für den ersten Start leer bleiben:

   ```json
   {
     "aktiviert": true,
     "bot_token": "BOT_TOKEN",
     "erlaubte_benutzer_ids": [],
     "max_audio_bytes": 10485760,
     "max_audio_sekunden": 300
   }
   ```

4. Den Küchenwächter starten und dem eigenen Bot `/start` schreiben. Da noch keine Benutzer-ID freigegeben ist, antwortet er nur mit der eigenen numerischen Benutzer-ID.
5. Diese ID bei `erlaubte_benutzer_ids` eintragen, beispielsweise `[123456789]`, und den Küchenwächter beziehungsweise seinen Dienst neu starten. Weitere IDs können durch Kommas getrennt ergänzt werden. Nicht freigegebene Benutzer können keine Befehle ausführen oder Dateien hochladen.

Befehle:

| Befehl | Funktion |
|---|---|
| `/status` | Leistung, Shelly-Ausgang, Überwachung, Alarmton, Loop und Audiodatei |
| `/alarm_an` | Alarmton aus `audio/alarm/` wiederholt abspielen |
| `/alarmton_zufall` | Je Alarm einmal zufällig einen Ton wählen und wiederholen (Standard) |
| `/alarmton_rotation` | Mit zufälligem Ton beginnen, nach jedem Dateiende zum nächsten Ton im Verzeichnis wechseln |
| `/alarmton_waehlen` | Alle Alarmtöne als Knöpfe anzeigen; der gewählte Ton wird bei jedem Alarm gespielt |
| `/schwellenwert` | Schwellenwert ändern: Vorschläge antippen oder Zahl senden; direkt auch `/schwellenwert 15` |
| `/alarm_aus` | Alarmton stoppen; die Leistungsüberwachung bleibt eingeschaltet |
| `/strom_an` | Shelly-Ausgang einschalten |
| `/strom_aus` | Hinweis auf die erforderliche Bestätigung anzeigen |
| `/strom_aus_bestaetigen` | Shelly-Ausgang wirklich ausschalten |
| `/abspielen` | Zuletzt hochgeladene Audiodatei abspielen |
| `/loop_an` | Loop für die nächste Wiedergabe aktivieren |
| `/loop_aus` | Loop für die nächste Wiedergabe deaktivieren |
| `/wiedergabe_stop` | Hochgeladene Wiedergabe beenden |
| `/hilfe` | Befehlsübersicht |
| `/knoepfe` | Knöpfe unter dem Eingabefeld einblenden |
| `/knoepfe_aus` | Knöpfe ausblenden |

Für die Bedienung am Smartphone gibt es Knöpfe unter dem Eingabefeld (Status, Alarm an/aus, Ton: Zufall/Rotation, Ton wählen, Schwellenwert, Strom an/aus, Abspielen/Stopp, Loop an/aus, Hilfe). Sie erscheinen bei `/start` oder `/knoepfe` und lassen sich mit `/knoepfe_aus` entfernen oder über das Tastatursymbol in Telegram einklappen. „Strom aus“ fragt mit eigenen Knöpfen nach einer Bestätigung; danach erscheinen wieder die normalen Knöpfe. Startet der Alarm automatisch, weil die Leistung zu lange über dem Schwellenwert liegt, schickt der Bot allen freigegebenen Benutzern eine Meldung mit Leistung, Schwellenwert und gespieltem Alarmton; eine zweite folgt, wenn die Leistung wieder darunter fällt. Die Meldung kommt nur bei Benutzern an, die den Bot mindestens einmal mit `/start` angeschrieben haben.

Ein per Telegram gesetzter Schwellenwert (mehr als 0 bis 100000 W) gilt ab der nächsten Messung und hat Vorrang vor `schwellenwert_watt` in `config.json`. Er wird wie Alarmton-Modus und fester Ton in `einstellungen.json` gespeichert. Um wieder den Wert aus `config.json` zu verwenden, den Eintrag `schwellenwert_watt` aus `einstellungen.json` löschen und den Dienst neu starten. Fehlt ein fest gewählter Ton später im Verzeichnis, wird zufällig gewählt und eine Warnung protokolliert.

Zusätzlich trägt der Bot beim Start alle Befehle in das Telegram-Menü (Schaltfläche „Menü“ links neben dem Eingabefeld) ein.

Eine Audiodatei als Dokument an den Bot senden. Akzeptiert werden WAV, MP3, AAC, M4A/MP4, OGG, OPUS, FLAC, WMA und AIFF, standardmäßig bis 10 MiB und 300 Sekunden. Nicht-WAV-Dateien prüft `ffprobe` auf eine gültige Tonspur und die Dauer. Die Datei wird mit ihrer Endung als `audio_uploads/letzte.<endung>` gespeichert und ersetzt die vorherige erst nach erfolgreicher Prüfung. Telegram-Sprachnachrichten werden nicht angenommen; die Datei muss als Dokument gesendet werden.

`telegram.json` und das Verzeichnis `audio_uploads/` sind in `.gitignore` eingetragen. Das Bot-Token gehört nicht in Git oder in Nachrichten an andere Personen.

## 5. Einzeln prüfen

Audioausgabe ohne Shelly testen:

```bash
python3 "$HOME/kuechenwaechter/kuechenwaechter.py" --alarm-test
```

Konfiguration, Audio und Shelly-Messung testen:

```bash
python3 "$HOME/kuechenwaechter/kuechenwaechter.py" --pruefen
```

Manueller Dauerbetrieb:

```bash
python3 "$HOME/kuechenwaechter/kuechenwaechter.py"
```

Beenden mit `Strg+C`.

## 6. Autostart und Protokolle

Nach einer Konfigurationsänderung:

```bash
systemctl --user restart kuechenwaechter.service
```

Status und laufende Meldungen:

```bash
systemctl --user status kuechenwaechter.service
journalctl --user -u kuechenwaechter.service -f
```

Dienst vorübergehend stoppen beziehungsweise dauerhaft deaktivieren:

```bash
systemctl --user stop kuechenwaechter.service
systemctl --user disable kuechenwaechter.service
```

## 7. Tests

```bash
python3 -m unittest -v test_kuechenwaechter.py test_telegram.py
```

Die Tests benötigen weder einen Shelly noch `mpv`, ein LCD oder einen Telegram-Zugang. Sie prüfen die Alarm- und Resetlogik, Messfehler, Konfiguration, beide Shelly-API-Formen, die Audio- und Shelly-Steuerung, LCD-Ausgaben mit simuliertem Bus sowie Telegram-Befehle, Zugriffskontrolle und Audio-Uploads. Die Formattests mit echten MP3-, AAC-, OGG- und FLAC-Dateien laufen nur, wenn `ffmpeg` installiert ist, und werden sonst übersprungen.

Für einen schnellen Praxistest kann `alarm_nach_sekunden` vorübergehend auf `10` gesetzt werden. Danach den kalibrierten Wert wieder eintragen und den Dienst neu starten.
