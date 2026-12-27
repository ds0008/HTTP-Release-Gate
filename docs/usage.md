# HTTP Release Gate reference

Use the installed `http-release-gate` command, `python3 release-check.pyz` or `python3 -m http_release_gate` from the repository root. Existing `release-check` commands and the source launcher `python3 release_check.py` still work. Check [SHA256SUMS](https://github.com/ppsudipta/HTTP-Release-Gate/releases/download/v0.7.0/SHA256SUMS) alongside the downloads.

## Requests

The CLI and [GitHub Action](../action.yml) target 127.0.0.1 only. For Action inputs, omit the leading `--`. The Action uses fixed environment names for authorization and JSON, as shown below.

| Input | Default | Behavior |
| --- | --- | --- |
| `port` | Required | Candidate port from 1 to 65535 |
| `route` | Off | Sample just this path. The report shows readiness as skipped. |
| `ready`, `work` | `/ready`, `/work` | Without `route`, check readiness once before sampling a different path. |
| `require-key` | Off | Require this top-level or dot-separated nested key in a JSON object. |
| `expect-status` | `200` | Comma-separated expected HTTP status codes (100–599). |
| `ready-retries` | `0` | Retry failed readiness probes up to N times (`ready-retry-delay-ms` default `250`). |
| `keep-alive` | Off | Reuse one TCP/TLS connection across sequential work samples. |
| `samples` | 20 GET/HEAD, 1 POST | Send 1–100 sequential requests. |
| `min-pct` | 95 | Require 1–100 percent success, in whole numbers. |
| `max-p95-ms` | Off | Positive whole milliseconds. |
| `https`, `ca-file` | Off, system trust | Enable verified TLS. Optionally provide a PEM CA bundle. |
| `method` | GET | HEAD checks status and headers without reading a response body. POST requires a JSON body. |
| `baseline-port`, `max-drop-pp` | Off, 0 | Compare with another port and allow a drop in percentage points. |

Use an ASCII path beginning with a single slash. URL-encode spaces and non-ASCII characters. Query strings are sent as written. Quote paths in the shell. Keep secrets out of URLs because command arguments, workflow files and server logs can expose them.

### Authorization and HTTPS

Set a CI secret to the complete Authorization header value, including its scheme. For the CLI, supply the variable name using `--auth-env API_AUTH`. For GitHub Actions, use `auth: 'true'`. A missing or empty variable stops the check before any request. Use only trusted code and an isolated test service with a limited test credential. Never send secrets to a contributor's unreviewed build.

```yaml
- uses: ppsudipta/HTTP-Release-Gate@v0.7.0
  env:
    HTTP_RELEASE_GATE_AUTHORIZATION: ${{ secrets.TEST_API_AUTH }}
  with:
    port: '8443'
    route: '/api/products?limit=5'
    require-key: products
    auth: 'true'
    https: 'true'
    ca-file: test-ca.pem
```

The certificate must cover IP address 127.0.0.1. Use a trusted CA file on the runner or omit `ca-file` for system trust. Verification errors block the check. The gate never follows redirects. Readiness is always a GET without credentials. Use `route` if only the protected endpoint is available.

### JSON POST

Only use a repeatable, side-effect-free endpoint such as a price preview. Set `HTTP_RELEASE_GATE_JSON` in the Action step environment and `method: POST` under `with`. The CLI lets you choose a variable name. The request has content type `application/json` and a 64 KiB body limit. POST sends one request unless you explicitly raise `samples`. One sample cannot estimate a latency distribution. Both POST and authorization are disabled for baseline comparisons and built-in scenarios.

```sh
export PREVIEW='{"quantity":2}'
http-release-gate --port 8443 --https --ca-file test-ca.pem \
  --route /price/preview --method POST --json-env PREVIEW \
  --auth-env API_AUTH --require-key total
```

## How the gate works

```sh
http-release-gate --port 8001 --ready /health --work /api/products \
  --require-key products --samples 50 --min-pct 98 --max-p95-ms 350 \
  --html build-42.html --format text
```

At least 49 of 50 requests must succeed and the 48th fastest request must complete within 350 ms. Measure a known-good build under comparable conditions before choosing limits.

1. When enabled, readiness requires HTTP 200. A failure skips work for that build.
2. Count each failed work request. An unexpected status (HTTP 200 is the default), transport failure, truncated or oversized bodies and failed JSON checks count as errors. Successful bodies must fit within 1 MiB, or 64 KiB with JSON validation.
3. Compare the exact success count against the configured minimum. Equality passes.
4. Measure every work attempt from connection setup through completion, including failures. For an expected status this includes reading the body and any JSON validation. With the default connection settings, unexpected responses stop at the headers. Exclude readiness. Sort durations and take rank `ceil(0.95 × count)`. Below 20 samples this is the maximum. Compare before rounding. Equality passes.

The default timeout is two seconds per blocking socket operation. Set a separate total job deadline. A small sequential sample can catch a regression but cannot establish long-term availability. See the [worked latency budget guide](latency-budget.md) for the effect of sample size and the limit boundary.

## Exit codes and reports

| Exit | Meaning | Next step |
| --- | --- | --- |
| 0 | All limits passed | Continue the pipeline |
| 1 | A check blocked the build | Hold promotion and inspect the explanation |
| 2 | Invalid configuration or report write failure | Correct the job and rerun |

The CLI prints text in a terminal and JSON when piped. Select `--format text`, `--format json`, `--format markdown` or [Prometheus](prometheus.md). Markdown prints a GitHub-flavored summary table for CI pull request comments, for one check or a `--config` suite. JSON includes ordered durations and one-based failure positions. Use `--html` with a new filename to create a standalone report. Reports omit URLs, authorization values and request and response bodies.

GitHub Actions adds a job summary and outputs `decision`, `success-pct`, `error-pct` and `p95-ms`. Numeric outputs are empty when readiness fails. A block fails the step.

## Compare your builds

Start a known-good build on port 8000 and a candidate on port 8001. Use the same safe, repeatable read-only routes on each. Here the products endpoint should return an object such as `{"products":[]}`.

```sh
http-release-gate --baseline-port 8000 --port 8001 \
  --ready /health --work /api/products --require-key products \
  --samples 20 --min-pct 95 --max-p95-ms 350 --max-drop-pp 0 --html compare-42.html
```

Both builds must pass the absolute check. The candidate must also stay within the allowed drop in **percentage points**. A drop from 100% to 95% fails at the default of 0 and passes at 5. Counts are compared before rounding. An unhealthy baseline blocks promotion. Both services are sampled in sequence, so changing conditions can influence the result. A small sample can catch a fault but cannot prove a statistically significant regression.

For a single service, leave out `--baseline-port` and `--max-drop-pp`. Write JSON for your pipeline with `--format json`. Reports include one-based request numbers and failure types without saving URLs, credentials or response bodies.

## Docker

```sh
docker build -t http-release-gate:local .
docker run --rm --network container:my-test-app http-release-gate:local --port 8001 \
  --ready /health --work /api/products --require-key products --max-p95-ms 350
```

Use the running application container’s name and internal port. The checker shares its network namespace. Starting the image without a target exits 2.

## Check multiple endpoints

Use a single YAML file for up to 20 GET routes on one loopback port. The [sample policy](../examples/gate.yml) checks products and the API version. From a checkout, start `python3 tools/ci_service.py` in one terminal. Run these commands in a second terminal.

```sh
pipx install http-release-gate
http-release-gate --config examples/gate.yml --format text --junit gate.xml
```

The CLI installation and Docker image include PyYAML. For the standalone archive, source checkout or Action, install `python3 -m pip install "PyYAML>=6.0.2,<7"` into the same Python environment for YAML support. Single checks still work with just the standard library.

```yaml
port: 18887
timeout-ms: 2000
endpoints:
  - route: /work
    require-key: products
    samples: 5
    min-pct: 100
    max-p95-ms: 500
  - route: /version
    require-key: version
    expect-json: '2'
    samples: 2
```

Every route is checked in order, even after a block. Each must meet its own thresholds. The output uses endpoint numbers in file order to avoid disclosing URLs or expected values. A failed policy exits 1. Invalid configuration exits 2 before sending traffic. Files must fit in 64 KiB. Duplicate keys, anchors, aliases, explicit tags and unknown options are rejected.

The top-level port and endpoints are required. Each endpoint needs a route. Optional `name` (non-sensitive label for reports) and `expect-status` (integer or list of status codes) are supported per endpoint. Defaults are 20 samples and 95% minimum success. Endpoint timeout overrides the file timeout. The optional p95 budget ranges from 1 to 3600000 ms. Suite mode supports `--https`, `--ca-file`, `--keep-alive`, `--html`, text, JSON, Markdown and JUnit. Use single-check mode for authenticated calls, POST, comparisons, readiness, and Prometheus.

### Values, timeouts and JUnit

```sh
http-release-gate --port 18887 --route /version --require-key version \
  --expect-json 2 --timeout-ms 1500 --junit version.xml
```

Use a JSON scalar after `--expect-json`. The value and type must match. A missing key returns `missing_key`, and a different value returns `value_mismatch`. In YAML put the JSON literal inside a string, such as `'true'`, `'null'`, `'2'` or `'"ready"'`. Use only non-sensitive test assertions. A bare NaN or infinity in a checked JSON response is invalid.

### Response shape drift

Record the JSON field names and types (never response values) from a known-good build, then block a candidate if a field is removed or changes type. New fields are allowed.

```sh
http-release-gate --port 8001 --route /api/products --samples 1 --save-shape shape.json
http-release-gate --port 8001 --route /api/products --check-shape shape.json --ignore-field items[].debug_note
```

Review `shape.json` before committing it, because field names themselves (such as dynamic IDs used as object keys) can be sensitive.

The socket timeout is 1–60000 milliseconds per blocking operation, including readiness, with a default of 2000. A timeout counts as a transport error. Set a separate CI job deadline. JUnit writes one test case per check and refuses to overwrite a file. Archive the XML even on failure.

### GitHub Actions with YAML

```yaml
- run: python3 -m pip install "PyYAML>=6.0.2,<7"
- uses: ppsudipta/HTTP-Release-Gate@v0.7.0
  with:
    config: examples/gate.yml
    junit: gate.xml
- uses: actions/upload-artifact@v7
  if: always()
  with:
    name: junit
    path: gate.xml
```

Start your app and check out the policy first. In suite mode the Action exports the overall `decision` and writes a per-route table to the job summary. Single checks also support `expect-json`, `timeout-ms` and `junit` inputs. The project's [own CI workflow](../.github/workflows/release-reliability-tests.yml) posts one updated comment on same-repository PRs in a separate job without a checkout. Forks receive job summaries only. Using the Action alone does not grant write permissions or post comments.

## Bounded concurrency and error budgets

Available from a checkout of main after v0.7.1. These options are for the Python CLI. From the repository root, run a repeatable local GET against a test service you control.

```sh
python3 -m http_release_gate --port 8001 --route /products --require-key products \
  --samples 100 --concurrency 4 --max-error-pct 1 --max-p95-ms 250 --max-p99-ms 500 --format text
```

Four workers share **100 total attempts**. Each attempt uses a fresh connection. The timer starts in the worker, so queue time is excluded. Results and one-based failure positions follow submission order. Keep the default of one worker to measure sequential behavior.

- Choose 1–8 workers, at most the sample count. Multiple workers require a single GET route on 127.0.0.1. Omit keep-alive, baseline comparison and shape files. The gate never retries failed work. Interrupting cancels queued work and waits for active requests to finish. Keep a separate CI job timeout.
- Use `--max-error-pct` instead of `--min-pct`. Acceptable limits span 0 to 99.99 with up to two decimal places. The gate compares exact counts before display rounding. At 1%, one failure in 100 passes but one in 20 blocks.
- `--max-p99-ms` accepts 1–3600000 whole milliseconds. Rank is `ceil(0.99 × N)` across all work attempts, including failures. Below 100 samples p99 is the slowest request. Equality passes. Every configured limit must pass.
- Both new limits apply to single checks only. Use text or JSON for detailed measurements. YAML suites and the composite Action do not expose these options yet.

This short check can reveal errors that appear when requests overlap. Capacity planning still calls for a sustained load test.
