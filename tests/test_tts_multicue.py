import unittest

from backend import cancellation
from backend.capcut_tts_native import (
    fetch_batch_recursive,
    is_rate_limit_error,
    make_fresh_capcut_client,
    submit_and_query_multicue,
)


class _RateLimitErr(RuntimeError):
    def __init__(self):
        super().__init__("rate limit 3100")
        self.status_code = 429
        self.response_data = {"ret": "3100"}


class _FakeClient:
    def __init__(self, dev_id, fail_once_state=None):
        self.device_id = dev_id
        self.fail_once_state = fail_once_state

    def create_tts_task(self, texts, voice=None, resource_id=None):
        if self.fail_once_state is not None and not self.fail_once_state["failed"]:
            self.fail_once_state["failed"] = True
            self.fail_once_state["first_dev"] = self.device_id
            raise _RateLimitErr()
        if self.fail_once_state is not None:
            self.fail_once_state["second_dev"] = self.device_id
        self._texts = list(texts)
        return {"data": {"tasks": [{"id": "t1", "token": "tok1", "bind_id": "b1"}]}}

    def query_tts_task(self, tid, tok, bind_id=""):
        return {"data": {"tasks": [{"status": "succeed"}]}}

    def extract_tts_artifacts(self, q):
        return [{"speech_url": f"https://cdn.example/{i}.mp3", "text": t} for i, t in enumerate(self._texts)]


class TestTTSMultiCue(unittest.TestCase):
    def test_fresh_client_rotates_device_id(self):
        c1 = make_fresh_capcut_client()
        c2 = make_fresh_capcut_client()
        self.assertNotEqual(c1.device.device_id, c2.device.device_id)
        self.assertEqual(len(c1.device.device_id), 20)

    def test_rate_limit_rotates_device_and_recovers(self):
        state = {"failed": False}
        seq = iter(["11111111111111111111", "22222222222222222222"])
        waits = []
        arts = submit_and_query_multicue(
            ["Câu một", "Câu hai"],
            voice="BV074_streaming",
            resource_id="res1",
            client_factory=lambda: _FakeClient(next(seq), state),
            sleep_fn=waits.append,
        )
        self.assertEqual(len(arts), 2)
        self.assertEqual(state["first_dev"], "11111111111111111111")
        self.assertEqual(state["second_dev"], "22222222222222222222")
        self.assertIn(12, waits)

    def test_recursive_split_on_artifact_mismatch(self):
        calls = []

        def fake_submit(texts, voice, resource_id, cancel_check=None):
            calls.append(len(texts))
            if len(texts) == 4:
                return [{"speech_url": "https://cdn.example/only1.mp3"}]
            return [{"speech_url": f"https://cdn.example/{t}.mp3"} for t in texts]

        items = [{"clean_text": f"c{i}"} for i in range(4)]
        pairs = fetch_batch_recursive(items, "BV074_streaming", "res1", submit_fn=fake_submit)
        self.assertEqual(len(pairs), 4)
        self.assertEqual(calls, [4, 2, 2])

    def test_cancel_stops_immediately(self):
        self.assertTrue(is_rate_limit_error(_RateLimitErr()))
        with self.assertRaises(cancellation.TaskCancelled):
            fetch_batch_recursive([{"clean_text": "x"}], "BV074_streaming", cancel_check=lambda: True)


if __name__ == "__main__":
    unittest.main()
