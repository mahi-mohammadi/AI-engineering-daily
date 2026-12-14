import unittest
from datetime import datetime, timezone
from unittest.mock import patch
import main


class CuratorTests(unittest.TestCase):
    def test_round_robin(self):
        self.assertEqual(main.round_robin([["a", "b"], ["a", "c"], ["d"]]), ["a", "d", "b", "c"])

    def test_duration(self):
        self.assertEqual(main.duration_seconds("PT1H2M3S"), 3723)
        self.assertEqual(main.duration_seconds("PT5M"), 300)
        self.assertEqual(main.duration_seconds("bad"), 0)

    def test_candidate(self):
        item = {"id": "abcdefghijk", "snippet": {"publishedAt": "2026-12-10T00:00:00Z",
                 "defaultAudioLanguage": "en", "title": "Example"},
                "status": {"privacyStatus": "public", "uploadStatus": "processed"},
                "contentDetails": {"duration": "PT5M"}}
        now = datetime(2026, 12, 14, tzinfo=timezone.utc)
        self.assertIsNotNone(main.candidate(item, now, set()))
        self.assertIsNone(main.candidate(item, now, {"abcdefghijk"}))
        item["contentDetails"]["duration"] = "PT4M59S"
        self.assertIsNone(main.candidate(item, now, set()))

    def test_shortlist_ids(self):
        answer = {"shortlist": [{"id": "x"}, {"id": "a"}, {"id": "a"}]}
        self.assertEqual(main.shortlist_ids(answer, {"a"}), ["a"])

    @patch.dict("os.environ", {"TELEGRAM_STORAGE_CHANNEL_ID": "storage"})
    @patch("main.tg", side_effect=RuntimeError)
    def test_storage_fails_open(self, _):
        state, message, safe = main.load_state()
        self.assertEqual(state["published"], {})
        self.assertIsNone(message)
        self.assertFalse(safe)

    def test_post_rejects_external_url(self):
        c = {"title": "Example", "channel": "Creator", "seconds": 300,
             "published": "2026-12-10", "id": "abcdefghijk"}
        with self.assertRaises(ValueError):
            main.format_post(c, {"recommendation": "See https://example.com", "hashtags": []})


if __name__ == "__main__":
    unittest.main()
