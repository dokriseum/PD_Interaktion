import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from kuechenwaechter import (
    AlarmEreignis,
    AlarmLogik,
    AudioAlarm,
    Audiofehler,
    Konfiguration,
    Konfigurationsfehler,
    Messfehler,
    Shelly,
    ueberwachung,
)
from lcd import Lcd2004, anzeige_zeilen
from kuechenwaechter import main as anwendung_main


class AlarmLogikTest(unittest.TestCase):
    def setUp(self):
        self.cfg = Konfiguration(schwellenwert_watt=10, alarm_nach_sekunden=60)
        self.logik = AlarmLogik(self.cfg)

    def test_kein_alarm_vor_60_sekunden(self):
        self.assertIsNone(self.logik.aktualisieren(50, 0))
        self.assertIsNone(self.logik.aktualisieren(50, 59.9))

    def test_alarm_bei_60_sekunden(self):
        self.logik.aktualisieren(50, 0)
        self.assertEqual(self.logik.aktualisieren(50, 60), AlarmEreignis.STARTEN)

    def test_kein_wiederholter_start_waehrend_alarm(self):
        self.logik.aktualisieren(50, 0)
        self.logik.aktualisieren(50, 60)
        self.assertIsNone(self.logik.aktualisieren(50, 120))

    def test_unterschreiten_startet_vorlauf_neu(self):
        self.logik.aktualisieren(50, 0)
        self.logik.aktualisieren(50, 30)
        self.assertIsNone(self.logik.aktualisieren(0, 31))
        self.logik.aktualisieren(50, 32)
        self.assertIsNone(self.logik.aktualisieren(50, 91))
        self.assertEqual(self.logik.aktualisieren(50, 92), AlarmEreignis.STARTEN)

    def test_unterschreiten_stoppt_alarm_genau_einmal(self):
        self.logik.aktualisieren(50, 0)
        self.logik.aktualisieren(50, 60)
        self.assertEqual(self.logik.aktualisieren(0, 61), AlarmEreignis.STOPPEN)
        self.assertIsNone(self.logik.aktualisieren(0, 91))

    def test_neue_betriebsphase_ermoeglicht_neuen_alarm(self):
        self.logik.aktualisieren(50, 0)
        self.logik.aktualisieren(50, 60)
        self.logik.aktualisieren(0, 61)
        self.logik.aktualisieren(50, 100)
        self.assertEqual(self.logik.aktualisieren(50, 160), AlarmEreignis.STARTEN)

    def test_messfehler_setzt_vorlauf_zurueck(self):
        self.logik.aktualisieren(50, 0)
        self.logik.aktualisieren(50, 30)
        self.logik.bei_messfehler()
        self.logik.aktualisieren(50, 40)
        self.assertIsNone(self.logik.aktualisieren(50, 99))
        self.assertEqual(self.logik.aktualisieren(50, 100), AlarmEreignis.STARTEN)

    def test_messfehler_stoppt_laufenden_alarm_nicht(self):
        self.logik.aktualisieren(50, 0)
        self.logik.aktualisieren(50, 60)
        self.logik.bei_messfehler()
        self.assertTrue(self.logik.alarm_aktiv)
        self.assertIsNone(self.logik.aktualisieren(50, 70))
        self.assertEqual(self.logik.aktualisieren(0, 71), AlarmEreignis.STOPPEN)


