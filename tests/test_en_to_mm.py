"""→ Myanmar narrator tool: the removed modes (VoxCPM, pyannote, mm_to_en, other targets) stay out, and the Smart
Sync plan stays V2. Since 2026-10-17 the SOURCE may be any language (test_source_language.py)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import core  # noqa: E402
import recap_planner as rp  # noqa: E402


def _unit(uid: int, start: float, end: float, text: str) -> dict:
    return {"id": uid, "speech_start": start, "speech_end": end, "source_text": text,
            "source_transcript_id": uid - 1, "timestamp": f"{rp._fmt_ts(start)} --> {rp._fmt_ts(end)}"}


class OnlyEnglishToMyanmarTests(unittest.TestCase):
    def test_no_other_language_mode_or_voice_engine_is_left(self):
        for name in ("recap_planner.py", "core.py", "controller.py", "planner_worker.py", "render_worker.py"):
            text = (APP / name).read_text(encoding="utf-8")
            for word in ("INDONESIAN", "HINDI", "THAI", "SPANISH", "Mandarin", "pyannote", "Pyannote",
                         "VoxCPM", "voxcpm", "Colab", "gradio", "mm_to_en", "include_dialogue"):
                self.assertNotIn(word, text, f"{word} in {name}")

    def test_translation_prompt_is_english_to_burmese(self):
        prompts = []

        def answer(_ai, prompt, **_kw):
            prompts.append(prompt)
            return {"items": [{"id": 1, "translation": "သူ အိမ်ပြန်လာခဲ့တယ်။"}]}

        with mock.patch.object(rp, "_gemini_json", answer):
            out = rp.translate_batch(None, story_context={}, previous_context=[], current=[_unit(1, 0.0, 2.0, "He came home.")],
                                     next_context=[], log=lambda _m: None)
        self.assertEqual(out[0]["translation"], "သူ အိမ်ပြန်လာခဲ့တယ်။")
        self.assertIn("BURMESE NARRATION TRANSLATOR", prompts[0])
        self.assertIn("Translate ONLY the CURRENT English items", prompts[0])

    def test_letters_of_another_script_are_asked_again(self):
        answers = [{"items": [{"id": 1, "translation": "მისခန်းထဲမှာ မီးခိုးတွေ"}]},
                   {"items": [{"id": 1, "translation": "ဧည့်ခန်းထဲမှာ မီးခိုးတွေ"}]}]
        prompts = []

        def answer(_ai, prompt, **_kw):
            prompts.append(prompt)
            return answers[len(prompts) - 1]

        with mock.patch.object(rp, "_gemini_json", answer):
            out = rp.translate_batch(None, story_context={}, previous_context=[],
                                     current=[_unit(1, 0.0, 2.0, "The living room was full of smoke.")],
                                     next_context=[], log=lambda _m: None)
        self.assertEqual(out[0]["translation"], "ဧည့်ခန်းထဲမှာ မီးခိုးတွေ")
        self.assertIn("letters of another script", prompts[1])
        self.assertEqual(rp._foreign_letters("ဧည့်ခန်း (living room)"), [])

    def test_original_movie_title_must_remain_unchanged_and_is_retried(self):
        answers = [
            {"items": [{"id": 1, "translation": "နီယိုက မက်ထရစ်ထဲကို ဝင်လာတယ်။"}]},
            {"items": [{"id": 1, "translation": "နီယိုက The Matrixထဲကို ဝင်လာတယ်။"}]},
        ]
        prompts = []

        def answer(_ai, prompt, **_kw):
            prompts.append(prompt)
            return answers[len(prompts) - 1]

        with mock.patch.object(rp, "_gemini_json", answer):
            out = rp.translate_batch(
                None, story_context={}, previous_context=[],
                current=[_unit(1, 0.0, 2.0, "Neo enters The Matrix.")], next_context=[],
                log=lambda _m: None, original_title="The Matrix",
            )
        self.assertEqual(out[0]["translation"], "နီယိုက The Matrixထဲကို ဝင်လာတယ်။")
        self.assertEqual(len(prompts), 2)
        self.assertIn("ORIGINAL MOVIE TITLE — PRESERVE UNCHANGED", prompts[0])
        self.assertIn("The Matrix", prompts[0])
        self.assertIn("never translate, transliterate, or respell it", prompts[0])
        self.assertEqual(rp._title_preservation_violations(out, "The Matrix"), [])

    def test_title_is_exempt_from_latin_and_foreign_script_cleanup_only_when_source_has_it(self):
        row = {
            **_unit(1, 0.0, 2.0, "The Matrix shows a strange room."),
            "translation": "The Matrixထဲမှာ မီးခိုးတွေရှိတယ်။ მისခန်း",
        }
        checked = rp._translation_for_script_checks(row, "The Matrix")
        self.assertNotIn("The Matrix", checked)
        self.assertEqual(rp._latin_words(checked), [])
        cleaned = rp._drop_foreign_letters([row], lambda _m: None, original_title="The Matrix")
        self.assertIn("The Matrix", cleaned[0]["translation"])
        self.assertNotIn("მისခ", cleaned[0]["translation"])

    def test_title_in_translation_without_matching_source_does_not_get_exempted(self):
        row = {**_unit(1, 0.0, 2.0, "He walks into a room."),
               "translation": "The Matrix ထဲကို သူဝင်လာတယ်။"}
        checked = rp._translation_for_script_checks(row, "The Matrix")
        self.assertIn("The Matrix", checked)
        self.assertIn("Matrix", rp._latin_words(checked))

    def test_audit_rejects_movie_title_changes_and_preserves_original_on_repair(self):
        translated = [{**_unit(1, 0.0, 2.0, "Neo enters The Matrix."),
                       "translation": "နီယို မက်ထရစ်ထဲကို ဝင်လာတယ်။"}]
        answers = [
            {"checks": [{"id": 1, "status": "pass"}]},
            {"checks": [{"id": 1, "status": "repair", "translation": "နီယို The Matrix ထဲကို ဝင်လာတယ်။"}]},
        ]
        prompts = []

        def answer(_ai, prompt, **_kw):
            prompts.append(prompt)
            return answers[len(prompts) - 1]

        with mock.patch.object(rp, "_gemini_json", answer):
            out = rp.audit_and_repair_batch(
                None, translated, story_context={}, previous_context=[], next_context=[],
                log=lambda _m: None, original_title="The Matrix",
            )
        self.assertEqual(out[0]["translation"], "နီယို The Matrix ထဲကို ဝင်လာတယ်။")
        self.assertEqual(len(prompts), 2)
        self.assertIn("Never translate or transliterate it", prompts[0])

    def test_plan_covers_the_whole_video_with_midpoint_boundaries(self):
        units = [dict(_unit(1, 1.0, 3.0, "One."), translation="တစ်။"),
                 dict(_unit(2, 5.0, 7.0, "Two."), translation="နှစ်။")]
        plan = rp.make_translation_plan(units, 10.0, source_title="t", transcript={}, story_context={})
        windows = [(s["video_start"], s["video_end"]) for s in plan["segments"]]
        self.assertEqual(windows, [(0.0, 4.0), (4.0, 10.0)])

    def test_smart_sync_caps_the_speed_then_trims(self):
        _vf, fast = core._sync_filter(10.0, 4.0, max_video_speed=1.25)
        self.assertAlmostEqual(fast["applied_factor"], 0.8)
        _vf, slow = core._sync_filter(2.0, 3.0, max_video_speed=1.25)
        self.assertAlmostEqual(slow["applied_factor"], 1.5)


if __name__ == "__main__":
    unittest.main()
