from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import subtitle_png  # noqa: E402


class SemanticSubtitleTests(unittest.TestCase):
    def test_burmese_clause_breaks_are_natural_and_size_independent(self):
        text = "သူတို့အိမ်ထဲဝင်လာတယ်၊ ဒါပေမဲ့ တံခါးမပိတ်သေးဘူး။ နောက်တော့ အိမ်ထဲမှာ အသံကြားရတယ်။"
        renderer = object.__new__(subtitle_png.Renderer)
        expected = subtitle_png.semantic_chunks(text, duration_seconds=5.2)
        for size in (12, 48, 144):
            renderer.s = subtitle_png.style({"size": size})
            self.assertEqual(renderer.cards(text, duration_seconds=5.2), expected)
        atoms = subtitle_png._semantic_atoms(subtitle_png._clean(text))
        self.assertEqual(" ".join(expected), subtitle_png._clean(text))
        for atom in atoms:
            self.assertEqual(sum(atom in cue for cue in expected), 1)

    def test_long_narration_breaks_at_phrase_boundaries_with_two_line_budget(self):
        sentence = "သူတို့အိမ်ထဲဝင်လာတယ်၊ ဒါပေမဲ့ တံခါးမပိတ်သေးဘူး။ နောက်တော့ အိမ်ထဲမှာ အသံကြားရတယ်။"
        text = sentence + " " + sentence
        cues = subtitle_png.semantic_chunks(text, duration_seconds=8.0)
        self.assertEqual(len(cues), 3)
        self.assertEqual(" ".join(cues), subtitle_png._clean(text))
        self.assertLessEqual(max(subtitle_png._cue_weight(cue) for cue in cues), subtitle_png.MAX_CUE_GRAPHEMES)

    def test_long_clause_uses_phrase_boundaries_not_midword_cuts(self):
        clause = "အဲဒီအချိန်မှာ သူမတစ်ယောက်တည်း အခန်းထဲဝင်ပြီး အရေးကြီးတဲ့ စာရွက်စာတမ်းတွေကို ရှာဖွေဖို့ ဆုံးဖြတ်လိုက်တယ်"
        cues = subtitle_png.semantic_chunks(clause, duration_seconds=12.0)
        self.assertGreater(len(cues), 1)
        self.assertEqual(" ".join(cues), subtitle_png._clean(clause))
        self.assertLessEqual(max(subtitle_png._cue_weight(cue) for cue in cues), subtitle_png.MAX_CUE_GRAPHEMES)

    def test_short_phrases_combine_and_duration_does_not_force_a_split(self):
        text = "မိုးရွာလာတယ်၊ လူတွေ အိမ်ပြန်ကြတယ်။"
        cues = subtitle_png.semantic_chunks(text, duration_seconds=12.0)
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0], subtitle_png._clean(text))

    def test_unburned_srt_uses_the_same_semantic_cues_and_voice_times(self):
        text = "သူတို့အိမ်ထဲဝင်လာတယ်၊ ဒါပေမဲ့ တံခါးမပိတ်သေးဘူး။ နောက်တော့ အိမ်ထဲမှာ အသံကြားရတယ်။"
        segments = [{"start": 1.0, "end": 9.0, "text": text}]
        expected = subtitle_png.timed_caption_segments(segments)
        with tempfile.TemporaryDirectory() as temp:
            target = subtitle_png.upload_srt(Path(temp) / "recap.mp4", segments)
            blocks = [block for block in target.read_text(encoding="utf-8").strip().split("\n\n") if block]
        self.assertEqual(len(blocks), len(expected))
        self.assertEqual(blocks[0].splitlines()[2], expected[0]["text"])
        self.assertAlmostEqual(expected[0]["start"], 1.0)
        self.assertAlmostEqual(expected[-1]["end"], 9.0)
        for left, right in zip(expected, expected[1:]):
            self.assertAlmostEqual(left["end"], right["start"], places=6)


if __name__ == "__main__":
    unittest.main()
