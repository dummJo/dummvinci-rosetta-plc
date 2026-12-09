# Rosetta PLC and PLC Gateway integration guide

Revision 00. 2026-12-09. Research and development.

Use Rosetta to analyze MELSEC exports, build the `[VERIFY]` register, and
generate migration drafts. Use Gateway to read tags published by the PLC.
Compile and simulate program logic in the target vendor toolchain. Record
machine acceptance separately.
[IEC 61131-3 programming and acceptance guide](IEC-PROGRAMMING.md)

## 1. Install and run a demo

Run these commands from the repository root. Gateway requires Python 3.11
or later and uv. Rosetta 0.3 uses MCP SDK 1.x for its FastMCP server.
Keep the two virtual environments separate.

### Linux

```bash
uv venv --python 3.12 .venv-rosetta
uv pip install --python .venv-rosetta/bin/python -e .
uv sync --project gateway --locked
uv run --project gateway --locked plc-gateway --config gateway/config.demo.toml list
uv run --project gateway --locked plc-gateway --config gateway/config.demo.toml read siemens-demo running speed_rpm
```

### Windows PowerShell

```powershell
uv venv --python 3.12 .venv-rosetta
uv pip install --python .venv-rosetta/Scripts/python.exe -e .
uv sync --project gateway --locked
uv run --project gateway --locked plc-gateway --config gateway/config.demo.toml list
uv run --project gateway --locked plc-gateway --config gateway/config.demo.toml read siemens-demo running speed_rpm
```

The demo returns `simulated: true`, `running: true`, and `speed_rpm: 1450`.

## 2. Register and call the MCP servers

Add both entries to the client's `mcpServers` configuration. Use absolute
paths on the host that runs the servers. On Windows, use
`.venv-rosetta/Scripts/python.exe` and `gateway/.venv/Scripts/plc-gateway.exe`.

```json
{
  "mcpServers": {
    "dummvinci-rosetta-plc": {
      "command": "/abs/rosetta/.venv-rosetta/bin/python",
      "args": ["-m", "plc_mcp.server"]
    },
    "dummvinci-plc-gateway": {
      "command": "/abs/rosetta/gateway/.venv/bin/plc-gateway",
      "args": ["--config", "/abs/rosetta/gateway/config.demo.toml", "mcp"]
    }
  }
}
```

Reload MCP. Confirm that Rosetta exposes `plc_parse_melsec`,
`plc_flag_semantics`, and `plc_build_engineering_project`, and that Gateway
exposes `plc_list_controllers` and `plc_read_tags`. Use the demo
configuration for the first call.

- To test Rosetta, call `plc_parse_melsec` with
  `{"params":{"program_id":"demo","source":"0 LD X0\n1 OUT Y0\n2 END"}}`.
  Pass the same `params.program_id` to `plc_flag_semantics`,
  `plc_device_xref`, and `plc_generate_report`. Resolve blockers during
  engineering review before taking a draft to the IDE.
  [H11 safety policy](../../SAFETY.md)
- To test Gateway, call `plc_list_controllers` with `{}`, then call
  `plc_read_tags` with
  `{"request":{"controller":"abb-demo","tags":["pressure_bar"]}}`.
  Expect `3.25` and `simulated: true`.

