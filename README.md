# Küchenwächter für Raspberry Pi

Lokale Python-Anwendung für einen Shelly Plug S. Nach einer einstellbaren Verzögerung oberhalb des Leistungsschwellenwerts spielt sie einen Daueralarm ab. Sobald die Leistung unter den Schwellenwert fällt, stoppt der Alarm sofort und ein separater Endton ertönt einmal.

- Shelly Plug S Gen1 sowie Gen2/Gen3 werden automatisch erkannt.
- Kein Internet, keine Shelly-Cloud und keine externen Python-Pakete erforderlich.
- Netzwerkfehler werden protokolliert und nicht als Gerätelaufzeit gewertet.
- Autostart über einen systemd-Benutzerdienst.

## Dateien

| Datei | Zweck |
|---|---|
| `kuechenwaechter.py` | Anwendung und Kommandozeilen-Prüfungen |
| `config.json` | Shelly-Adresse, Schwellenwert und Zeiten |
| `alarm.wav` | Mitgelieferter Daueralarm |
| `alarm_ende.wav` | Einmaliger Endton nach Unterschreiten des Schwellenwerts |
| `test_kuechenwaechter.py` | Automatisierte Tests ohne reale Hardware |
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

Das Skript installiert `python3`, `mpv` und `curl`, kopiert die Anwendung nach `$HOME/kuechenwaechter` und aktiviert den Autostart. Eine dort vorhandene `config.json` wird bei einer späteren Installation nicht überschrieben. Für die Paketinstallation wird einmalig Internetzugang benötigt.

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
  "alarm_datei": "alarm.wav",
  "alarm_ende_datei": "alarm_ende.wav",
  "audio_player": "auto"
}
```

| Parameter | Bedeutung |
|---|---|
| `shelly_url` | Lokale HTTP-Adresse des Shelly |
| `schwellenwert_watt` | Leistung, ab der das Gerät als aktiv gilt |
| `alarm_nach_sekunden` | Durchgehende Aktivzeit bis zum Start des Daueralarms |
| `abfrageintervall_sekunden` | Abstand zwischen zwei Messungen |
| `http_timeout_sekunden` | Maximale Wartezeit einer HTTP-Anfrage |
| `alarm_datei` | Daueralarm relativ zum Anwendungsverzeichnis oder absolut |
| `alarm_ende_datei` | Einmaliger Endton relativ zum Anwendungsverzeichnis oder absolut |
| `audio_player` | `auto` verwendet `afplay` auf macOS und `mpv` auf dem Pi; alternativ direkt `afplay` oder `mpv` |

Die Werte müssen am realen Gerät kalibriert werden. Bei stark schwankender Leistung stoppt jeder Messwert unter dem Schwellenwert den Daueralarm sofort und löst den Endton aus. Der Schwellenwert sollte deshalb niedrig genug sein, um normale Programmpausen nicht als Ende zu werten.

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
python3 -m unittest -v test_kuechenwaechter.py
```

Die Tests benötigen weder einen Shelly noch `mpv`. Sie prüfen die Alarm- und Resetlogik, Messfehler, Konfiguration, beide Shelly-API-Formen und den Start der Audiowiedergabe.

Für einen schnellen Praxistest kann `alarm_nach_sekunden` vorübergehend auf `10` gesetzt werden. Danach den kalibrierten Wert wieder eintragen und den Dienst neu starten.
