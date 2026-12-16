<!-- apolo-agent-harness:start -->
## Shared Apolo agent harness

Before working in this repository, read `../apolo-agent-harness/instructions/AGENTS.md` relative to this
file's directory and follow its relevant guidance. This is an explicit read
instruction, not an automatic Markdown import. Keep repository-specific rules
outside this managed section; they refine the shared defaults.
If the shared file is unavailable or unreadable, report that limitation and use
the available repository instructions; do not claim the harness was loaded.
<!-- apolo-agent-harness:end -->

## Launchpad rollouts

- For each rollout, publish a versioned release from successful `master` CI. Reuse an existing release if it contains the requested changes.
- Follow the changelog procedure in [README.md](README.md) before tagging. Verify the release commit, image digests, and App catalog version.
- Upgrade each authorized instance through Apolo using the exact template version. Preserve its inputs and record its current revision for recovery.
- Before a database or Keycloak upgrade, follow the [backup and restore procedure](docs/operations/database-backup-and-restore.md).
- Upgrade production only after Dev passes all verification steps below for the same release. Stop if evidence is missing.
- Verify the installed template version, running image digests, App health, sign-in flow, and authentication logs. Report any verification gaps.
- Treat direct Kubernetes and Argo CD image overrides as temporary. Report them and replace them through the versioned App workflow.
