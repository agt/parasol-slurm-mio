"""The watches, with a Kubernetes that is a small server in this file."""
import http.client
import http.server
import json
import os
import queue
import tempfile
import threading
import time
import unittest
from unittest import mock

from slurm_mio import kube


class Server(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self.server.asked.append((self.path, self.headers["Authorization"]))
        if self.server.status != 200:
            self.send_response(self.server.status)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"no")
            return
        self.send_response(200)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        self.wfile.flush()
        while (event := self.server.events.get()) is not None:
            line = json.dumps(event).encode() + b"\n"
            self.wfile.write(b"%x\r\n%s\r\n" % (len(line), line))
            self.wfile.flush()
            if event["type"] == "ERROR":
                break
        self.wfile.write(b"0\r\n\r\n")

    def log_message(self, *_):
        pass


class Watches(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
        self.server.daemon_threads, self.server.handle_error = True, lambda *_: None        # a watch that ends may just hang up
        self.server.asked, self.server.status, self.server.events, self.log = [], 200, queue.Queue(), []
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        account = tempfile.TemporaryDirectory()
        with open(account.name + "/token", "w") as f:
            f.write("secret\n")
        for p in mock.patch.object(kube, "ACCOUNT", account.name), mock.patch.object(kube.time, "sleep", lambda s: threading.Event().wait(min(s, 0.05))):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(account.cleanup)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.events.put, None)

    def watch(self):
        return kube.Watch("/pods?watch=true", lambda *w: self.log.append(" ".join(map(str, w))),
                          lambda timeout: http.client.HTTPConnection(*self.server.server_address, timeout=timeout))

    def until(self, true):
        end = time.monotonic() + 10
        while not true():
            self.assertLess(time.monotonic(), end)
            threading.Event().wait(0.01)

    def running(self):
        w = self.watch()
        self.assertTrue(w.changed())
        self.until(lambda: w.runs)
        self.assertTrue(w.changed())                            # what changed before it ran may not be in the last list
        self.assertFalse(w.changed())
        return w

    def test_a_change_is_heard_once(self):
        w = self.running()
        self.assertEqual(self.server.asked, [("/pods?watch=true", "Bearer secret")])
        self.server.events.put({"type": "BOOKMARK", "object": {}})
        self.server.events.put({"type": "MODIFIED", "object": {}})
        self.until(lambda: w.news)
        self.assertEqual([w.changed(), w.changed()], [True, False])

    def test_a_sign_of_life_is_no_change(self):
        w = self.running()
        self.server.events.put({"type": "BOOKMARK", "object": {}})
        threading.Event().wait(0.3)
        self.assertFalse(w.changed())

    def test_after_its_end_it_begins_again_if_somebody_asks(self):
        for end in ({"type": "ERROR", "object": {"code": 410}}, None):
            w = self.running()
            asked = len(self.server.asked)
            self.server.events.put(end)
            self.until(lambda: not w.runs)
            threading.Event().wait(0.3)
            self.assertEqual(len(self.server.asked), asked)     # nobody has asked
            self.assertEqual([w.changed(), w.changed()], [True, True])
            self.until(lambda: w.runs)
            self.assertEqual(len(self.server.asked), asked + 1)
            self.server.events.put(None)
        self.assertIn("410", self.log[0])

    def test_silence_ends_it(self):
        with mock.patch.object(kube, "SILENCE", 0.5):
            w = self.running()
            self.until(lambda: not w.runs)
        self.assertTrue(w.changed())
        self.assertIn("TimeoutError", self.log[0])

    def test_one_that_is_refused_is_tried_again_and_told_once(self):
        self.server.status = 403
        w = self.watch()
        self.until(lambda: w.changed() and len(self.server.asked) > 3)
        self.assertTrue(w.changed())
        self.assertEqual(self.log, ["watch /pods: Trouble 403 no"])
        self.server.status = 200
        self.until(lambda: w.changed() and w.runs)


class Requests(unittest.TestCase):
    def test_what_is_a_verdict_on_a_job(self):
        k = kube.Kube("u")
        for status, answer, verdict in ((201, {}, ""), (409, {"reason": "AlreadyExists"}, ""), (403, {"message": "exceeded quota: u"}, "exceeded quota: u"),
                                        (409, {"reason": "Conflict", "message": "Operation cannot be fulfilled on resourcequotas"}, None), (429, {}, None), (503, {}, None)):
            with self.subTest(status=status, answer=answer), mock.patch.object(k, "request", lambda *_: (status, answer)):
                if verdict is None:
                    self.assertRaises(kube.Trouble, k.create_job, {"metadata": {"name": "x"}})
                else:
                    self.assertEqual(k.create_job({"metadata": {"name": "x"}}), verdict)

    def test_a_refusal_belongs_to_one_job(self):
        """Events stay for an hour, and a Slurm that has lost its state counts its jobs from the beginning again."""
        k = kube.Kube("u")
        def event(uid, at, text):
            return {"involvedObject": {"name": "slurm-1000-t1", "uid": uid}, "lastTimestamp": at, "message": text}
        with mock.patch.object(k, "list", lambda *_, **__: [event("new", "2026-12-29T12:00:02Z", "later"), event("old", "2026-12-29T11:00:00Z", "of another"), event("new", "2026-12-29T12:00:00Z", "first")]):
            self.assertEqual(k.refusals(), {"new": "later", "old": "of another"})
