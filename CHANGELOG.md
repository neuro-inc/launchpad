[comment]: # (Add changes to CHANGELOG.D and build this file with Towncrier.)

[comment]: # (towncrier release notes start)

# Apolo Launchpad 26.12.1 (2026-12-16)

## Bugfixes

- Launchpad isolates concurrent sign-ins and reports repeated authentication failures.

# Apolo Launchpad 26.11.1 (2026-11-30)

## Features

- Upgrade bundled Keycloak to the official Quay image for 26.8.2-3 to remediate Java4Shell (CVE-2026-114938). Remove the default Keycloak bootstrap password, restore TLS certificate verification for upstream calls, and require expiration on RS256 Keycloak tokens. Use one PostgreSQL instance with separate databases and login roles on new installations, with retryable initialization. Existing installations keep their database layout on upgrade. ([#707](https://github.com/neuro-inc/launchpad/pull/707))

## Misc

- [#707](https://github.com/neuro-inc/launchpad/pull/707)
