# Security review

## Deployment gate

Keep the Chroma service private. The Python Chroma server releases covered by the
[critical advisory](https://github.com/advisories/GHSA-f4j7-r4q5-qw2c) include
1.5.3 and 1.5.9. The [upstream issue](https://github.com/chroma-core/chroma/issues/7909)
also records cross-tenant authorization findings. The Compose image has not been
scanned or started here because the Docker daemon was unavailable. Verify the
actual image and use a patched or independently reviewed build before public
deployment. Network isolation limits exposure; it does not patch the service.

The platform sends fixed collection settings and explicit vectors through its
HTTP adapter. Never expose Chroma, Redis or PostgreSQL to the public internet.
Use TLS at the edge, rotate development secrets, restrict service identities and
back up encrypted data. Production threat modeling, retention and restore tests
remain necessary.

## Scans and scope

* [Runtime dependency resolution](../evaluation/reports/pip_audit.json): pip-audit
  reported no known vulnerabilities in the 116 dependencies it resolved for
  requirements-platform.txt at the time of the run. This is not a locked image
  scan and does not cover OS packages or the Chroma image.
  The [optional tracing resolution](../evaluation/reports/pip_audit_otel.json)
  also reported no known vulnerabilities across 124 resolved dependencies.
* [Evaluation environment scan](../evaluation/reports/pip_audit_evaluation.json):
  the separate full Chroma environment reported four distinct Chroma advisories
  and four orjson advisories; one Chroma ID appeared twice. The scanner listed
  no fixes. These packages and versions were from that evaluation resolution,
  not the runtime resolution. Review each advisory before changing dependencies.
* [Bandit](../evaluation/reports/bandit.json) reported five low severity findings
  and no medium or high findings. Two token_type values are protocol labels;
  two caught cache errors intentionally fall back to authorized search; the
  remaining pseudorandom delay is jitter, not a secret. These are reviewed
  findings, not proof of absence of vulnerabilities.
* The [security fixture](../evaluation/reports/security_results.json) passed
  16 of 16 cross-tenant attempts in extractive mode. The pytest security suite
  separately checks authorization, stale membership, upload validation,
  token handling and private conversations. No live model was attacked.
  Prompt injection resistance and semantic faithfulness remain unmeasured.
* CI configures Gitleaks. Local Gitleaks and the Docker build were not run.

## Boundaries

JWTs are signed with a required random secret and checked for issuer, audience
and expiry. The API checks current workspace membership and role for each
operation. Retrieval is restricted to current authorized SQL evidence; cache
entries contain ranked IDs that are rehydrated against that evidence. The
model cannot select a workspace or invoke arbitrary tools. Provider quotes
must match authorized source text exactly.

Uploads use generated paths, a size limit and signature checks. File signatures
do not replace malware scanning or a sandboxed media decoder. Limits and rate
windows protect the API, but a distributed deployment also needs edge limits,
worker resource limits and monitoring. Redis rate limiting fails closed when
configured and unavailable. Rate windows in local mode are per process.

An integration smoke check exposed existing provider credentials in a dependency
configuration traceback. Rotate the affected credentials. The runtime no longer
imports the Chroma Python client or its dotenv settings. No credential values
are included in the reports.

## Reproduce

~~~bash
python -m bandit -r meetintel -f json -o evaluation/reports/bandit.json
python -m pip_audit -r requirements-platform.txt --progress-spinner off --format json
python -m evaluation.security
python -m pytest tests/test_security.py
~~~

Bandit exits nonzero for low findings. Run dependency scanning again on the
actual deployment image and its OS packages. Findings and available fixes change
over time.
