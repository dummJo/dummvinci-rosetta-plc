# DummVinci Rosetta PLC

Use the [README](README.md) for supported workflows and the
[engineering automation playbook](docs/ENGINEERING-AUTOMATION.md) for the
AI input and output contract. Follow the [Rosetta instructions](CLAUDE.md)
and [Gateway instructions](gateway/AGENTS.md) for changes to either package.

- Write user-facing documentation and engineering records in plain English.
  Use IEC 61131-3 and vendor terminology consistently, state units explicitly,
  and write dates as `YYYY-MM-DD`.
- Choose the Rosetta tool that matches the source. For a portable routine, use
  schema version 1 and declare the tag types. Record unsupported constructs
  and retain the links to source requirements.
- Keep examples and synthetic test fixtures in the repository. Use
  operator-managed configuration and reviewed aliases for physical targets.
- Record source generation, vendor IDE compilation, simulation, and bench
  validation separately. Gateway simulation covers telemetry and display
  behavior.
- For Rust changes, run `cargo fmt --all -- --check`, `cargo test --locked`,
  and the [artifact parity check](docs/RUST-ENGINEERING.md#verify-parity).
- Before handover, run `bash scripts/verify.sh` and
  `uv run --project gateway --locked pytest -q gateway/tests`.
