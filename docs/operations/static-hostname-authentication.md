# Static hostname authentication: deployment and validation

Deployment requires database migration `0007`, applied by the existing startup
migration runner, and the Apps API static-hostname configuration and binding views.
Use a stable Launchpad instance ID across replicas. No broader cookie domain or
additional Keycloak callback registration is required. The handoff uses non-2xx
responses returned by [Traefik ForwardAuth](https://doc.traefik.io/traefik/reference/routing-configuration/http/middlewares/forwardauth/).

Run the regression checks with PostgreSQL through the existing Docker fixtures:

```bash
poetry run pytest tests/unit/test_hostnames.py tests/unit/test_auth_static_hostname.py tests/unit/test_auth_authorize_headers.py tests/unit/test_apps_api_client.py tests/unit/test_apps_service.py
poetry run pytest tests/integration/test_auth_alias_sessions.py tests/integration/test_auth_set_cookie.py
```

These checks cover the cross-domain cookie flow with a mocked Keycloak exchange,
grant replay and expiry, App binding changes, logout, and migration rollback.
After deploying, verify browser login, logout, and a hostname move through the
actual Traefik and Keycloak installation.

For the authentication flow and session rules, see the [architecture guide](../architecture/static-hostname-authentication.md).

## Monitor sign-in failures

During an upgrade or rollback, sign-ins that span two versions can fail because cookie names and handoff parameters changed.
Start a fresh sign-in from the application after the rollout completes.

Search Launchpad API logs for `login_failed`. Group events by `stage` and `reason` across replicas.

- For `missing_code`, `missing_state`, or `provider_error`, check the Keycloak redirect at the event time.
- For `missing_verifier` or `missing_nonce`, check cookie delivery, elapsed time, and browser policy.
- For `token_rejected`, compare `upstream_status` with Keycloak events. For `token_unavailable` or `tls_error`, check Keycloak connectivity.
- For `login_denied`, check pending login expiry, hostname binding, token validation, and permissions.
- For `legacy_redirect`, check whether all replicas run the same version.
- For `redemption_denied`, check grant expiry, replay, and hostname changes.

After a missing verifier, look for `login_retry stage=callback` and a new Keycloak sign-in.
A retry requires a valid pending static hostname login. Launchpad never reuses the original code.
Unauthenticated background requests and POSTs receive HTTP 401. They do not start a sign-in.

Compare `login_succeeded stage=callback` with `login_succeeded stage=handoff` for static hostname tests.
Cluster-domain sign-ins do not use the handoff.
Each API process emits an ERROR event named `login_failure_spike` after five failures within five minutes.
The process then resets its count. A restart also resets the count.
Route this event to the deployment's alert channel. For multiple replicas, also count `login_failed` across processes.
Never collect callback query values, cookies, or tokens in incident reports.
