import os
import subprocess
import textwrap
import unittest
from pathlib import Path


WORKFLOW = Path(__file__).resolve().parents[1] / "workflows/check-master-ci.yml"


class CheckMasterCITests(unittest.TestCase):
    def execute(self, **environment: str) -> subprocess.CompletedProcess[str]:
        script = textwrap.dedent(WORKFLOW.read_text().split("        run: |\n", 1)[1])
        mock = """
            gh() {
              local event="${10}"
              case "$*" in
                "run list --workflow ci.yaml --branch master --commit abc --event $event --limit 1 --json databaseId --jq length")
                  if [ "$event" = "$FAIL_EVENT" ]; then return 42; fi
                  if [ "$event" = "$EXISTING_EVENT" ]; then echo 1; else echo 0; fi ;;
                "api repos/owner/repo/git/ref/heads/master --jq .object.sha")
                  echo "$TIP"; return "${TIP_ERROR:-0}" ;;
                "workflow run ci.yaml --ref master") echo dispatched ;;
                *) return 99 ;;
              esac
            }
        """
        return subprocess.run(
            ["bash", "-e", "-c", textwrap.dedent(mock) + script],
            env={
                "PATH": os.environ["PATH"],
                "GH_REPO": "owner/repo",
                "GITHUB_SHA": "abc",
                "TIP": "abc",
                **environment,
            },
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_missing_build_dispatches_once(self) -> None:
        result = self.execute(EXISTING_EVENT="pull_request")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "dispatched\n")

    def test_existing_build_or_moved_branch_skips_dispatch(self) -> None:
        for environment in (
            {"EXISTING_EVENT": "push"},
            {"EXISTING_EVENT": "workflow_dispatch"},
            {"TIP": "def"},
        ):
            with self.subTest(environment=environment):
                result = self.execute(**environment)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "")

    def test_lookup_failure_stops_dispatch(self) -> None:
        for environment in ({"FAIL_EVENT": "workflow_dispatch"}, {"TIP_ERROR": "42"}):
            with self.subTest(environment=environment):
                result = self.execute(**environment)
                self.assertEqual(result.returncode, 42)
                self.assertEqual(result.stdout, "")