Rosetta can read files on the MCP host. The explicit file-path argument
differs in the [Rosetta installer and runtime patch](https://github.com/dummJo/dummvinci-rosetta-plc/pull/5).
The inline demo works without a local file.

## 3. Configure REST for the bench

Start the demo from the repository root. Use the
[OpenAPI reference](http://127.0.0.1:3000/docs) on Windows or Linux.

```bash
uv run --project gateway --locked plc-gateway --config gateway/config.demo.toml api
```

| Endpoint | Behavior |
| --- | --- |
| `GET /health` | Reports Gateway process status. Check the controller by reading a tag. |
| `GET /v1/controllers` | Returns controller IDs and registered aliases. |
| `POST /v1/read` | Reads up to 32 aliases from one controller. Example body `{"controller":"abb-demo","tags":["pressure_bar"]}`. |

Copy [config.example.toml](../config.example.toml) to
`gateway/config.local.toml`. Keep the bench controller, then replace the
example address, route, and aliases with the approved project mapping.
Set `PLC_GATEWAY_API_TOKEN` in the process environment for REST access
to a physical target. Send a Bearer token on `/v1/` requests. If clients
connect from other hosts, use HTTPS and restrict access to the assigned
clients.

```bash
uv run --project gateway --locked plc-gateway --config gateway/config.local.toml list
uv run --project gateway --locked plc-gateway --config gateway/config.local.toml read CONTROLLER_ID TAG_ALIAS
```

Use an alias from `list`. HTTP `401` indicates an authentication issue,
`404` an unknown controller or alias, `422` an invalid request, `429`
a read already in progress, and `502` a session or read failure. HTTP
`200` can include errors for individual tags. Check `tags[].status`,
`tags[].error`, and any data-validity flag published by the PLC.

`completed_at` records request completion in UTC. OPC UA can also supply
`source_timestamp`. If the application requires all tags to come from a
single scan, define how the PLC publishes a consistent snapshot and
verify it on the bench.

## 4. Map tags and test each adapter

| Interface | Record | Minimum bench check |
| --- | --- | --- |
| Siemens S7 TCP | CPU and firmware, rack and slot, data block number, byte and bit offset, and type. Confirm the project allows absolute addressing. | Read a BOOL and a numeric tag. Compare against a TIA Portal watch table and try an unavailable address. |
| Siemens or ABB OPC UA | Endpoint, security settings, node ID, type, and read access. Use published symbolic tags for optimized Siemens data blocks where supported. | Compare value and quality. Check the source timestamp when available and try an unknown node ID. |
| ABB AC500 Modbus TCP | Unit ID, register table, zero-based PDU offset, type, signedness, word order, and scaling. | Compare two typed values against the watch list and register map. Try an unmapped register. |
| ABB AC500 and drive | AC500 V3, PS5605-Drives, `ABB_Drives_AC500` library version, drive model and firmware, adapter, Classic or Enhanced profile, and buffer mapping. | Compare the status word and actual values against Drive Composer or the watch list. Check `rx_valid` when the link drops and recovers. |
| Rockwell Logix CIP | CPU and firmware, IP address and slot or CIP route, tag scope, type, and read access. | Read BOOL and DINT tags in controller and program scope. Try an unavailable tag and verify session recovery. |

For ABB drive telemetry, follow the
[DrvModbusTcp example](../examples/abb_ac500_vsd/README.md). Use the manual
for the installed CPU, drive, and adapter.
[ABB Drive Library](https://en.help.plc.abb.com/library_acs_dcs_drives.html) ·
[Rockwell Logix 5000 Data Access](https://literature.rockwellautomation.com/idc/groups/literature/documents/pm/1756-pm020_-en-p.pdf)

## 5. Record acceptance evidence

Keep bench results with the project engineering records. Record one row
per scenario and link the evidence from the project's access-controlled
location.

| Test ID | CPU and firmware | IDE and project revision | Adapter and profile | Alias and type | Expected | Actual | Result | Evidence and reviewer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BENCH-01 | Record | Record | Record | Record | Record | Record | Deferred | Record |

For migration, include the source export revision, Rosetta draft,
`[VERIFY]` register, vendor compile results, and applicable FAT and cold
I/O checkout records. For optimization, retain the baseline and run the
same scenarios before and after the change. Measure the agreed target,
such as maximum scan time, and check output sequence, timers, and restart
behavior. Record simulator and hardware results separately.

```bash
bash scripts/verify.sh
uv run --project gateway --locked pytest -q gateway/tests
```

[Protocol evidence and open hardware checks](RND.md)
