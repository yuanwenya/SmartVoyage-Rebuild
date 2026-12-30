import unittest
from unittest.mock import Mock, patch

from SmartVoyage.services import chat
from SmartVoyage.training import intent_data, routing


class IntentTrainingTests(unittest.TestCase):
    def test_disjoint_dialogues(self):
        data = intent_data.load()
        groups = {k: {r["dialogue_id"] for r in rows} for k, rows in data.items()}
        self.assertFalse(groups["train"] & groups["test"])
        self.assertFalse(groups["validation"] & groups["test"])
        self.assertTrue(
            set(intent_data.LABELS).issubset({r["label"] for r in data["train"]})
        )

    def test_adapter_fallback_and_readonly(self):
        impl = Mock()
        with patch.object(routing, "adapter", return_value=impl):
            for key, confidence in (
                ("L", 0.99),
                ("J", 0.99),
                ("A", 0.4),
                ("B", 0.99),
                ("O", 0.99),
            ):
                impl.predict.return_value = intent_data.LABELS[key], confidence
                self.assertIsNone(routing.choose("e11-v1", "", "4月8日杭州景点"))
            impl.predict.return_value = intent_data.LABELS["I"], 0.99
            self.assertEqual(
                routing.choose("e11-v1", "", "杭州景点"),
                (["attraction"], {"attraction": "杭州景点"}, ""),
            )
            impl.predict.reset_mock()
            self.assertIsNone(routing.choose("e11-v1", "", "不要订机票"))
            self.assertIsNone(routing.choose("e11-v1", "user: 查票", "杭州的"))
            impl.predict.assert_not_called()

    @patch.object(chat, "recognize_prompt", return_value=(["weather"], {}, "哪天？"))
    def test_config_switch(self, baseline):
        with patch.dict("os.environ", {"SV_INTENT_ADAPTER": ""}):
            self.assertEqual(chat.recognize(None, "", "厦门天气")[2], "哪天？")
        with patch.dict("os.environ", {"SV_INTENT_ADAPTER": "missing"}), patch.object(
            routing, "adapter", side_effect=FileNotFoundError
        ):
            self.assertEqual(chat.recognize(None, "", "厦门天气")[2], "哪天？")
        self.assertEqual(baseline.call_count, 2)
