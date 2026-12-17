import io
import json
import tempfile
import threading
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
)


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
    def audio(player="auto"):
        return AudioAlarm(Path("alarm.wav"), Path("alarm_ende.wav"), player=player)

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


if __name__ == "__main__":
    unittest.main()
