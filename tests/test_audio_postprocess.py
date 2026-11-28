from __future__ import annotations

import array
import math
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[1] / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import audio_postprocess as audio


def _ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    root = Path(__file__).resolve().parents[1]
    for candidate in (root / "ffmpeg" / "bin" / "ffmpeg.exe", Path(r"C:\ffmpeg\bin\ffmpeg.exe")):
        if candidate.is_file():
            return str(candidate)
    return None


def _write_tone(path: Path, frequency: float, seconds: float = 5.0, amplitude: float = 0.08) -> None:
    rate, channels = 48_000, 2
    frames = int(rate * seconds)
    values = array.array("h")
    for frame in range(frames):
        sample = int(32767 * amplitude * math.sin(2.0 * math.pi * frequency * frame / rate))
        values.extend((sample, sample))
    if sys.byteorder != "little":
        values.byteswap()
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(values.tobytes())


class AudioTuningConstantsTests(unittest.TestCase):
    def test_onset_correction_is_gentler_and_music_target_is_raised(self) -> None:
        self.assertEqual(audio.VOICE_ONSET_EXCESS_THRESHOLD_DB, 3.5)
        self.assertEqual(audio.VOICE_ONSET_MAX_REDUCTION_DB, 1.0)
        self.assertEqual(audio.BGM_TARGET_LUFS, -24.0)

    def test_joined_voice_eq_profile_is_subtle_and_editable(self) -> None:
        profile = audio.VOICE_EQ_PROFILE
        self.assertEqual(profile["highpass_hz"], 70.0)
        self.assertEqual(profile["low_mid_gain_db"], -0.7)
        self.assertEqual(profile["presence_gain_db"], 0.5)
        self.assertEqual(profile["air_gain_db"], 0.8)
        self.assertIn("highpass=f=70", audio.voice_eq_filter())
        self.assertIn("highshelf=f=10000:g=0.8", audio.voice_eq_filter())


@unittest.skipUnless(_ffmpeg(), "FFmpeg is required for local audio-pipeline integration tests")
class AudioPostprocessTests(unittest.TestCase):
    def test_joined_narration_eq_renders_and_reuses_its_checkpoint(self) -> None:
        ffmpeg = _ffmpeg()
        assert ffmpeg
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "voice_raw.wav"
            output = root / "voice_eq.wav"
            checkpoint = root / "work" / "voice_eq_checkpoint.json"
            _write_tone(source, 3500.0, seconds=2.0)
            first = audio.apply_voice_eq(
                ffmpeg, source, output, work_dir=root / "work", checkpoint_path=checkpoint,
                source_fingerprint="raw-profile-v1", log=lambda _message: None,
            )
            self.assertTrue(audio._is_valid_pcm_wav(output))
            self.assertNotEqual(source.read_bytes(), output.read_bytes())
            self.assertEqual(first["profile"], audio.VOICE_EQ_PROFILE)

            with mock.patch.object(audio, "_run", side_effect=AssertionError("cached EQ should skip FFmpeg")):
                reused = audio.apply_voice_eq(
                    ffmpeg, source, output, work_dir=root / "work", checkpoint_path=checkpoint,
                    source_fingerprint="raw-profile-v1", log=lambda _message: None,
                )
            self.assertEqual(reused, first)

    def test_voice_normalization_writes_and_reuses_its_checkpoint(self) -> None:
        ffmpeg = _ffmpeg()
        assert ffmpeg
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "voice_raw.wav"
            output = root / "voice_normalized.wav"
            _write_tone(source, 220.0, seconds=2.0)

            def copy_leveler(src, dst, _timing, *, log):
                shutil.copy2(src, dst)
                return {"corrected_segments": 0, "corrections": [], "processing_version": audio.VOICE_PROCESS_VERSION}

            with mock.patch.object(audio, "level_opening_bursts", side_effect=copy_leveler), \
                 mock.patch.object(audio, "measure_integrated_lufs_pyloudnorm", side_effect=[-20.0, -18.0]), \
                 mock.patch.object(audio, "measure_true_peak_dbtp", side_effect=[-5.0, -3.0]):
                first = audio.normalize_voice_audio(
                    ffmpeg, source, output, timing=[], work_dir=root / "work",
                    checkpoint_path=root / "voice_checkpoint.json", source_fingerprint="raw-v1",
                    log=lambda _message: None,
                )
            self.assertTrue(output.is_file())
            self.assertAlmostEqual(first["applied_program_gain_db"], 2.0, places=2)
            self.assertAlmostEqual(first["measured_after_lufs"], -18.0, places=2)

            with mock.patch.object(audio, "level_opening_bursts", side_effect=AssertionError("cached stage should skip processing")), \
                 mock.patch.object(audio, "measure_integrated_lufs_pyloudnorm", side_effect=AssertionError("cached stage should not remeasure")):
                reused = audio.normalize_voice_audio(
                    ffmpeg, source, output, timing=[], work_dir=root / "work",
                    checkpoint_path=root / "voice_checkpoint.json", source_fingerprint="raw-v1",
                    log=lambda _message: None,
                )
            self.assertEqual(reused, first)

    def test_ffmpeg_mix_ducks_voice_and_fades_between_tracks(self) -> None:
        ffmpeg = _ffmpeg()
        assert ffmpeg
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            voice = root / "voice.wav"
            music1 = root / "music1.wav"
            music2 = root / "music2.wav"
            output = root / "voice_with_bgm.wav"
            _write_tone(voice, 220.0, seconds=5.0, amplitude=0.10)
            _write_tone(music1, 440.0, seconds=3.0, amplitude=0.06)
            _write_tone(music2, 660.0, seconds=3.0, amplitude=0.06)
            catalog = {"tracks": [
                {"id": "bgm1", "resolved_path": str(music1), "audio": {"integrated_lufs": -18.0, "true_peak_dbtp": -6.0}},
                {"id": "bgm2", "resolved_path": str(music2), "audio": {"integrated_lufs": -18.0, "true_peak_dbtp": -6.0}},
            ]}
            cues = [
                {"track_id": "bgm1", "audio_start_s": 0.0, "audio_end_s": 2.0},
                {"track_id": "bgm2", "audio_start_s": 2.0, "audio_end_s": 4.0},
                {"track_id": "none", "audio_start_s": 4.0, "audio_end_s": 5.0},
            ]
            metrics = audio.mix_voice_with_bgm(
                ffmpeg, voice, cues, catalog, output, work_dir=root / "work",
                checkpoint_path=root / "mix_checkpoint.json", source_fingerprint="mix-v1",
                duration_seconds=5.0, log=lambda _message: None,
            )
            self.assertIsNotNone(metrics)
            self.assertEqual(metrics["active_track_events"], 2)
            self.assertEqual(metrics["target_music_lufs_before_ducking"], -24.0)
            with wave.open(str(output), "rb") as reader:
                self.assertEqual(reader.getframerate(), 48_000)
                self.assertEqual(reader.getnchannels(), 2)
                self.assertAlmostEqual(reader.getnframes() / reader.getframerate(), 5.0, delta=0.03)


if __name__ == "__main__":
    unittest.main()
