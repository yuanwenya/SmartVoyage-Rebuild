import unittest
from unittest.mock import Mock, patch
from SmartVoyage.workers import consumer


class WorkerTests(unittest.TestCase):
    @patch.object(consumer,"handle")
    def test_ack_boundary(self, handle):
        ch = Mock()
        ch.basic_get.return_value = (Mock(delivery_tag=7),None,b"1")
        handle.side_effect = RuntimeError("transaction aborted")
        with self.assertRaises(RuntimeError):
            consumer.consume_one(ch)
        ch.basic_ack.assert_not_called()
        ch.basic_nack.assert_called_once_with(7,requeue=True)
        handle.side_effect = None
        handle.return_value = True
        self.assertTrue(consumer.consume_one(ch))
        ch.basic_ack.assert_called_once_with(7)
