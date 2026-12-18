import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

from audio_formate import AudioFormatFehler, als_pcm_wav, audiodauer


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg nicht installiert")
class AudioFormateTest(unittest.TestCase):
    def setUp(self):
        self.verzeichnis = tempfile.TemporaryDirectory()
        self.pfad = Path(self.verzeichnis.name)

    def tearDown(self):
        self.verzeichnis.cleanup()

    def erzeuge(self, name, sekunden=1):
        ziel = self.pfad / name
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
             f"sine=frequency=440:duration={sekunden}", str(ziel)],
            check=True,
        )
        return ziel

    def test_pcm_wav_wird_nicht_umgewandelt(self):
        wav = Path("audio/alarm/alarm.wav")
        self.assertEqual(als_pcm_wav(wav, self.pfad / "cache"), wav)

    def test_mp3_aac_ogg_flac_werden_umgewandelt_und_zwischengespeichert(self):
        for name in ("ton.mp3", "ton.m4a", "ton.ogg", "ton.flac"):
            with self.subTest(name=name):
                quelle = self.erzeuge(name, sekunden=2)
                self.assertAlmostEqual(audiodauer(quelle), 2, delta=0.2)
                cache = self.pfad / "cache"
                ziel = als_pcm_wav(quelle, cache)
                with wave.open(str(ziel), "rb") as audio:
                    self.assertEqual(audio.getcomptype(), "NONE")
                    self.assertGreater(audio.getnframes(), 0)
                self.assertEqual(als_pcm_wav(quelle, cache), ziel)

    def test_kaputte_datei_wird_gemeldet(self):
        kaputt = self.pfad / "kaputt.mp3"
        kaputt.write_bytes(b"keine audiodatei" * 50)
        with self.assertRaises(AudioFormatFehler):
            audiodauer(kaputt)
        with self.assertRaises(AudioFormatFehler):
            als_pcm_wav(kaputt, self.pfad / "cache")


if __name__ == "__main__":
    unittest.main()
