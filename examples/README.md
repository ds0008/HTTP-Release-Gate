# CI and Kubernetes examples

For GitHub Actions, copy [this complete workflow](github-actions.yml). To reproduce a latency failure locally, try the [Node.js example](node/README.md).

For GitLab and Jenkins, download the [standalone Python app](https://github.com/ppsudipta/HTTP-Release-Gate/releases/tag/v0.7.0) and verify it against SHA256SUMS. Place it at the workspace root. Start your candidate **in the same runner network namespace** and wait for startup before invoking the gate. Adapt the port, safe GET routes and limits to your service. Both examples block promotion on a failed check and retain the HTML and JSON reports.

- **GitLab** — Merge the [job](gitlab-ci.yml) into a pipeline with a test stage. Supply a project-specific `before_script` that starts your service. A separate service container usually cannot be reached on loopback.
- **Jenkins** — Add the [stage](Jenkinsfile) after startup on the same Unix agent with Python 3.10+.
- **Docker** — See the [container instructions](../docs/usage.md#docker).

## Check a Kubernetes deployment

Use an existing disposable test namespace and explicit context. The wrapper needs kubectl and access to observe the deployment, select its pods and port-forward. It never applies a manifest or changes a deployment.

```sh
python3 examples/check_deployment.py --context kind-demo --namespace demo \
  --deployment shop --container-port 8080 --ready /health --work /api/products \
  --require-key products --max-p95-ms 350
```

The script waits for rollout status, opens an ephemeral loopback port to one selected pod, runs the check and closes the tunnel. Diagnostics go to stderr and the check report goes to stdout. Exit 2 also covers setup or timeout failures. Set a job timeout of at least three minutes.

A passing result covers one pod. It does not test the Ingress, load balancer, TLS termination, traffic distribution or every replica. For a busy deployment, coordinate rollouts so a second revision cannot replace the candidate between checks. Use only safe GET routes.

Run `python3 -m unittest discover -s tests -v` from the root to exercise the wrapper with a simulated kubectl command and real local HTTP requests.

## Verify the Kubernetes integration

Open an [HTTP Release Gate workflow run](https://github.com/ppsudipta/HTTP-Release-Gate/actions/workflows/release-reliability-tests.yml) on main. The `kubernetes-gate` job runs the wrapper against a [one-pod deployment](../tests/kind/deployment.yaml) in an ephemeral kind cluster. The product API binds only to loopback in that pod. Each route has the same 250 ms p95 ceiling and requires the `products` JSON key.

| Request path | Expected valid responses | Expected decision |
| --- | --- | --- |
| `/work` | 20/20 | Pass |
| `/slow` | 20/20 | Block on latency |
| `/login` | 0/20 | Block on invalid JSON |

The [test harness](../tests/kind/verify.py) checks readiness, response counts, the reason for a block and the process exit code. The GitHub job summary shows measured p95 values. Its `kubernetes-gate` artifact holds the individual reports. The workflow creates its own fixture and cluster. You only need the wrapper to check an existing deployment.