class KonfigurationTest(unittest.TestCase):
    def test_standardwerte_sind_gueltig(self):
        cfg = Konfiguration()
        self.assertEqual(cfg.shelly_url, "http://192.168.33.1")
        self.assertEqual(cfg.alarm_nach_sekunden, 60)
        self.assertEqual(cfg.alarm_datei, "audio/alarm")
        self.assertEqual(cfg.alarm_ende_datei, "alarm_ende.wav")

    def test_unbekannter_schluessel_wird_abgelehnt(self):
        with tempfile.TemporaryDirectory() as verzeichnis:
            pfad = Path(verzeichnis) / "config.json"
            pfad.write_text('{"unbekannt": 1}', encoding="utf-8")
            with self.assertRaises(Konfigurationsfehler):
                Konfiguration.laden(pfad)

    def test_intervall_muss_positiv_sein(self):
        with self.assertRaises(Konfigurationsfehler):
            Konfiguration(abfrageintervall_sekunden=0)

    def test_url_muss_http_verwenden(self):
        with self.assertRaises(Konfigurationsfehler):
            Konfiguration(shelly_url="192.168.33.1")

    def test_lcd_adresse_muss_hexadezimal_sein(self):
        with self.assertRaises(Konfigurationsfehler):
            Konfiguration(lcd_i2c_adresse="unbekannt")


class ShellyTest(unittest.TestCase):
    @staticmethod
    def antwort(daten):
        return io.BytesIO(json.dumps(daten).encode("utf-8"))

    def test_gen1_wird_erkannt_und_gecacht(self):
        oeffner = Mock(
            side_effect=lambda *args, **kwargs: self.antwort(
                {"meters": [{"power": 123.4}]}
            )
        )
        shelly = Shelly("http://shelly", oeffner=oeffner)
        self.assertEqual(shelly.lese_leistung(), 123.4)
        self.assertEqual(shelly.api_generation, "gen1")
        self.assertEqual(shelly.lese_leistung(), 123.4)
        self.assertEqual(oeffner.call_count, 2)

    def test_gen2_ist_fallback(self):
        def oeffner(anfrage, timeout):
            if anfrage.full_url.endswith("/status"):
                return self.antwort({"unexpected": True})
            return self.antwort({"apower": 88})

        shelly = Shelly("http://shelly/", oeffner=oeffner)
        self.assertEqual(shelly.lese_leistung(), 88.0)
        self.assertEqual(shelly.api_generation, "gen2_3")

    def test_gen2_schalten_verwendet_switch_set(self):
        oeffner = Mock(
            side_effect=lambda *args, **kwargs: self.antwort({"was_on": False})
        )
        shelly = Shelly("http://shelly", oeffner=oeffner)
        shelly.api_generation = "gen2_3"
        shelly.schalten(True)
        self.assertIn(
            "/rpc/Switch.Set?id=0&on=true",
            oeffner.call_args.args[0].full_url,
        )
        self.assertTrue(shelly.letzter_ausgang)

    def test_ungueltiger_leistungswert_wird_abgelehnt(self):
        oeffner = Mock(
            side_effect=lambda *args, **kwargs: self.antwort(
                {"meters": [{"power": "NaN"}]}
            )
        )
        shelly = Shelly("http://shelly", oeffner=oeffner)
        with self.assertRaises(Messfehler):
            shelly.lese_leistung()

    def test_http_fehler_wird_als_messfehler_gemeldet(self):
        oeffner = Mock(side_effect=OSError("Netzwerk nicht erreichbar"))
        shelly = Shelly("http://shelly", oeffner=oeffner)
        with self.assertRaises(Messfehler):
            shelly.lese_leistung()


