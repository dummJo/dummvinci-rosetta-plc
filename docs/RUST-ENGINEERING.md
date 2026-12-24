# Native Rust engineering runtime

The Rust binary runs the schema 1 portable routine compiler and the offline
engineering MCP server. It generates ABB ST, Siemens SCL, Rockwell Logix ST,
a tag inventory, and optional HMI artifacts. Build with Rust 1.88 or later.

```bash
cargo build --release --locked
target/release/rosetta-engineering build samples/engineering/pump_status.json --output pump-draft
```

The output directory must be new. On Windows, the executable is
`target/release/rosetta-engineering.exe`. Omit `--output` to write a JSON
object of file names and contents to stdout. For a single vendor, use
`--target siemens`, `--target abb`, or `--target rockwell`. Repeat the
option to select more than one target. Use `--no-hmi` to omit display
artifacts from the result.

## Register the MCP server

```json
{
  "mcpServers": {
    "dummvinci-rosetta-engineering": {
      "command": "/absolute/path/to/target/release/rosetta-engineering",
      "args": ["mcp"]
    }
  }
}
```

Call `plc_build_engineering_project` with the same `project` object used by
the Python MCP tool. The [sample specification](../samples/engineering/pump_status.json)
shows the input. Run `target/release/rosetta-engineering schema` to inspect the JSON Schema
advertised to the client.

For a smaller MCP response, set
`options: {"targets":["siemens"],"include_hmi":false}`. File contents appear
in `structuredContent`, and the text response lists their names. The
server prefixes requested progress notifications with `DummVinci™`.
[Artifact attribution](ENGINEERING-AUTOMATION.md#progress-and-artifact-attribution) describes the file formats. Set
`text_artifacts: true` if the client only consumes text content. Validation
errors carry a code and message, plus a source line for routine errors.
Target selection affects output only. The engine still validates the
complete specification and applies the H11 safety checks.

## Runtime boundaries

| Workflow | Runtime |
| --- | --- |
| Portable routine compilation and HMI artifact generation | Native Rust CLI or engineering MCP server. The binary requires no Python process. |
| MELSEC import, migration diagnostics, and legacy draft emission | Existing Python `plc_mcp.server` MCP server. |
| Live S7, Modbus TCP, OPC UA, or Logix CIP reads and the web HMI | Existing PLC Gateway runtime. |

The two engineering results use the same file names and schema. The
[automation playbook](ENGINEERING-AUTOMATION.md) still defines the portable
language subset and vendor IDE steps. Native output is a draft. Vendor IDE
compilation and bench acceptance remain part of the engineering workflow.

## Verify parity

From the repository root with the Python reference dependencies installed:

```bash
cargo test --locked
cargo build --release --locked
PYTHONPATH=src python3 scripts/check-rust-parity.py target/release/rosetta-engineering
```

The parity check compares generated files for all three input dialects,
checks invalid and H11 cases, and exercises the Rust MCP server over stdio.
Add `--benchmark 20` to compare fresh process startup and full sample
builds on the same host. The benchmark does not measure vendor compile time,
PLC scans, network latency, or steady-state MCP throughput.

On 2026-12-09, a Linux run measured median fresh-process build times of
3.33 ms for the Rust release binary and 156.00 ms for the Python CLI.
Each run processed the same pump specification and wrote all six files
to a new directory. The harness alternated the runtimes for 20 runs each.
