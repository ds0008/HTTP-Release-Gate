# HTTP Release Gate

**Stop a release when your API returns the wrong data or responds too slowly.** Run a check on your CI runner before deployment. Get a pass or block decision, the error rate and p95 latency.

![Two CI runs with 20 valid HTTP 200 responses each. The second exceeds the 250 ms p95 limit and is blocked.](https://github.com/ppsudipta/HTTP-Release-Gate/releases/download/v0.6.0/latency.gif)

## GitHub Actions

Start your API on the same Linux runner with Python 3.10+ and Bash. A port and one route are enough.

```yaml
- uses: ppsudipta/HTTP-Release-Gate@v0.6.0
  with:
    port: '8001'
    route: '/products.json?limit=5'
```

**Upgrading after the repository rename?** Update the `uses:` line to match the one above. Your inputs can stay the same.

By default, at least 19 of 20 requests must return HTTP 200 with a complete, bounded response. Add `require-key: products` to catch an HTML login page and `max-p95-ms: '250'` to catch the slowdown shown above. A block fails the step. Make deployment depend on success.

**[Copy a complete workflow](https://github.com/ppsudipta/HTTP-Release-Gate/blob/main/examples/github-actions.yml)** into `.github/workflows/api-check.yml`. It starts a sample JSON service and checks it. Run it from Actions or open a pull request.

## Try it locally

Install [HTTP Release Gate from PyPI](https://pypi.org/project/http-release-gate/) with [pipx](https://pipx.pypa.io/) and Python 3.10 or newer. These two checks start their own local service.

```sh
pipx install http-release-gate
http-release-gate --demo healthy --format text
http-release-gate --demo login --format text --html login.html
```

The first check passes. The second blocks an HTTP 200 login page and exits with code 1 because the API promised JSON. Open `login.html` to inspect the failed requests. Use a fresh filename each time.

To check your own service on 127.0.0.1, change the port, route and expected JSON key.

```sh
http-release-gate --port 8001 --route '/products?limit=5' --require-key products
```

For a standalone download, get [release-check.pyz](https://github.com/ppsudipta/HTTP-Release-Gate/releases/download/v0.6.0/release-check.pyz) and run `python3 release-check.pyz --demo healthy`. The [GitHub release](https://github.com/ppsudipta/HTTP-Release-Gate/releases/tag/v0.6.0) includes the wheel and checksums.

## Choose your next check

- [Check multiple endpoints with YAML, assert JSON values and export JUnit](https://github.com/ppsudipta/HTTP-Release-Gate/blob/main/docs/usage.md#check-multiple-endpoints)
- [Check a Laravel API](https://github.com/ppsudipta/HTTP-Release-Gate/tree/main/examples/laravel)

- [Use a private API, verified HTTPS or a JSON POST](https://github.com/ppsudipta/HTTP-Release-Gate/blob/main/docs/usage.md#requests)
- [Set limits, read exit codes or compare two builds](https://github.com/ppsudipta/HTTP-Release-Gate/blob/main/docs/usage.md)
- [Calculate a p95 latency budget with synthetic samples](docs/latency-budget.md)
- [Reproduce a slow HTTP 200 with Node.js](https://github.com/ppsudipta/HTTP-Release-Gate/tree/main/examples/node)
- [Check a Kubernetes pod or use GitLab and Jenkins](https://github.com/ppsudipta/HTTP-Release-Gate/blob/main/examples/README.md) · [Docker](https://github.com/ppsudipta/HTTP-Release-Gate/blob/main/docs/usage.md#docker) · [Prometheus and Grafana](https://github.com/ppsudipta/HTTP-Release-Gate/blob/main/docs/prometheus.md)

The gate samples a local service. Your pipeline handles deployment and rollback. Use a separate load test for capacity planning.

## Contribute

[Pick a first issue](https://github.com/ppsudipta/HTTP-Release-Gate/issues?q=is%3Aissue%20is%3Aopen%20label%3A%22good%20first%20issue%22) or [help with an integration](https://github.com/ppsudipta/HTTP-Release-Gate/issues?q=is%3Aissue%20is%3Aopen%20label%3A%22help%20wanted%22). Comment on the issue before starting. The [contributing guide](https://github.com/ppsudipta/HTTP-Release-Gate/blob/main/CONTRIBUTING.md) shows how to run the tests locally.

If HTTP Release Gate helped you catch a regression, consider giving [the project a star on GitHub](https://github.com/ppsudipta/HTTP-Release-Gate).

[![CI](https://github.com/ppsudipta/HTTP-Release-Gate/actions/workflows/release-reliability-tests.yml/badge.svg?branch=main)](https://github.com/ppsudipta/HTTP-Release-Gate/actions/workflows/release-reliability-tests.yml) · [GitHub Marketplace](https://github.com/marketplace/actions/http-release-gate-by-sudipta) · [MIT license](https://github.com/ppsudipta/HTTP-Release-Gate/blob/main/LICENSE)