class AudioAlarmTest(unittest.TestCase):
    @staticmethod
    def audio(player="auto", geraet=""):
        return AudioAlarm(
            Path("audio/alarm/alarm.wav"),
            Path("alarm_ende.wav"),
            player=player,
            geraet=geraet,
        )

    def test_fehlender_player_wird_gemeldet(self):
        with patch("kuechenwaechter.shutil.which", return_value=None), patch(
            "pathlib.Path.is_file", return_value=True
        ):
            with self.assertRaises(Audiofehler):
                self.audio(player="mpv").pruefen()

    @patch("kuechenwaechter.subprocess.Popen")
    @patch("kuechenwaechter.shutil.which", return_value="/usr/bin/mpv")
    def test_wiedergabe_startet_mpv(self, _which, popen):
        self.audio(player="mpv").abspielen()
        self.assertEqual(popen.call_count, 1)

    @patch("kuechenwaechter.subprocess.Popen")
    @patch("kuechenwaechter.shutil.which", return_value="/usr/bin/aplay")
    def test_aplay_verwendet_klinken_geraet(self, _which, popen):
        self.audio(
            player="aplay",
            geraet="plughw:CARD=Headphones,DEV=0",
        ).abspielen()
        self.assertEqual(
            popen.call_args.args[0],
            [
                "/usr/bin/aplay",
                "-D",
                "plughw:CARD=Headphones,DEV=0",
                "audio/alarm/alarm.wav",
            ],
        )

    @patch("kuechenwaechter.subprocess.Popen")
    @patch("kuechenwaechter.shutil.which", return_value="/usr/bin/afplay")
    def test_auto_verwendet_afplay_auf_macos(self, _which, popen):
        with patch("kuechenwaechter.sys.platform", "darwin"):
            self.audio().abspielen()
        self.assertEqual(popen.call_args.args[0][0], "/usr/bin/afplay")

    @patch("kuechenwaechter.subprocess.Popen")
    @patch("kuechenwaechter.shutil.which", return_value="/usr/bin/afplay")
    def test_endton_verwendet_separate_datei(self, _which, popen):
        self.audio(player="afplay").ende_abspielen()
        self.assertTrue(popen.call_args.args[0][-1].endswith("alarm_ende.wav"))

    @patch("kuechenwaechter.subprocess.Popen")
    @patch("kuechenwaechter.shutil.which", return_value="/usr/bin/afplay")
    def test_daueralarm_laesst_sich_stoppen(self, _which, popen):
        gestartet = threading.Event()
        prozess = Mock()
        prozess.poll.return_value = None

        def start(*args, **kwargs):
            gestartet.set()
            return prozess

        popen.side_effect = start
        alarm = self.audio(player="afplay")
        alarm.daueralarm_starten()
        self.assertTrue(gestartet.wait(timeout=1))
        alarm.daueralarm_stoppen()
        prozess.terminate.assert_called()
        self.assertFalse(alarm._daueraktiv)

    @patch("kuechenwaechter.subprocess.Popen")
    @patch("kuechenwaechter.shutil.which", return_value="/usr/bin/afplay")
    def test_daueralarm_waehlt_zufaellige_wav_aus_verzeichnis(self, _which, popen):
        with tempfile.TemporaryDirectory() as verzeichnis:
            alarmverzeichnis = Path(verzeichnis) / "alarm"
            alarmverzeichnis.mkdir()
            erste = alarmverzeichnis / "01.wav"
            zweite = alarmverzeichnis / "02.wav"
            erste.write_bytes(b"erste")
            zweite.write_bytes(b"zweite")
            (alarmverzeichnis / "hinweis.txt").write_text("ignoriert", encoding="utf-8")
            gestartet = threading.Event()
            prozess = Mock()
            prozess.poll.return_value = None

            def start(*args, **kwargs):
                gestartet.set()
                return prozess

            popen.side_effect = start
            alarm = AudioAlarm(
                alarmverzeichnis,
                Path("alarm_ende.wav"),
                player="afplay",
            )
            with patch(
                "kuechenwaechter.random.choice",
                side_effect=lambda dateien: dateien[-1],
            ) as auswahl:
                alarm.daueralarm_starten()
                self.assertTrue(gestartet.wait(timeout=1))
            alarm.daueralarm_stoppen()

            self.assertEqual(auswahl.call_args.args[0], [erste, zweite])
            self.assertEqual(popen.call_args.args[0][-1], str(zweite))

    @patch("kuechenwaechter.subprocess.Popen")
    @patch("kuechenwaechter.shutil.which", return_value="/usr/bin/aplay")
    def test_aplay_spielt_mp3_ueber_umgewandelte_wav(self, _which, popen):
        with patch(
            "kuechenwaechter.als_pcm_wav",
            return_value=Path("/cache/ton-abc.wav"),
        ) as umwandeln:
            AudioAlarm(
                Path("audio/alarm"), Path("alarm_ende.wav"), player="aplay"
            ).abspielen(Path("ton.mp3"))
        umwandeln.assert_called_once_with(Path("ton.mp3"))
        self.assertEqual(
            popen.call_args.args[0], ["/usr/bin/aplay", "/cache/ton-abc.wav"]
        )

    @patch("kuechenwaechter.subprocess.Popen")
    @patch("kuechenwaechter.shutil.which", return_value="/usr/bin/mpv")
    def test_mpv_spielt_mp3_direkt(self, _which, popen):
        with patch("kuechenwaechter.als_pcm_wav") as umwandeln:
            AudioAlarm(
                Path("audio/alarm"), Path("alarm_ende.wav"), player="mpv"
            ).abspielen(Path("ton.mp3"))
        umwandeln.assert_not_called()
        self.assertEqual(popen.call_args.args[0][-1], "ton.mp3")

    @patch("kuechenwaechter.subprocess.Popen")
    @patch("kuechenwaechter.shutil.which", return_value="/usr/bin/aplay")
    def test_defekter_alarmton_wird_uebersprungen(self, _which, popen):
        from audio_formate import AudioFormatFehler

        with tempfile.TemporaryDirectory() as verzeichnis:
            ordner = Path(verzeichnis)
            defekt = ordner / "a.mp3"
            gut = ordner / "b.wav"
            defekt.write_bytes(b"x")
            gut.write_bytes(b"y")

            def umwandeln(pfad):
                if pfad == defekt:
                    raise AudioFormatFehler("kaputt")
                return pfad

            with patch("kuechenwaechter.als_pcm_wav", side_effect=umwandeln), patch(
                "kuechenwaechter.random.choice", side_effect=lambda d: d[0]
            ):
                AudioAlarm(ordner, Path("alarm_ende.wav"), player="aplay").abspielen()
            self.assertEqual(popen.call_args.args[0][-1], str(gut))

    def _dauerlauf(self, modus, laeufe=5, feste_datei=None):
        """Spielt Daueralarm mit sofort endenden Prozessen; liefert gespielte Dateien."""
        with tempfile.TemporaryDirectory() as verzeichnis:
            ordner = Path(verzeichnis)
            for name in ("a.wav", "b.wav", "c.wav"):
                (ordner / name).write_bytes(b"x")
            gespielt = []
            fertig = threading.Event()

            def start(befehl, **kwargs):
                gespielt.append(Path(befehl[-1]).name)
                if len(gespielt) >= laeufe:
                    fertig.set()
                prozess = Mock()
                prozess.poll.return_value = 0
                return prozess

            alarm = AudioAlarm(ordner, Path("alarm_ende.wav"), player="afplay")
            alarm.modus = modus
            alarm.feste_datei = feste_datei
            with patch("kuechenwaechter.shutil.which", return_value="/usr/bin/afplay"), patch(
                "kuechenwaechter.subprocess.Popen", side_effect=start
            ), patch("kuechenwaechter.random.choice", side_effect=lambda d: d[1]):
                alarm.daueralarm_starten()
                self.assertTrue(fertig.wait(timeout=2))
                alarm.daueralarm_stoppen()
            return gespielt[:laeufe]

    def test_daueralarm_rotiert_nach_jedem_dateiende(self):
        self.assertEqual(
            self._dauerlauf("rotation"), ["b.wav", "c.wav", "a.wav", "b.wav", "c.wav"]
        )

    def test_daueralarm_ohne_rotation_wiederholt_denselben_ton(self):
        self.assertEqual(self._dauerlauf("zufall"), ["b.wav"] * 5)

    def test_fester_alarmton_wird_immer_gespielt(self):
        self.assertEqual(self._dauerlauf("fest", feste_datei="c.wav"), ["c.wav"] * 5)

    def test_fehlender_fester_alarmton_faellt_auf_zufall_zurueck(self):
        self.assertEqual(self._dauerlauf("fest", feste_datei="weg.wav"), ["b.wav"] * 5)

    def test_wechsel_auf_festen_ton_greift_nach_dateiende(self):
        with tempfile.TemporaryDirectory() as verzeichnis:
            ordner = Path(verzeichnis)
            for name in ("a.wav", "b.wav"):
                (ordner / name).write_bytes(b"x")
            alarm = AudioAlarm(ordner, Path("alarm_ende.wav"), player="afplay")
            alarm.modus = "fest"
            alarm.feste_datei = "b.wav"
            with patch("kuechenwaechter.shutil.which", return_value="/usr/bin/afplay"):
                naechste, _ = alarm._naechste_nach_ende(ordner / "a.wav")
                self.assertEqual(naechste.name, "b.wav")
                self.assertIsNone(alarm._naechste_nach_ende(ordner / "b.wav"))

    @patch("kuechenwaechter.subprocess.Popen")
    @patch("kuechenwaechter.shutil.which", return_value="/usr/bin/afplay")
    def test_rotation_gilt_nicht_fuer_hochgeladene_loop_datei(self, _which, popen):
        prozess = Mock()
        prozess.poll.return_value = 0
        popen.return_value = prozess
        alarm = self.audio(player="afplay")
        alarm.modus = "rotation"
        with patch.object(alarm, "_alarm_waehlen", wraps=alarm._alarm_waehlen) as waehlen:
            alarm.daueralarm_starten(Path("upload.mp3"))
            time.sleep(0.3)
            alarm.daueralarm_stoppen()
        waehlen.assert_called_once_with(Path("upload.mp3"))
        self.assertTrue(all(c.args[0][-1] == "upload.mp3" for c in popen.call_args_list))

    def test_alarmverzeichnis_ohne_wav_wird_gemeldet(self):
        with tempfile.TemporaryDirectory() as verzeichnis:
            alarm = AudioAlarm(
                Path(verzeichnis),
                Path("alarm_ende.wav"),
                player="afplay",
            )
            with self.assertRaises(Audiofehler):
                alarm.abspielen()


