"""Exercise the real scheduler without a provider account."""

import threading
import unittest
from unittest.mock import Mock, patch
from backend import capcut_tts_native as native, cancellation
from backend.text_normalizer import normalize


def items(n):
    return [{"clean_text": f"Câu {i}"} for i in range(n)]


class AutomaticTTS(unittest.TestCase):
    def plan(self, total, fetch=None):
        sequence = []
        data = items(total)
        with patch.object(
            native,
            "fetch_batch_recursive",
            side_effect=fetch or (lambda p, *a, **kw: p),
        ):
            groups = list(
                native.batches(
                    data,
                    20,
                    None,
                    "BV074_streaming",
                    "RID",
                    lambda: False,
                    on_wave=lambda w, n: sequence.append((w, n)),
                )
            )
        self.assertEqual([x for _, rows in groups for x in rows], data)
        return sequence

    def test_concurrency_ceiling(self):
        self.assertEqual(native.AUTO_BATCH_LIMIT, 3)
        self.assertEqual(max(w for w, _ in self.plan(1000)), 3)

    def test_thresholds(self):
        for n in (1, 5, 6, 11, 20, 21, 100, 101):
            with self.subTest(n=n):
                actual = self.plan(n)
                if n <= 5:
                    self.assertEqual(actual, [(1, 1)] * n)
                elif n <= 100:
                    self.assertEqual(
                        actual, [(1, min(20, n - i)) for i in range(0, n, 20)]
                    )
                else:
                    self.assertEqual(actual, [(1, 20), (1, 20), (2, 20), (2, 20)])

    def test_parallel_recovery(self):
        barrier = threading.Barrier(3, timeout=4)

        def provider(chunk, *a, **kw):
            if chunk[0]["clean_text"] in {"Câu 120", "Câu 140", "Câu 160"}:
                barrier.wait()
                if chunk[0]["clean_text"] == "Câu 140":
                    native.defer_requests(RuntimeError("429"), 0)
            return chunk

        with (
            patch.object(native, "_epoch", 0),
            patch.object(native, "_resume", 0),
            patch.object(native, "wait_ready"),
        ):
            widths = [w for w, n in self.plan(400, provider)]
        self.assertEqual(widths[:10], [1, 1, 2, 2, 3, 1, 1, 2, 2, 3])

    def test_partial_response(self):
        calls = []

        def provider(texts, voice, resource_id, **kw):
            self.assertEqual((voice, resource_id), ("BV074_streaming", "RID"))
            calls.append(texts)
            return [
                {"speech_url": t, "text": t}
                for t in reversed(texts)
                if len(texts) == 1 or t not in ("Câu 2", "Câu 8")
            ]

        data = items(11)
        pairs = native.fetch_batch_recursive(
            data, "BV074_streaming", "RID", submit_fn=provider
        )
        self.assertEqual(calls[1:], [["Câu 2"], ["Câu 8"]])
        self.assertEqual(
            [it["clean_text"] for it in data], [a["speech_url"] for i, a in pairs]
        )

    def test_empty_slot(self):
        submit = Mock(side_effect=[[{"url": "a"}, {}, {"url": "c"}], [{"url": "b"}]])
        pairs = native.fetch_batch_recursive(items(3), "v", submit_fn=submit)
        self.assertEqual([a["url"] for i, a in pairs], list("abc"))
        self.assertEqual(submit.call_args.args[0], ["Câu 1"])

    def test_poll_limit_does_not_resubmit_job(self):
        client = Mock()
        client.create_tts_task.return_value = {
            "data": {"tasks": [{"id": "a", "token": "t"}]}
        }
        client.query_tts_task.side_effect = [
            RuntimeError("rate limit"),
            {"data": {"tasks": [{"status": "done"}]}},
        ]
        waits = []
        native.submit_and_query_multicue(
            ["Lời"], "V", client_factory=lambda: client, sleep_fn=waits.append
        )
        self.assertEqual(client.create_tts_task.call_count, 1)
        self.assertEqual(client.create_tts_task.call_args.args[0], "Lời")
        self.assertIn(12, waits)

    def test_retry_after_and_cancel(self):
        err = RuntimeError("rate limit")
        err.retry_after = "91"
        with patch.object(native, "_resume", 0), patch.object(native, "_epoch", 0):
            self.assertEqual(native.defer_requests(err, 0), 91)
            with self.assertRaises(cancellation.TaskCancelled):
                native.wait_ready(lambda: True)

    def test_genre_default_and_override(self):
        p = {"genre": "tien_hiep"}
        self.assertEqual(normalize("10.000 linh thạch", p), "một vạn linh thạch")
        p["studio"] = {"normalize": False}
        self.assertEqual(normalize("10.000 linh thạch", p), "10.000 linh thạch")
