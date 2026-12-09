# DummVinci Rosetta PLC

Rosetta 0.3.0 generates draft PLC source from typed routine specifications and
analyzes MELSEC exports for migration. PLC Gateway 0.2.0 reads live controller
tags for HMI and SCADA. Both provide a command-line interface and a Model
Context Protocol (MCP) server. The project is under development and uses the
[MIT license](LICENSE).

## Supported workflows

| Workflow | Output | Target verification |
| --- | --- | --- |
| Siemens SIMATIC | An SCL function block for TIA Portal. | Generate the block, call an instance from the appropriate organization block, and compile. |
| ABB AC500 V3 | An IEC Structured Text (ST) function block for Automation Builder. | Add the program organization unit (POU), schedule its call, map I/O, and build. |
| Allen-Bradley / Rockwell Logix | An ST routine body and a typed tag inventory for Studio 5000. | Create tags in the intended scope, add the routine, and run Verify. |
| Routine conversion between Siemens, ABB, and Rockwell | A bounded ST/SCL routine body with typed `BOOL` and `DINT` assignments, Boolean operators, and comparisons. | Compare the original and generated routines under the same inputs and startup conditions. |
| Mitsubishi MELSEC migration | Device cross-references, a `[VERIFY]` register, draft ABB ST and PLCopen XML, and a Siemens SCL skeleton. | Review semantics and compile the draft in the target vendor IDE. |
| PLC communications | Read-only tag access over S7 TCP, OPC UA, Modbus TCP, and Logix CIP through REST, CLI, or MCP. | Check addressing, permissions, firmware, types, scaling, and reference values. |
| HMI and SCADA | A read-only web HMI, a CSV binding inventory, active Boolean alarm states, and a REST read API. | Verify tag bindings on the bench. Build native projects in WinCC, ABB Panel Builder 600, or FactoryTalk View. |

Portable conversion accepts a selected routine body and tag declarations.
Migration of binary projects, LD, FBD, SFC, timers, retained state, vendor
communication blocks, or task scheduling requires a separate engineering
workflow. Configure historians, alarm acknowledgment, and operator control in
the target SCADA or HMI toolchain.

## Run the demo

From the repository root, generate the PLC drafts and start the HMI with
synthetic values.

```bash
uv venv --python 3.12 .venv-rosetta
uv pip install --python .venv-rosetta/bin/python -e .
mkdir -p build
.venv-rosetta/bin/rosetta-engineering samples/engineering/pump_status.json --output build/pump
uv sync --project gateway --locked
uv run --project gateway --locked plc-gateway --config samples/engineering/gateway.demo.toml api --hmi build/pump/hmi.json
```

On Windows PowerShell, create `build` with
`New-Item -ItemType Directory -Force build`. Use
`.venv-rosetta/Scripts/python.exe` and
`.venv-rosetta/Scripts/rosetta-engineering.exe`.

Open the [HMI](http://127.0.0.1:3000/hmi) or the
[OpenAPI reference](http://127.0.0.1:3000/docs). The build writes three PLC
drafts, `tags.csv`, `hmi.json`, and `hmi-bindings.csv` into the new output
directory.

## MCP tools

| Task | Server and call |
| --- | --- |
| Generate portable PLC drafts and HMI bindings | Rosetta, `plc_build_engineering_project` with the `project` input. |
| Analyze a MELSEC export | Rosetta, `plc_parse_melsec`, followed by `plc_flag_semantics`, `plc_device_xref`, and `plc_generate_report`. |
| Read runtime tags | Gateway, `plc_list_controllers` and then `plc_read_tags` with `{"request":{"controller":"abb-demo","tags":["pressure_bar"]}}`. |

Use the [engineering automation playbook](docs/ENGINEERING-AUTOMATION.md) for
the input format, supported statements, and vendor IDE steps. The
[integration guide](gateway/docs/ENGINEERING.md) covers setup for both MCP
servers. See the [IEC 61131-3 guide](gateway/docs/IEC-PROGRAMMING.md) for project
structure and acceptance testing, and the
[ABB drive example](gateway/examples/abb_ac500_vsd/README.md) for AC500
telemetry.

## Review and acceptance

1. Record the source revision, I/O list, CPU, firmware, IDE, and library versions.
2. Trace tags to source addresses, types, units, scaling, and reference
   values. Enter unresolved assumptions in the `[VERIFY]` register.
3. Compile in the vendor IDE. Compare behavior with the baseline under
   normal operation, faults, startup, and recovery. Measure scan time
   before and after changes when performance is a project requirement.
4. Record simulator and bench results separately. Capture the factory
   acceptance test (FAT), site acceptance test (SAT), and cold I/O checkout
   required by the project. Follow the [safety policy](SAFETY.md) for H11
   findings and safety functions.

```bash
bash scripts/verify.sh
uv run --project gateway --locked pytest -q gateway/tests
```

The suites cover portable routine conversion, MCP, REST, HMI configuration,
local S7/Modbus/OPC UA servers, and a mocked Logix driver. Vendor IDE
compilation and physical controller tests remain open for the examples.
See the [MELSEC migration reference](docs/MELSEC-MIGRATION.md) and
[feature evidence](feature_list.json) for the scope of each test result.