class LcdTest(unittest.TestCase):
    def test_countdown_und_messwert_werden_angezeigt(self):
        zeilen = anzeige_zeilen(123.4, 10, 35, 60, False)
        self.assertEqual(zeilen[0], "Kuechenwaechter")
        self.assertEqual(zeilen[1], "Leistung: 123.4 W")
        self.assertEqual(zeilen[2], "Schwelle: 10.0 W")
        self.assertEqual(zeilen[3], "Alarm in 25 s")

    def test_alarm_und_messfehler_haben_eigene_anzeigen(self):
        alarm = anzeige_zeilen(123.4, 10, 75, 60, True)
        self.assertEqual(alarm[0], "!!! ALARM !!!")
        self.assertIn("Alarm aktiv", alarm[3])
        fehler = anzeige_zeilen(None, 10, None, 60, False, messfehler=True)
        self.assertEqual(fehler[0], "MESSFEHLER")
        self.assertEqual(fehler[1], "Shelly nicht lesbar")

    def test_deaktivierte_ueberwachung_wird_angezeigt(self):
        zeilen = anzeige_zeilen(
            0,
            10,
            None,
            60,
            False,
            ueberwachung_aktiv=False,
        )
        self.assertEqual(zeilen[3], "Ueberwachung AUS")

    @patch("lcd.time.sleep")
    def test_lcd_schreibt_vier_zeilen_mit_je_20_zeichen(self, _sleep):
        bus = Mock()
        lcd = Lcd2004(1, 0x27, bus=bus)
        bus.write_byte.reset_mock()
        lcd.schreibe_zeilen(("A", "B", "C", "D"))
        self.assertEqual(bus.write_byte.call_count, 336)
        self.assertTrue(
            all(
                aufruf.args[0] == 0x27
                for aufruf in bus.write_byte.call_args_list
            )
        )


