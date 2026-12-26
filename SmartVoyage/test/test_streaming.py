"""验证回答按语义边界显示，同时保留 Function Calling。"""
import unittest
from unittest.mock import Mock

from langchain_core.messages import AIMessageChunk
from SmartVoyage.utils.streaming import SentenceBuffer, model_turn


class StreamingTests(unittest.TestCase):
    def test_sentence_and_list(self):
        out = []
        buf = SentenceBuffer(out.append)
        buf.feed("北京今天的气温在-12.")
        self.assertFalse(out)
        buf.feed("5℃到1℃之间。天")
        self.assertEqual(out, ["北京今天的气温在-12.5℃到1℃之间。"])
        buf.feed("气晴朗。\n- 余票8张。票价")
        self.assertTrue(out[-1].endswith("天气晴朗。\n"))
        buf.feed("2680.00元\n")
        self.assertTrue(out[-1].endswith("- 余票8张。票价2680.00元\n"))

    def test_preview_while_generating(self):
        out = []
        def chunks():
            yield AIMessageChunk(content="今天")
            self.assertFalse(out)
            yield AIMessageChunk(content="晴。明")
            self.assertEqual(out, ["今天晴。"])
            yield AIMessageChunk(content="天多云")
        bound = Mock()
        bound.stream.return_value = chunks()
        reply = model_turn(bound, [], out.append)
        self.assertEqual(reply.text, "今天晴。明天多云")
        bound.invoke.assert_not_called()

    def test_tool_call_is_not_an_answer(self):
        bound = Mock()
        bound.stream.return_value = [
            AIMessageChunk(content="", tool_call_chunks=[dict(name="query_weather", id="q1",
                           index=0, args='{"sql":"')]),
            AIMessageChunk(content="", tool_call_chunks=[dict(name=None, id=None, index=0,
                           args='SELECT 1"}')])]
        out = []
        reply = model_turn(bound, [], out.append)
        self.assertFalse(out)
        self.assertEqual(reply.tool_calls[0]["args"], {"sql": "SELECT 1"})
        self.assertEqual(reply.tool_calls[0]["id"], "q1")


    def test_http_preview_before_final(self):
        import asyncio
        from threading import Event, Thread
        from werkzeug.serving import make_server
        from SmartVoyage.a2a_server.ticket_server import TicketQueryServer
        from SmartVoyage.utils.streaming import query_app
        from SmartVoyage.utils.transport import TaskClient
        from SmartVoyage.test.test_main import reply
        from SmartVoyage.test.test_transport import task

        seen = Event()

        class Expert(TicketQueryServer):
            def handle_task(self, request, preview=None):
                preview("查到了。")
                answer = reply("完整回答" if seen.wait(4) else "没有提前显示")
                answer.id = request.id
                return answer

        server = make_server("127.0.0.1", 0, query_app(Expert(model=Mock())), threaded=True)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = TaskClient(f"http://127.0.0.1:{server.server_port}")
            def show(text):
                self.assertEqual(text, "查到了。")
                seen.set()
            result = asyncio.run(client.stream_query(task("查票"), show))
            self.assertEqual(result.artifacts[0]["parts"][0]["text"], "完整回答")
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
