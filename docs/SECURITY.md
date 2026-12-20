# Security and data handling

The deployment binds the UI and API to loopback and keeps PostgreSQL and Redis on the Compose network. Publish the UI through an HTTPS reverse proxy that supports Streamlit WebSockets. Keep the API on a private interface unless it is deliberately exposed. Supply per-environment signing keys and database credentials. Use a dedicated deployment host and restrict administrative and database access.

The default stack uses exact vector retrieval over embeddings stored in SQL. If you supply a separate Chroma server, isolate it on a private network and verify the installed version and advisory status before deployment. The bundled Chroma image was removed from Compose because its version falls within a critical advisory. [Chroma advisory](https://github.com/advisories/GHSA-f4j7-r4q5-qw2c)

Workspace membership is checked server-side. Keyword retrieval uses an authorized SQL snapshot. Vector results are resolved against the same snapshot, and citations are checked against authorized transcript segments. The [synthetic security report](../evaluation/reports/security_results.json) records the tested cases and their scope.

Use the default local transcription and excerpt mode for meetings that should stay within the deployment. Enabling Mistral or Sarvam sends the applicable transcript excerpts or audio to that provider. Document retention, backup expiry, provider permissions and access controls before onboarding users. Back up PostgreSQL and the uploads volume together and test restoration. A queued deletion hides the meeting immediately, and worker cleanup removes live source files and indexed records. Backup and provider copies follow their own retention policies.

Uploads are checked for supported types and size. FFmpeg uses a constrained input configuration and bounded decoding time and duration. Run the worker with restricted privileges and keep FFmpeg patched. Treat meeting text as untrusted data. Exact quote verification does not establish semantic faithfulness or live prompt injection resistance.

Run the regression and audit tools on each release candidate.

```bash
python -m pytest tests/test_security.py
bandit -r meetintel -ll
pip-audit -r requirements-platform.txt
```
