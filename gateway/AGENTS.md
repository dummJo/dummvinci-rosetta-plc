# DummVinci PLC Gateway

Use the [README](README.md) and [R&D record](docs/RND.md) for the runtime scope.
Use demo configuration or synthetic fixtures in automated tests. Record
source and logic verification through Rosetta and the vendor IDE.

## Roles

- The coordinator records the baseline, sets the data scope and acceptance
  criteria, assigns work, and decides what to integrate. Identify the
  baseline by commit or package checksum.
- The scanner reads source, example configuration, and test results. Report
  the file path, reproduction steps, and impact of each issue.
- The editor makes one defined change in a separate checkout. Use one
  worktree per editor and the same Git baseline.
- The verifier reruns checks against the patch or package and records
  results, including relevant failure cases.

DummVinci uses Orca to coordinate the pilot and Desktop Commander for
authorized file and process access. Record adapter readiness, authentication,
quota, dispatch, and test results separately. Start with one synthetic task
and one worker per provider within the pilot budget.

## Task handoff

Before dispatch, record the baseline, provider, role, objective, files
owned by the worker, permitted data, acceptance tests, and result format.
Record the dispatch ID and final status when available. Assign each file
to one editor. Deliver the diff or findings, command results, untested
conditions, and runtime versions.

Use local protocol servers or mocked adapters in automated tests. Run
physical PLC checks as a separate bench activity with the applicable lab
approval and configuration. Keep credentials, site configuration, and
customer tag lists in operator-managed storage. Before release, run
`uv run --locked pytest -q` from the source package and verify the wheel's
license metadata.