class TelegramBenachrichtigungTest(unittest.TestCase):
    def test_alarmstart_und_ende_werden_gemeldet(self):
        class Stopp:
            def __init__(self):
                self.runden = 0

            def is_set(self):
                return self.runden >= 5

            def wait(self, _intervall):
                self.runden += 1

        cfg = Konfiguration(alarm_nach_sekunden=2, abfrageintervall_sekunden=2)
        shelly = Mock()
        shelly.lese_leistung.side_effect = [1500, 1500, 3]
        audio = Mock()
        audio.aktuelle_datei = Path("audio/alarm/piep.mp3")
        telegram = Mock()
        telegram.befehle = __import__("queue").Queue()
        with patch("kuechenwaechter.time.monotonic", side_effect=[0, 1, 2, 3, 4]):
            ueberwachung(cfg, shelly, audio, Stopp(), None, telegram)
        meldungen = [c.args[0] for c in telegram.benachrichtigen.call_args_list]
        self.assertEqual(len(meldungen), 2)
        self.assertIn("Alarm!", meldungen[0])
        self.assertIn("1500.0 W", meldungen[0])
        self.assertIn("piep.mp3", meldungen[0])
        self.assertIn("Alarm beendet", meldungen[1])


class LcdIntegrationTest(unittest.TestCase):
    def test_lcd_laeuft_im_sekundentakt_und_alarm_startet_bei_null(self):
        class Stopp:
            def __init__(self):
                self.wartezeiten = []

            def is_set(self):
                return len(self.wartezeiten) >= 5

            def wait(self, intervall):
                self.wartezeiten.append(intervall)

        cfg = Konfiguration(alarm_nach_sekunden=2, abfrageintervall_sekunden=2)
        shelly = Mock()
        shelly.lese_leistung.side_effect = [50, 50, 0]
        audio = Mock()
        lcd = Mock()
        stopp = Stopp()
        with patch("kuechenwaechter.time.monotonic", side_effect=[0, 1, 2, 3, 4]):
            ueberwachung(cfg, shelly, audio, stopp, lcd)

        self.assertEqual(shelly.lese_leistung.call_count, 3)
        self.assertEqual(lcd.anzeigen.call_count, 5)
        self.assertEqual(stopp.wartezeiten, [1.0] * 5)
        self.assertEqual(lcd.anzeigen.call_args_list[0].args[2:5], (0, 2, False))
        self.assertEqual(lcd.anzeigen.call_args_list[1].args[2:5], (1, 2, False))
        self.assertEqual(lcd.anzeigen.call_args_list[2].args[2:5], (0, 2, True))
        self.assertEqual(lcd.anzeigen.call_args_list[3].args[2:5], (1, 2, True))
        self.assertIsNone(lcd.anzeigen.call_args_list[4].args[2])
        audio.daueralarm_starten.assert_called_once()
        audio.daueralarm_stoppen.assert_called_once()

    def test_lcd_test_benoetigt_keinen_audioplayer(self):
        args = Mock(
            log_level="ERROR",
            config=Path("config.json"),
            lcd_test=True,
            pruefen=False,
            alarm_test=False,
        )
        cfg = Konfiguration(lcd_aktiviert=True)
        with (
            patch("kuechenwaechter.argumente", return_value=args),
            patch("kuechenwaechter.Konfiguration.laden", return_value=cfg),
            patch("kuechenwaechter.Lcd2004") as lcd_klasse,
            patch("kuechenwaechter.AudioAlarm") as audio_klasse,
        ):
            ergebnis = anwendung_main()
        self.assertEqual(ergebnis, 0)
        self.assertEqual(lcd_klasse.return_value.schreibe_zeilen.call_count, 2)
        audio_klasse.assert_not_called()


if __name__ == "__main__":
    unittest.main()
