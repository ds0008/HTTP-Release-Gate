"""Check a local HTTP service before promoting a build. Python 3.10+."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import re
from dataclasses import replace
from .suite import assertion, integer, load_policy, write_junit
from collections import Counter
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
import sys
import time

from .report import explain, html_report, html_suite_report, latency, markdown_report, markdown_suite_report, percent
from .lab import LabService, serve
from .request import Request, parse_status_codes, path, reject_constant, request_options
from .shape import diff_shapes, extract_shape, load_shape, save_shape

MAX_BODY = 65536
MAX_WORK_BODY = 1024 * 1024


_MISSING = object()


def _resolve_json_key(data: object, required_key: str) -> object:
    """Resolve a top-level or dot-separated nested JSON key, returning _MISSING if absent."""
    if not isinstance(data, dict):
        return _MISSING
    if required_key in data:
        return data[required_key]
    if "." not in required_key:
        return _MISSING
    current: object = data
    for part in required_key.split("."):
        if not isinstance(current, dict) or part not in current:
            return _MISSING
        current = current[part]
    return current


def _make_connection(port: int, request: Request) -> HTTPConnection:
    timeout = request.timeout_ms / 1000
    if request.tls:
        return HTTPSConnection("127.0.0.1", port, timeout=timeout, context=request.tls)
    return HTTPConnection("127.0.0.1", port, timeout=timeout)


def probe(port: int, endpoint: str, required_key: str | None = None, *,
          read_body: bool = False, request: Request = Request(),
          connection: HTTPConnection | None = None,
          captured_shape: list[dict] | None = None,
          drift_out: list[str] | None = None) -> str:
    owns_connection = connection is None
    if connection is None:
        connection = _make_connection(port, request)
    headers = {"Connection": "keep-alive" if request.keep_alive and not owns_connection else "close"}
    if request.authorization is not None:
        headers["Authorization"] = request.authorization
    method = request.method
    if request.body is not None:
        headers["Content-Type"] = "application/json"
    needs_json = required_key is not None or request.shape is not None or request.capture_shape
    try:
        connection.request(method, endpoint, body=request.body, headers=headers)
        response = connection.getresponse()
        if response.status not in request.expected_statuses:
            if not owns_connection:
                response.read(MAX_BODY)
            return f"http_{response.status}"
        if needs_json or read_body:
            limit = MAX_BODY if needs_json else MAX_WORK_BODY
            body = response.read(limit + 1)
            if len(body) > limit:
                return "body_too_large"
            if response.length:
                return "truncated_body"
        elif not owns_connection:
            response.read(MAX_BODY)
        if needs_json:
            try:
                data = json.loads(body, parse_constant=reject_constant)
            except (ValueError, RecursionError):
                return "invalid_json"
            if required_key is not None:
                actual = _resolve_json_key(data, required_key)
                if actual is _MISSING:
                    return "missing_key"
                if request.expected:
                    expected = request.expected[0]
                    if type(actual) is not type(expected) or actual != expected:
                        return "value_mismatch"
            if request.capture_shape and captured_shape is not None and not captured_shape:
                captured_shape.append(extract_shape(data))
            if request.shape is not None:
                drifts = diff_shapes(request.shape, extract_shape(data), set(request.ignore_fields))
                if drifts:
                    if drift_out is not None:
                        for item in drifts:
                            if item not in drift_out and len(drift_out) < 10:
                                drift_out.append(item)
                    return "shape_drift"
        return "ok"
    except (OSError, HTTPException):
        if not owns_connection:
            connection.close()
        return "transport_error"
    finally:
        if owns_connection:
            connection.close()


def error_budget(value: str) -> int:
    """Parse percentage points to integer basis points without float rounding."""
    if not re.fullmatch(r"[0-9]{1,3}(?:[.][0-9]{1,2})?", value):
        raise argparse.ArgumentTypeError("use a percentage with at most two decimal places")
    whole, _, fraction = value.partition(".")
    points = int(whole) * 100 + int(fraction.ljust(2, "0"))
    if points >= 10000:
        raise argparse.ArgumentTypeError("error limit must be less than 100%")
    return points


def parallel_samples(port, work, key, request, samples, workers):
    def attempt(index):
        started = time.perf_counter_ns()
        result = probe(port, work, key, read_body=True, request=request)
        return index, result, time.perf_counter_ns() - started

    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="gate-worker")
    try:
        # The CLI caps this list at 100. Consume in submission order.
        futures = [pool.submit(attempt, i) for i in range(1, samples + 1)]
        return [future.result() for future in futures]
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def check(port: int, ready: str | None, work: str, samples: int, min_pct: int,
          key: str | None, max_p95_ms: int | None = None, *,
          request: Request = Request(), ready_retries: int = 0,
          ready_retry_delay_ms: int = 250, concurrency: int = 1,
          max_p99_ms: int | None = None, error_bps: int | None = None) -> dict:
    # Only the work route receives credentials or a body.
    if ready is None:
        readiness = "skipped"
    else:
        ready_req = Request(tls=request.tls, timeout_ms=request.timeout_ms)
        readiness = probe(port, ready, request=ready_req)
        for _ in range(ready_retries):
            if readiness == "ok":
                break
            time.sleep(ready_retry_delay_ms / 1000)
            readiness = probe(port, ready, request=ready_req)
    results = Counter()
    failures = []
    durations = []
    captured_shape: list[dict] = []
    drift_lines: list[str] = []
    probe_kwargs: dict = {}
    if request.capture_shape:
        probe_kwargs["captured_shape"] = captured_shape
    if request.shape is not None:
        probe_kwargs["drift_out"] = drift_lines
    if readiness in ("ok", "skipped") and concurrency > 1:
        for index, result, elapsed in parallel_samples(port, work, key, request, samples, concurrency):
            durations.append(elapsed)
            results[result] += 1
            if result != "ok":
                failures.append({"request": index, "outcome": result})
    elif readiness in ("ok", "skipped"):
        conn = _make_connection(port, request) if request.keep_alive else None
        try:
            for index in range(1, samples + 1):
                started = time.perf_counter_ns()
                if conn is not None:
                    result = probe(port, work, key, read_body=True, request=request, connection=conn, **probe_kwargs)
                    if result == "transport_error":
                        conn = _make_connection(port, request)
                else:
                    result = probe(port, work, key, read_body=True, request=request, **probe_kwargs)
                durations.append(time.perf_counter_ns() - started)
                results[result] += 1
                if result != "ok":
                    failures.append({"request": index, "outcome": result})
        finally:
            if conn is not None:
                conn.close()
    total = sum(results.values())
    # Nearest rank, using every work attempt including failures. Exclude readiness.
    p95_ns = sorted(durations)[(95 * total - 1) // 100] if total else None
    slow = max_p95_ms is not None and total > 0 and p95_ns > max_p95_ms * 1_000_000
    p99_ns = sorted(durations)[(99 * total - 1) // 100] if total and max_p99_ms is not None else None
    tail_slow = p99_ns is not None and p99_ns > max_p99_ms * 1_000_000
    if error_bps is None:
        over_budget = 100 * results["ok"] < min_pct * total
    else:
        over_budget = 10000 * (total - results["ok"]) > error_bps * total
        min_pct = (10000 - error_bps) / 100
    passed = total > 0 and not (over_budget or slow or tail_slow)
    report = {"decision": "pass" if passed else "block", "port": port, "ready": readiness,
              "samples": total, "minimum_pct": min_pct,
              "error_pct": round(100 * (total - results["ok"]) / total, 2) if total else None,
              "p95_ms": p95_ns / 1_000_000 if total else None, "max_p95_ms": max_p95_ms,
              "latency_exceeded": slow,
              "durations_ms": [ns / 1_000_000 for ns in durations],
              "success_pct": round(100 * results["ok"] / total, 2) if total else None,
              "outcomes": dict(results), "failures": failures}
    if concurrency > 1:
        report["concurrency"] = concurrency
    if max_p99_ms is not None:
        report.update(p99_ms=p99_ns / 1_000_000 if p99_ns is not None else None,
                      max_p99_ms=max_p99_ms, p99_exceeded=tail_slow)
    if error_bps is not None:
        report.update(max_error_pct=error_bps / 100, error_budget_exceeded=over_budget)
    if drift_lines:
        report["drift"] = drift_lines
    if captured_shape:
        report["captured_shape"] = captured_shape[0]
    return report


def compare(baseline, candidate, max_drop_pp):
    """Compare equal sample sizes with integer arithmetic, before rounding for display."""
    report = {**candidate, "baseline": baseline, "drop_pp": None, "max_drop_pp": max_drop_pp}
    if baseline["decision"] != "pass":
        report.update(decision="block", reason="baseline")
    elif candidate["samples"]:
        count = candidate["samples"]
        if baseline["samples"] != count:
            raise ValueError("baseline and candidate must have the same sample size")
        difference = baseline["outcomes"]["ok"] - candidate["outcomes"].get("ok", 0)
        report["drop_pp"] = round(100 * difference / count, 2)
        if candidate["decision"] == "pass" and 100 * difference > max_drop_pp * count:
            report.update(decision="block", reason="drop")
    return report


def render(report):
    outcomes = ", ".join(f"{n} {name}" for name, n in sorted(report["outcomes"].items()))
    pct = report["success_pct"]
    result = "skipped" if pct is None else f"{pct:g}% ({outcomes})"
    prefix = (f"Baseline    {percent(report['baseline'])} · p95 {latency(report['baseline'])}\n"
              if "baseline" in report else "")
    errors = "skipped" if pct is None else f"{report['error_pct']:g}%"
    extra = ""
    if "concurrency" in report:
        extra += f"Workers     {report['concurrency']}\n"
    if "p99_ms" in report:
        value = "skipped" if report["p99_ms"] is None else f"{report['p99_ms']} ms"
        extra += f"p99         {value} (limit {report['max_p99_ms']} ms)\n"
    if "max_error_pct" in report:
        extra += f"Error limit {report['max_error_pct']}%\n"
    return prefix + extra + (f"Readiness   {report['ready']}\n"
            f"Requests    {result}\n"
            f"Error rate  {errors}\n"
            f"p95         {latency(report)}\n"
            f"Minimum     {report['minimum_pct']}%\n"
            f"Decision    {report['decision'].upper()}\n"
            f"Reason      {explain(report)}")


def prometheus(report):
    """A gauge snapshot of one run. Never emit paths, response data or user labels."""
    gauges = [
        ("passed", "One if the last release check passed.", int(report["decision"] == "pass")),
        ("ready", "One for HTTP 200, zero for failure, NaN when skipped.",
         "NaN" if report["ready"] == "skipped" else int(report["ready"] == "ok")),
        ("requests", "Work requests in the last check.", report["samples"]),
        ("failures", "Failed work requests in the last check.",
         report["samples"] - report["outcomes"].get("ok", 0)),
        ("success_ratio", "Fraction of work requests that passed.",
         report["outcomes"].get("ok", 0) / report["samples"] if report["samples"] else "NaN"),
        ("minimum_ratio", "Minimum required success fraction.", report["minimum_pct"] / 100),
        ("p95_seconds", "Nearest-rank p95 of work probe durations in seconds.",
         report["p95_ms"] / 1000 if report["samples"] else "NaN"),
        ("timestamp_seconds", "Unix time when the latest check finished.", int(time.time())),
    ]
    if report["max_p95_ms"] is not None:
        gauges.append(("max_p95_seconds", "Maximum allowed p95 in seconds.", report["max_p95_ms"] / 1000))
    if "baseline" in report:
        ref = report["baseline"]
        ratio = ref["outcomes"].get("ok", 0) / ref["samples"] if ref["samples"] else "NaN"
        gauges.append(("baseline_ratio", "Fraction of successful baseline requests.", ratio))
    lines = []
    for name, help_text, value in gauges:
        metric = "release_check_" + name
        lines.extend([f"# HELP {metric} {help_text}", f"# TYPE {metric} gauge", f"{metric} {value}"])
    return "\n".join(lines)


def run_suite(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    allowed = {"config", "format", "junit", "html", "https", "ca_file", "method",
               "interactive", "keep_alive", "ready_retries", "ready_retry_delay_ms", "ignore_field"}
    disallowed = any(
        v is not None and v is not False and v != []
        and not (k == "ready_retries" and v == 0)
        and not (k == "ready_retry_delay_ms" and v == 250)
        for k, v in vars(args).items() if k not in allowed
    )
    if disallowed or args.ignore_field or args.method != "GET" or args.format == "prometheus":
        parser.error("--config supports GET, HTTPS, JUnit, HTML, keep-alive and text, JSON or markdown output")
    try:
        args.port, endpoints = load_policy(args.config)
        base = request_options(args)
    except ValueError as exc:
        parser.error(str(exc))
    reports = []
    for endpoint in endpoints:
        request = replace(base, timeout_ms=endpoint.timeout, expected=endpoint.expected,
                          expected_statuses=endpoint.expected_statuses, keep_alive=args.keep_alive)
        report = check(args.port, None, endpoint.route, endpoint.samples, endpoint.minimum,
                       endpoint.key, endpoint.budget, request=request)
        if endpoint.name is not None:
            report["name"] = endpoint.name
        report["explanation"] = explain(report)
        reports.append(report)
    passed = all(r["decision"] == "pass" for r in reports)
    decision = "pass" if passed else "block"
    if args.junit is not None:
        try:
            write_junit(args.junit, reports)
        except OSError:
            parser.error("cannot create JUnit report")
    if args.html:
        try:
            with open(args.html, "x", encoding="utf-8") as file:
                file.write(html_suite_report(decision, reports))
        except OSError as exc:
            parser.error(f"cannot write report: {exc}")
    if args.format == "markdown":
        print(markdown_suite_report(decision, reports))
    elif args.format == "text" or (args.format is None and sys.stdout.isatty()):
        for i, report in enumerate(reports, 1):
            label = f"Endpoint {i} ({report['name']})" if "name" in report else f"Endpoint {i}"
            print(f"{label}\n{render(report)}")
        print("Overall", decision.upper())
    else:
        print(json.dumps({"decision": decision, "endpoints": reports}, sort_keys=True))
    return int(not passed)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--config", metavar="YAML", help="check a list of local GET endpoints")
    parser.add_argument("--timeout-ms", type=int, help="socket timeout in milliseconds (default 2000)")
    parser.add_argument("--expect-json", help="exact JSON scalar for --require-key")
    parser.add_argument("--expect-status", help="comma-separated expected HTTP status codes (default 200)")
    parser.add_argument("--junit", metavar="FILE", help="write a new JUnit XML report")
    mode.add_argument("--port", type=int, help="port on 127.0.0.1")
    mode.add_argument("--demo", choices=["healthy", "regression", "login", "drift"],
                      help="login returns HTML when JSON is expected")
    mode.add_argument("--interactive", action="store_true", help="choose a demo in the terminal")
    parser.add_argument("--baseline-port", type=int, help="sample a reference build on another local port")
    parser.add_argument("--max-drop-pp", type=int, help="allowed drop in percentage points (default 0)")
    parser.add_argument("--html", metavar="FILE", help="write a new standalone report, refusing to overwrite")
    parser.add_argument("--route", type=path, help="sample one route without a readiness probe")
    parser.add_argument("--ready", type=path, help="readiness GET path (default /ready)")
    parser.add_argument("--work", type=path, help="work path (default /work)")
    parser.add_argument("--ready-retries", type=int, default=0,
                        help="retry failed readiness probes up to N times (0-30, default 0)")
    parser.add_argument("--ready-retry-delay-ms", type=int, default=250,
                        help="delay between readiness retries in milliseconds (50-5000, default 250)")
    parser.add_argument("--keep-alive", action="store_true",
                        help="reuse one TCP/TLS connection across sequential work samples")
    parser.add_argument("--https", action="store_true", help="verify HTTPS on 127.0.0.1")
    parser.add_argument("--ca-file", help="CA bundle for HTTPS, in PEM format")
    parser.add_argument("--auth-env", metavar="NAME", help="environment variable holding the Authorization header")
    parser.add_argument("--method", choices=["GET", "HEAD", "POST"], default="GET")
    parser.add_argument("--json-env", metavar="NAME", help="environment variable holding a repeatable JSON POST body")
    parser.add_argument("--samples", type=int, help="1 to 100 requests (default 20 GET/HEAD or 1 POST)")
    parser.add_argument("--concurrency", type=int, help="1-8 workers for a single local GET route")
    parser.add_argument("--max-p99-ms", type=int, help="maximum nearest-rank p99 in milliseconds")
    parser.add_argument("--max-error-pct", type=error_budget, metavar="PERCENT",
                        help="0 to 99.99 percent, replaces --min-pct")
    parser.add_argument("--min-pct", type=int)
    parser.add_argument("--max-p95-ms", type=int, help="block if p95 work duration exceeds this many milliseconds")
    parser.add_argument("--require-key", help="require a top-level or dot-path JSON key on work responses")
    parser.add_argument("--save-shape", metavar="FILE", help="save JSON response field names and types (no values)")
    parser.add_argument("--check-shape", metavar="FILE", help="block if response removes fields or changes types")
    parser.add_argument("--ignore-field", action="append", default=[], metavar="PATH",
                        help="ignore a field path during --check-shape (repeatable)")
    parser.add_argument("--format", choices=["json", "text", "prometheus", "markdown"])
    return parser


def _emit_single_output(args: argparse.Namespace, parser: argparse.ArgumentParser, report: dict) -> None:
    if args.junit is not None:
        try:
            write_junit(args.junit, [report])
        except OSError:
            parser.error("cannot create JUnit report")
    if args.html:
        try:
            with open(args.html, "x", encoding="utf-8") as file:
                file.write(html_report(report))
        except OSError as exc:
            parser.error(f"cannot write report: {exc}")

    fmt = args.format or ("text" if sys.stdout.isatty() else "json")
    if fmt == "prometheus":
        print(prometheus(report))
    elif fmt == "markdown":
        print(markdown_report(report))
    elif fmt == "text":
        print(render(report))
    else:
        print(json.dumps(report, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.config is not None:
        return run_suite(args, parser)
    if args.max_error_pct is not None and args.min_pct is not None:
        parser.error("choose --max-error-pct or --min-pct")
    if args.max_p99_ms is not None and not 1 <= args.max_p99_ms <= 3600000:
        parser.error("max-p99-ms must be between 1 and 3600000")
    if args.max_error_pct is not None or args.max_p99_ms is not None:
        if args.baseline_port is not None or args.demo == "drift" or args.interactive:
            parser.error("p99 and error budgets require a single check")
    if args.min_pct is None:
        args.min_pct = 95
    if args.route:
        if args.work or args.ready:
            parser.error("use --route alone or specify --ready and --work")
        args.work = args.route
    else:
        args.ready = args.ready or "/ready"
        args.work = args.work or "/work"
    if args.samples is None:
        args.samples = 1 if args.method == "POST" else 20
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if not 1 <= args.samples <= 100 or not 1 <= args.min_pct <= 100:
        parser.error("samples and min-pct must each be between 1 and 100")
    if args.concurrency is not None:
        if not 1 <= args.concurrency <= min(args.samples, 8):
            parser.error("concurrency must be 1-8 and cannot exceed samples")
        if args.concurrency > 1 and (
                not args.route or args.method != "GET" or args.keep_alive
                or args.baseline_port is not None or args.save_shape is not None or args.check_shape is not None):
            parser.error("multiple workers need one GET --route without keep-alive, baseline or shape files")
    if args.max_p95_ms is not None and args.max_p95_ms <= 0:
        parser.error("max-p95-ms must be a positive integer")
    if not 0 <= args.ready_retries <= 30:
        parser.error("ready-retries must be between 0 and 30")
    if not 50 <= args.ready_retry_delay_ms <= 5000:
        parser.error("ready-retry-delay-ms must be between 50 and 5000")
    if args.ready == args.work or args.require_key == "":
        parser.error("choose different paths and a nonempty key if used")
    try:
        timeout = integer(args.timeout_ms if args.timeout_ms is not None else 2000, "timeout-ms", 60000)
        if args.expect_json is not None and not args.require_key:
            parser.error("--expect-json requires --require-key")
        expected = assertion(args.expect_json) if args.expect_json is not None else ()
        expected_statuses = parse_status_codes(args.expect_status) if args.expect_status is not None else (200,)
        if args.save_shape and args.check_shape:
            parser.error("use either --save-shape or --check-shape, not both")
        if args.ignore_field and not args.check_shape:
            parser.error("--ignore-field requires --check-shape")
        expected_shape = load_shape(args.check_shape) if args.check_shape else None
        request = replace(request_options(args), timeout_ms=timeout, expected=expected,
                          expected_statuses=expected_statuses, shape=expected_shape,
                          ignore_fields=tuple(args.ignore_field), capture_shape=bool(args.save_shape))
    except ValueError as exc:
        parser.error(str(exc))
    if args.interactive:
        print("Choose a demo   1. Healthy   2. Three HTTP 503s   3. HTML login page   4. Compare two builds", file=sys.stderr)
        args.demo = {"1": "healthy", "2": "regression", "3": "login", "4": "drift"}.get(sys.stdin.readline().strip())
        if not args.demo:
            parser.error("enter 1, 2, 3 or 4")

    if args.baseline_port is not None and (
            args.demo or not 1 <= args.baseline_port <= 65535 or args.port == args.baseline_port):
        parser.error("choose a different baseline port (1-65535) with --port")
    if args.max_drop_pp is not None and (
            not 0 <= args.max_drop_pp <= 100 or (not args.baseline_port and args.demo != "drift")):
        parser.error("--max-drop-pp requires a comparison and must be 0-100")
    if args.demo == "login" and args.require_key is None:
        args.require_key = "products"

    def measure(port: int) -> dict:
        return check(port, args.ready, args.work, args.samples, args.min_pct, args.require_key,
                     args.max_p95_ms, request=request, ready_retries=args.ready_retries,
                     ready_retry_delay_ms=args.ready_retry_delay_ms,
                     concurrency=args.concurrency or 1, max_p99_ms=args.max_p99_ms, error_bps=args.max_error_pct)

    def simulate(scenario: str) -> dict:
        service = LabService()
        service.activate(scenario)
        with serve(service) as base:
            return measure(int(base.rsplit(":", 1)[1]))

    if args.demo:
        baseline = simulate("healthy") if args.demo == "drift" else None
        report = simulate(args.demo)
        report["demo"] = args.demo
    else:
        baseline = measure(args.baseline_port) if args.baseline_port else None
        report = measure(args.port)
    if baseline is not None:
        report = compare(baseline, report, args.max_drop_pp or 0)
    captured = report.pop("captured_shape", None)
    if args.save_shape:
        if captured is None:
            parser.error("could not capture a JSON response shape")
        try:
            save_shape(args.save_shape, captured)
        except OSError as exc:
            parser.error(f"cannot write shape file: {exc}")
        print(f"Saved response shape to {args.save_shape}. Review field names before committing.", file=sys.stderr)
    report["explanation"] = explain(report)
    _emit_single_output(args, parser, report)
    return int(report["decision"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
