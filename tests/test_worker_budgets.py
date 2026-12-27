"""Local fixtures and exact boundaries for optional CLI sampling controls."""
import contextlib
import io
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from http_release_gate.cli import check, main, parallel_samples, render
from http_release_gate.request import Request


class WorkerBudgets(unittest.TestCase):
    def test_fixed_work(self):
        lock = threading.Lock()
        barrier = threading.Barrier(4, timeout=5)
        active = peak = calls = 0

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                nonlocal active, peak, calls
                with lock:
                    calls += 1
                    number = calls
                    active += 1
                    peak = max(peak, active)
                try:
                    if number <= 4:
                        barrier.wait()
                finally:
                    with lock:
                        active -= 1
                self.send_response(503 if number == 5 else 200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = main(["--port", str(server.server_port), "--route", "/work", "--samples", "20",
                               "--concurrency", "4", "--max-error-pct", "4.99", "--format", "json"])
            finally:
                server.shutdown()
                thread.join()
        report = json.loads(out.getvalue())
        self.assertEqual((rc, calls, peak), (1, 20, 4))
        self.assertEqual(report["outcomes"], {"ok": 19, "http_503": 1})
        self.assertEqual(len(report["durations_ms"]), 20)
        self.assertEqual(report["concurrency"], 4)
        self.assertEqual(len(report["failures"]), 1)
        self.assertTrue(report["error_budget_exceeded"])

    def test_submission_order_and_shutdown(self):
        event = threading.Event()
        lock = threading.Lock()
        first = True

        def out_of_order(*args, **kwargs):
            nonlocal first
            with lock:
                waiting, first = first, False
            if waiting:
                self.assertTrue(event.wait(3))
            else:
                event.set()
            return "ok"

        with patch("http_release_gate.cli.probe", side_effect=out_of_order):
            data = parallel_samples(1, "/", None, Request(), 8, 2)
        self.assertEqual([i for i, _, _ in data], list(range(1, 9)))
        with patch("http_release_gate.cli.probe", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                parallel_samples(1, "/", None, Request(), 8, 2)
        self.assertFalse(any(t.name.startswith("gate-worker") for t in threading.enumerate()))

    def test_failure_position(self):
        rows = [(1, "ok", 100), (2, "transport_error", 300), (3, "ok", 200)]
        with patch("http_release_gate.cli.parallel_samples", return_value=rows):
            report = check(1, None, "/", 3, 95, None, concurrency=2)
        self.assertEqual(report["failures"], [{"request": 2, "outcome": "transport_error"}])
        self.assertEqual(report["p95_ms"], 0.0003)

    def test_boundaries(self):
        for errors, budget, limit, decision in [(1, 100, 99, "pass"), (2, 100, 98, "block"),
                                                 (1, 99, 100, "block"), (0, 0, 98, "block")]:
            ticks = [tick for n in range(1, 101) for tick in (0, n * 1000000)]
            outcomes = ["ok"] * (100 - errors) + ["http_503"] * errors
            with patch("http_release_gate.cli.probe", side_effect=outcomes), patch(
                    "http_release_gate.cli.time.perf_counter_ns", side_effect=ticks):
                report = check(1, None, "/", 100, 95, None, 95, max_p99_ms=limit, error_bps=budget)
            self.assertEqual(report["decision"], decision)
            self.assertEqual(report["p99_ms"], 99)
            self.assertEqual(report["p95_ms"], 95)
            if errors == 2:
                self.assertIn("Error rate exceeded", render(report))
                self.assertIn("p99 was", render(report))

    def test_skipped_and_default(self):
        with patch("http_release_gate.cli.probe", return_value="transport_error"):
            r = check(1, "/ready", "/", 20, 95, None, max_p99_ms=100, error_bps=0)
            self.assertEqual((r["decision"], r["p99_ms"]), ("block", None))
            self.assertIn("skipped", render(r))
            default = check(1, None, "/", 1, 95, None)
            for key in ("p99_ms", "max_error_pct", "concurrency"):
                self.assertNotIn(key, default)

    def test_invalid_before_traffic(self):
        with patch("http_release_gate.cli.probe") as probe, contextlib.redirect_stderr(io.StringIO()):
            for args in ["--concurrency 0", "--concurrency 9", "--concurrency 3 --samples 2",
                         "--concurrency 2 --keep-alive", "--concurrency 2 --method HEAD",
                         "--concurrency 2 --method POST --json-env BODY", "--concurrency 2 --save-shape x",
                         "--max-error-pct 0 --min-pct 95", "--max-error-pct 100", "--max-error-pct nan",
                         "--max-error-pct 0.001", "--max-p99-ms 0", "--max-p99-ms 3600001"]:
                with self.subTest(args=args), self.assertRaises(SystemExit) as exc:
                    main(["--port", "8000", "--route", "/", *args.split()])
                self.assertEqual(exc.exception.code, 2)
            probe.assert_not_called()
