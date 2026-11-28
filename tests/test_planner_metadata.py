from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import recap_planner  # noqa: E402


class PlannerPublicationTests(unittest.TestCase):
    def setUp(self):
        self.units = [
            {"id": i + 1, "speech_start": i * 12.0, "speech_end": i * 12.0 + 6.0,
             "source_text": f"Source phrase {i + 1}"}
            for i in range(8)
        ]
        self.response = {
            "burmese_title": "မထင်မှတ်သော ခရီး",
            "description_body": "ဖုံးကွယ်ထားသော အမှန်တရားနှင့် မမျှော်လင့်ထားသော အလှည့်အပြောင်းများပါဝင်သည့် ဇာတ်လမ်း။",
            "localizations": {"en": {
                "title": "An Unexpected Journey",
                "description_body": "A hidden truth unfolds in this Burmese-narrated movie recap.",
            }},
            "thumbnail_hook": "ဖုံးကွယ်ထားတဲ့ အမှန်တရား",
            "hashtags": ["#မြန်မာဇာတ်လမ်း", "#ရုပ်ရှင်ဇာတ်လမ်း", "#GMR"],
            "excluded_movie_titles": [],
            "tags": ["ရုပ်ရှင်ဇာတ်လမ်း", "movie recap"],
            "category_id": "1",
            "chapters": [
                {"start_id": 1, "title": "The First Shadow"},
                {"start_id": 3, "title": "Into the Unknown"},
                {"start_id": 5, "title": "Hidden Currents"},
                {"start_id": 7, "title": "Beyond the Silence"},
            ],
            "opening_edit": {
                "remove_source_ids": [1, 3, 4], "movie_intro_ids": [2], "story_start_id": 5,
                "confidence": 0.97, "reason": "A channel welcome and promo precede the film introduction and story.",
            },
        }

    def plan(self, cache: Path, units=None, mode="auto", seconds=4.0):
        return recap_planner.plan_youtube_metadata(
            object(), units or self.units, {"plot_state": ["story memory"]},
            source_title="Original Film", source_duration=180.0,
            opening_mode=mode, manual_opening_seconds=seconds,
            cache_path=cache, source_fingerprint="same-video-fingerprint",
            reuse=True, log=lambda *_: None, should_stop=lambda: False,
        )

    def test_auto_source_agnostically_removes_greeting_and_promos_but_keeps_movie_intro(self):
        units = [
            {"id": 1, "speech_start": 0.05, "speech_end": 1.85,
             "source_text": "Bienvenidos de nuevo al canal de esta película."},
            {"id": 2, "speech_start": 2.55, "speech_end": 4.83,
             "source_text": "Today I will show you a horror film from 2010,"},
            {"id": 3, "speech_start": 5.17, "speech_end": 5.75, "source_text": "Follow our channel for more recaps."},
            {"id": 4, "speech_start": 6.0, "speech_end": 7.4, "source_text": "Subscribe and turn on notifications."},
            {"id": 5, "speech_start": 10.0, "speech_end": 15.0, "source_text": "A quiet town wakes to an impossible event."},
            {"id": 6, "speech_start": 16.0, "speech_end": 21.0, "source_text": "The first clue changes everything."},
            {"id": 7, "speech_start": 22.0, "speech_end": 27.0, "source_text": "Someone has been watching from the dark."},
            {"id": 8, "speech_start": 28.0, "speech_end": 33.0, "source_text": "No one knows who can be trusted."},
        ]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=self.response,
        ):
            result = self.plan(Path(tmp) / "metadata.json", units=units)
        self.assertEqual(result["opening_decision"]["cut_through_id"], 1)
        self.assertEqual(result["opening_decision"]["cut_source_seconds"], 1.85)
        self.assertEqual(result["opening_decision"]["resume_source_seconds"], 2.55)
        self.assertEqual(result["opening_decision"]["natural_pause_seconds"], 0.7)
        self.assertEqual(result["opening_decision"]["remove_source_ids"], [1, 3, 4])
        self.assertEqual(result["opening_decision"]["movie_intro_ids"], [2])
        self.assertNotIn("Original Film", result["excluded_movie_titles"])
        self.assertEqual(result["opening_decision"]["story_start_id"], 5)

    def test_explicit_movie_intro_is_recovered_when_ai_proposes_removing_it(self):
        units = [
            {"id": 1, "speech_start": 0.0, "speech_end": 2.5,
             "source_text": "Hi, Mystery Recapped here."},
            {"id": 2, "speech_start": 2.82, "speech_end": 9.3,
             "source_text": "Today I am going to explain an American science fiction mystery series called Under the Dome."},
            {"id": 3, "speech_start": 10.06, "speech_end": 12.98,
             "source_text": "Spoilers ahead, watch out, and take care."},
            {"id": 4, "speech_start": 17.08, "speech_end": 21.2,
             "source_text": "The premise of the story is set around a suburban town."},
            {"id": 5, "speech_start": 21.52, "speech_end": 28.54, "source_text": "A quiet town faces a shocking event."},
            {"id": 6, "speech_start": 28.98, "speech_end": 32.76, "source_text": "A stranger arrives in town."},
            {"id": 7, "speech_start": 32.76, "speech_end": 36.28, "source_text": "He is burying a body."},
            {"id": 8, "speech_start": 36.72, "speech_end": 41.92, "source_text": "The cause of the murder is unknown."},
        ]
        response = {**self.response, "opening_edit": {
            "remove_source_ids": [1, 2, 3], "movie_intro_ids": [], "story_start_id": 4,
            "confidence": 0.95, "reason": "The first three IDs are all opening filler.",
        }}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=response,
        ):
            result = self.plan(Path(tmp) / "metadata.json", units=units)
        opening = result["opening_decision"]
        self.assertEqual(opening["remove_source_ids"], [1, 3])
        self.assertEqual(opening["movie_intro_ids"], [2])
        self.assertEqual(opening["story_start_id"], 4)
        self.assertEqual(opening["cut_through_id"], 1)
        self.assertAlmostEqual(opening["natural_pause_seconds"], 0.32)
        self.assertIn("retained explicit film/series introduction IDs [2]", opening["reason"])

    def test_duplicate_burmese_greeting_is_removed_only_when_gmr_opening_is_selected(self):
        units = [
            {"id": 1, "speech_start": 0.0, "speech_end": 1.5,
             "source_text": "အားလုံးပဲ မင်္ဂလာပါခင်ဗျာ။"},
            {"id": 2, "speech_start": 2.0, "speech_end": 8.0,
             "source_text": "ဒီနေ့တင်ဆက်ပေးမှာကတော့ Under the Dome ဇာတ်လမ်းပါ။"},
            {"id": 3, "speech_start": 8.4, "speech_end": 9.2,
             "source_text": "Spoilers ahead."},
            {"id": 4, "speech_start": 10.0, "speech_end": 15.0,
             "source_text": "The story begins in a small town."},
            {"id": 5, "speech_start": 16.0, "speech_end": 21.0, "source_text": "The first clue changes everything."},
            {"id": 6, "speech_start": 22.0, "speech_end": 27.0, "source_text": "Someone has been watching from the dark."},
            {"id": 7, "speech_start": 28.0, "speech_end": 33.0, "source_text": "No one knows who can be trusted."},
            {"id": 8, "speech_start": 34.0, "speech_end": 39.0, "source_text": "The mystery deepens."},
            {"id": 9, "speech_start": 40.0, "speech_end": 41.0, "source_text": "မင်္ဂလာပါ။"},
        ]
        response = {**self.response, "opening_edit": {
            "remove_source_ids": [], "movie_intro_ids": [2], "story_start_id": 4,
            "confidence": 0.95, "reason": "A film introduction precedes the story.",
        }}
        for mode in ("auto", "insert"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp, mock.patch.object(
                recap_planner, "_gemini_json", return_value=response,
            ):
                result = self.plan(Path(tmp) / "metadata.json", units=units, mode=mode)
            opening = result["opening_decision"]
            self.assertIn(1, opening["remove_source_ids"])
            self.assertNotIn(9, opening["remove_source_ids"], "later in-story Burmese dialogue must remain")
            self.assertNotIn(2, opening["remove_source_ids"], "movie-introduction content must remain")
            if mode == "auto":
                self.assertEqual(opening["movie_intro_ids"], [2])
                self.assertEqual(opening["story_start_id"], 4)
            else:
                self.assertEqual(opening["story_start_id"], 2)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=response,
        ):
            disabled = self.plan(Path(tmp) / "metadata.json", units=units, mode="off")
        self.assertNotIn(1, disabled["opening_decision"]["remove_source_ids"])

    def test_underfilled_ai_chapter_plan_is_topped_up_to_six_for_runtime(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=self.response,
        ):
            result = self.plan(Path(tmp) / "metadata.json", units=self.units)
        self.assertGreaterEqual(len(result["chapters"]), 6)
        self.assertLessEqual(len(result["chapters"]), 8)
        self.assertEqual(result["chapters"][0]["title"], "The Beginning")
        self.assertEqual(result["default_language"], "my")
        self.assertEqual(result["localizations"]["en"]["title"], "An Unexpected Journey")
        self.assertIn("Burmese-narrated", result["localizations"]["en"]["description_body"])
        self.assertLessEqual(len(result["hashtags"]), 3)

    def test_missing_optional_english_localization_keeps_valid_burmese_ai_draft(self):
        response = {key: value for key, value in self.response.items() if key != "localizations"}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=response,
        ):
            result = self.plan(Path(tmp) / "metadata.json")
        self.assertEqual(result["generation_status"], "ai_generated")
        self.assertEqual(result["localizations"], {})

    def test_duplicate_ai_chapter_labels_are_repaired_and_opening_is_named(self):
        response = {**self.response, "chapters": [
            {"start_id": 1, "title": "The First Shadow"},
            {"start_id": 3, "title": "The First Shadow"},
            {"start_id": 5, "title": "Into the Unknown"},
            {"start_id": 7, "title": "Into the Unknown"},
        ]}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=response,
        ):
            result = self.plan(Path(tmp) / "metadata.json")
        titles = [row["title"].casefold() for row in result["chapters"]]
        self.assertEqual(result["chapters"][0]["title"], "The Beginning")
        self.assertEqual(len(titles), len(set(titles)))
        self.assertTrue(result["chapter_titles_repaired"])

    def test_exact_generic_fallback_copy_is_not_accepted_as_ai_generated(self):
        response = {**self.response,
                    "burmese_title": recap_planner.GENERIC_FALLBACK_TITLE,
                    "description_body": recap_planner.GENERIC_FALLBACK_DESCRIPTION}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=response,
        ):
            result = self.plan(Path(tmp) / "metadata.json")
        self.assertEqual(result["generation_status"], "fallback_review_required")

    def test_fallback_cache_is_rejected_and_ai_is_retried(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", side_effect=[RuntimeError("temporary AI failure"), self.response],
        ) as request:
            cache = Path(tmp) / "metadata.json"
            first = self.plan(cache)
            second = self.plan(cache)
        self.assertEqual(first["generation_status"], "fallback_review_required")
        self.assertEqual(second["generation_status"], "ai_generated")
        self.assertEqual(request.call_count, 2)

    def test_duplicate_chapter_cache_is_rejected_and_regenerated(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=self.response,
        ):
            cache = Path(tmp) / "metadata.json"
            self.plan(cache)
            saved = json.loads(cache.read_text(encoding="utf-8"))
            saved["metadata"]["chapters"][1]["title"] = saved["metadata"]["chapters"][0]["title"]
            cache.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(recap_planner, "_gemini_json", return_value=self.response) as request:
                result = self.plan(cache)
        request.assert_called_once()
        titles = [row["title"].casefold() for row in result["chapters"]]
        self.assertEqual(len(titles), len(set(titles)))

    def test_auto_never_removes_story_ids_even_if_ai_includes_them_in_removal_list(self):
        response = {**self.response, "opening_edit": {
            "remove_source_ids": [1, 3, 4, 5, 6], "movie_intro_ids": [2], "story_start_id": 5,
            "confidence": 0.99, "reason": "A promo occurs before the story.",
        }}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=response,
        ):
            result = self.plan(Path(tmp) / "metadata.json")
        self.assertEqual(result["opening_decision"]["remove_source_ids"], [1, 3, 4])
        self.assertEqual(result["opening_decision"]["story_start_id"], 5)

    def test_auto_does_not_remove_anything_when_ai_confidence_is_low(self):
        response = {**self.response, "opening_edit": {
            "remove_source_ids": [1, 2, 3], "movie_intro_ids": [], "story_start_id": 4,
            "confidence": 0.42, "reason": "Could be a greeting or story narration.",
        }}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=response,
        ):
            result = self.plan(Path(tmp) / "metadata.json")
        self.assertIsNone(result["opening_decision"]["cut_through_id"])
        self.assertEqual(result["opening_decision"]["remove_source_ids"], [])
        self.assertEqual(result["opening_decision"]["story_start_id"], 1)

    def test_auto_preserves_ambiguous_story_dialogue(self):
        response = {**self.response, "opening_edit": {
            "remove_source_ids": [1], "movie_intro_ids": [], "story_start_id": 4, "confidence": 0.32,
            "reason": "The opening may be story narration.",
        }}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=response,
        ):
            result = self.plan(Path(tmp) / "metadata.json")
        self.assertIsNone(result["opening_decision"]["cut_through_id"])
        self.assertEqual(result["opening_decision"]["cut_source_seconds"], 0.0)

    def test_non_burmese_ai_metadata_uses_a_burmese_fallback(self):
        response = {**self.response, "burmese_title": "The Lost Story",
                    "description_body": "An intriguing story."}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=response,
        ):
            result = self.plan(Path(tmp) / "metadata.json")
        self.assertEqual(result["generation_status"], "fallback_review_required")
        self.assertRegex(result["title"], r"[\u1000-\u109F]")
        self.assertRegex(result["description_body"], r"[\u1000-\u109F]")
        self.assertRegex(result["thumbnail_hook"], r"[\u1000-\u109F]")
        self.assertGreaterEqual(len(result["hashtags"]), 3)
        self.assertNotIn("Original Film", result["description_body"])
        self.assertEqual(result["opening_decision"]["remove_source_ids"], [1, 3, 4])
        self.assertEqual(result["opening_decision"]["movie_intro_ids"], [2])

    def test_overlong_metadata_preserves_valid_channel_intro_classification(self):
        units = [
            {"id": 1, "speech_start": 0.0, "speech_end": 1.76, "source_text": "Hi, Mystery Recap here."},
            {"id": 2, "speech_start": 2.38, "speech_end": 7.30,
             "source_text": "Today, I'm going to explain a German-American psychological thriller mystery film called Flight Plan."},
            {"id": 3, "speech_start": 8.02, "speech_end": 8.74, "source_text": "Spoilers ahead."},
            {"id": 4, "speech_start": 9.40, "speech_end": 10.48, "source_text": "Watch out and take care."},
            {"id": 5, "speech_start": 15.08, "speech_end": 16.58, "source_text": "It is a tough night for Kyle Pratt."},
            {"id": 6, "speech_start": 17.30, "speech_end": 21.40, "source_text": "Kyle is an American aircraft engineer."},
            {"id": 7, "speech_start": 22.22, "speech_end": 26.84, "source_text": "She has to take her husband's body on a flight."},
            {"id": 8, "speech_start": 27.60, "speech_end": 31.42, "source_text": "Kyle takes pills as prescribed by her doctor."},
        ]
        response = {**self.response,
                    "description_body": "မြန်မာ" + ("က" * 3500),
                    "opening_edit": {
                        "remove_source_ids": [1, 3, 4], "movie_intro_ids": [2], "story_start_id": 5,
                        "confidence": 0.95, "reason": "Channel welcome and filler precede film intro and story.",
                    }}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=response,
        ):
            result = self.plan(Path(tmp) / "metadata.json", units=units)
        self.assertEqual(result["generation_status"], "fallback_review_required")
        self.assertEqual(result["opening_decision"]["remove_source_ids"], [1, 3, 4])
        self.assertEqual(result["opening_decision"]["movie_intro_ids"], [2])
        self.assertEqual(result["opening_decision"]["story_start_id"], 5)

    def test_official_film_title_leak_uses_safe_copy_and_retains_private_name_guard(self):
        response = {**self.response,
                    "description_body": "Flight Plan ထဲက ဖုံးကွယ်ထားသော အမှန်တရားကို ရှာဖွေပါ။",
                    "excluded_movie_titles": ["Flight Plan"]}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=response,
        ):
            result = self.plan(Path(tmp) / "metadata.json")
        self.assertEqual(result["generation_status"], "fallback_review_required")
        self.assertIn("Flight Plan", result["excluded_movie_titles"])
        self.assertNotIn("Original Film", result["excluded_movie_titles"])
        self.assertNotIn("Flight Plan", result["title"] + result["description_body"] + " ".join(result["hashtags"]))
        self.assertEqual(result["opening_decision"]["remove_source_ids"], [1, 3, 4])

    def test_official_film_title_in_english_localization_is_omitted_without_losing_burmese_copy(self):
        response = {**self.response,
                    "localizations": {"en": {
                        "title": "Flight Plan: A Hidden Truth",
                        "description_body": "A Burmese-narrated recap of Flight Plan.",
                    }},
                    "excluded_movie_titles": ["Flight Plan"]}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=response,
        ):
            result = self.plan(Path(tmp) / "metadata.json")
        self.assertEqual(result["generation_status"], "ai_generated")
        self.assertEqual(result["default_language"], "my")
        self.assertEqual(result["localizations"], {})
        self.assertNotIn("Flight Plan", result["title"] + result["description_body"])

    def test_unavailable_ai_keeps_source_intro_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", side_effect=RuntimeError("AI unavailable"),
        ):
            result = self.plan(Path(tmp) / "metadata.json")
        self.assertEqual(result["generation_status"], "fallback_review_required")
        self.assertEqual(result["opening_decision"]["remove_source_ids"], [])
        self.assertEqual(result["opening_decision"]["story_start_id"], 1)
        self.assertGreaterEqual(len(result["chapters"]), 6)

    def test_chapter_target_scales_to_six_seven_or_eight(self):
        self.assertEqual(recap_planner._target_chapter_count(540.0), 6)
        self.assertEqual(recap_planner._target_chapter_count(771.0), 7)
        self.assertEqual(recap_planner._target_chapter_count(1100.0), 8)

    def test_manual_cut_snaps_to_a_nearby_complete_phrase_boundary(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=self.response,
        ):
            result = self.plan(Path(tmp) / "metadata.json", mode="replace", seconds=5.0)
        self.assertEqual(result["opening_decision"]["cut_through_id"], 1)
        self.assertEqual(result["opening_decision"]["cut_source_seconds"], 6.0)

    def test_metadata_cache_invalidates_when_whisper_text_is_edited(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            recap_planner, "_gemini_json", return_value=self.response,
        ) as request:
            cache = Path(tmp) / "metadata.json"
            first = self.plan(cache)
            same = self.plan(cache)
            self.assertEqual(first["request_fingerprint"], same["request_fingerprint"])
            self.assertEqual(request.call_count, 1)
            edited = [dict(row) for row in self.units]
            edited[0]["source_text"] = "Edited Whisper phrase"
            changed = self.plan(cache, units=edited)
            self.assertNotEqual(first["request_fingerprint"], changed["request_fingerprint"])
            self.assertEqual(request.call_count, 2)

    def test_replaced_intro_starts_at_source_boundary_without_shifting_later_units(self):
        units = [
            {"id": 2, "speech_start": 6.0, "speech_end": 8.0},
            {"id": 3, "speech_start": 12.0, "speech_end": 15.0},
            {"id": 4, "speech_start": 20.0, "speech_end": 24.0},
        ]
        covered = recap_planner.assign_full_coverage_boundaries(units, 90.0, source_start_time=8.0)
        self.assertEqual(covered[0]["video_start"], 8.0)
        self.assertEqual(covered[0]["video_end"], 10.0)
        self.assertEqual(covered[1]["video_start"], 10.0)
        self.assertEqual(covered[1]["video_end"], 17.5)
        self.assertEqual(covered[2]["video_start"], 17.5)
        self.assertEqual(covered[2]["video_end"], 90.0)

    def test_filtered_intro_units_keep_original_source_video_windows(self):
        source_units = [
            {"id": i, "source_transcript_id": i, "speech_start": float(i * 4),
             "speech_end": float(i * 4 + 2), "source_text": f"source {i}",
             "translation": f"ပြန်ဆိုချက် {i}", "timestamp": f"00:00:{i * 4:02d}"}
            for i in range(1, 6)
        ]
        covered = recap_planner.assign_full_coverage_boundaries(source_units, 30.0)
        original_windows = {int(row["id"]): (row["video_start"], row["video_end"]) for row in covered}
        kept = [dict(row) for row in source_units if row["id"] in {2, 5}]
        plan = recap_planner.make_translation_plan(
            kept, 30.0, source_title="Film", transcript={}, story_context={},
            video_boundaries=original_windows,
        )
        segments = plan["segments"]
        self.assertEqual([row["atomic_id"] for row in segments], [2, 5])
        for row in segments:
            self.assertEqual((row["video_start"], row["video_end"]), original_windows[row["atomic_id"]])

    def test_approved_genre_glossary_corrects_the_cached_thriller_transliteration(self):
        source = [{"id": 77, "source_text": "An American drama thriller film called The Thinning."}]
        translated = [{"id": 77, "translation": "ဒရာမာ သရိုင်လာ The Thinning"}]
        corrected = recap_planner._normalize_approved_genre_translation(
            source[0]["source_text"], translated[0]["translation"], "The Thinning",
        )
        translated[0]["translation"] = corrected
        self.assertIn("သည်းထိတ်ရင်ဖို", corrected)
        self.assertNotIn("သရိုင်လာ", corrected)
        self.assertEqual(recap_planner._genre_translation_violations(source, translated, "The Thinning"), [])

    def test_emotional_horror_word_is_not_misclassified_as_a_film_genre(self):
        source = [{"id": 170, "source_text": "But not for long, Kate looks in horror at her pregnancy test that comes out positive."}]
        translated = [{"id": 170, "translation": "ကိတ်ဟာ ကိုယ်ဝန်စမ်းသပ်ကိရိယာမှာ အပေါင်းရလဒ်ထွက်လာတာကို ထိတ်လန့်တကြား ကြည့်နေတယ်။"}]
        self.assertEqual(recap_planner._source_genre_requirements(source[0]["source_text"]), [])
        self.assertEqual(recap_planner._genre_translation_violations(source, translated), [])

    def test_explicit_horror_film_still_requires_the_approved_genre_term(self):
        source = [{"id": 2, "source_text": "Today, I'm going to explain a horror film called The Room."}]
        translated = [{"id": 2, "translation": "The Room အမည်ရှိ ထိတ်လန့်သည်းဖိုဇာတ်ကားတစ်ကား။"}]
        required = dict(recap_planner._source_genre_requirements(source[0]["source_text"], "The Room"))
        self.assertEqual(required["horror"], "ထိတ်လန့်သည်းဖိုဇာတ်ကား")
        self.assertEqual(recap_planner._genre_translation_violations(source, translated, "The Room"), [])

    def test_translation_prompt_includes_approved_genre_glossary(self):
        current = [{"id": 77, "timestamp": "00:00:01.000", "source_text": "An American drama thriller film."}]
        payload = {"items": [{"id": 77, "translation": "အမေရိကန် ဒရာမာ သည်းထိတ်ရင်ဖိုဇာတ်ကား။"}]}
        with mock.patch.object(recap_planner, "_gemini_json", return_value=payload) as request:
            result = recap_planner.translate_batch(
                object(), story_context={}, previous_context=[], current=current, next_context=[],
                log=lambda *_: None, original_title="",
            )
        prompt = request.call_args.args[1]
        self.assertIn("APPROVED BURMESE GENRE GLOSSARY", prompt)
        self.assertIn("Thriller — သည်းထိတ်ရင်ဖို", prompt)
        self.assertIn("သည်းထိတ်ရင်ဖို", result[0]["translation"])

    def test_translation_prompt_uses_gender_neutral_channel_greeting_only(self):
        current = [{"id": 1, "timestamp": "00:00:00.000", "source_text": "Welcome back to the GMR channel."}]
        payload = {"items": [{"id": 1, "translation": "မင်္ဂလာပါ။"}]}
        with mock.patch.object(recap_planner, "_gemini_json", return_value=payload) as request:
            result = recap_planner.translate_batch(
                object(), story_context={}, previous_context=[], current=current, next_context=[],
                log=lambda *_: None, original_title="",
            )
        prompt = request.call_args.args[1]
        self.assertIn('use the gender-neutral Burmese greeting "မင်္ဂလာပါ" only', prompt)
        self.assertIn('do not append "ခင်ဗျာ" or "ရှင်"', prompt)
        self.assertIn("This greeting rule does not change movie-character dialogue", prompt)
        self.assertIn("v3-gender-neutral-greetings", recap_planner.TRANSLATION_PROMPT_VERSION)
        self.assertEqual(result[0]["translation"], "မင်္ဂလာပါ။")

    def test_science_fiction_and_adventure_glossary_requirements_are_retained(self):
        source = [{"id": 5, "source_text": "A science fiction adventure movie begins."}]
        translated = [{"id": 5, "translation": "ခေတ်လွန်သိပ္ပံဇာတ်ကားတစ်ကား စွန့်စားခန်းတစ်ခု စတင်လာသည်။"}]
        required = dict(recap_planner._source_genre_requirements(source[0]["source_text"]))
        self.assertEqual(required["science fiction"], "ခေတ်လွန်သိပ္ပံဇာတ်ကား")
        self.assertEqual(required["adventure"], "စွန့်စားခန်း")
        self.assertEqual(recap_planner._genre_translation_violations(source, translated), [])


if __name__ == "__main__":
    unittest.main()
