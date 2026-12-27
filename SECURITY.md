# Security policy

## Report privately

[Report a vulnerability to the maintainers](https://github.com/ppsudipta/HTTP-Release-Gate/security/advisories/new). Please keep sensitive details out of public issues and pull requests.

Include the affected version or commit, installation method, expected and observed behavior, impact and a minimal reproduction using a local fixture. Remove tokens, private URLs, real payloads and identifying logs. If a credential was exposed, revoke it immediately at the issuer.

Fixes target the latest release line. Include the exact tag when reporting an older package or container. Maintainers will assess impact privately and coordinate a fix and disclosure with the reporter.

## Running checks safely

- Treat the service under test, its configuration and its build scripts as code you need to trust. Loopback does not make an unreviewed application safe to receive secrets.
- Run fork tests on disposable runners without production credentials. Review every new commit before approving its workflow, especially changes to workflows, composite actions, build scripts and dependencies.
- Use synthetic data and short-lived test credentials. Review field names in shape files and labels in reports before sharing artifacts.
- For sensitive pipelines, pin the Action to a reviewed full commit SHA. Verify distribution checksums against the release you selected.

## Release review

Check the source revision, tests and artifact checksums before publication. Keep publishing credentials in their designated environments. Protect changes to those workflows and rotate credentials at the issuer if compromise is suspected.
