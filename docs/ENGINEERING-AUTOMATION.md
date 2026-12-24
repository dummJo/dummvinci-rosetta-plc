# PLC, HMI, and SCADA automation playbook

Revision 01. Research and development.

## Required inputs

| Input | Source | Use |
| --- | --- | --- |
| Standard process routine and tag declarations | Text export, control narrative, and I/O list | Generate or convert the routine body. |
| CPU, firmware, IDE, and library versions | Project design basis | Resolve types, scope, task scheduling, and acceptance requirements. |
| Controller ID, runtime aliases, and project tags | Gateway configuration and register map | Bind the HMI or SCADA application to live values. |
| Startup, recovery, expected results, and scan limits | Control specification and bench record | Compare the baseline with the proposed version. |

## Choose a workflow

1. For a new routine or a supported ST/SCL conversion, start with the
   [sample specification](../samples/engineering/pump_status.json). Set
   `schema_version: 1`, `scope: "standard_process"`, `name`, `source`,
   and the typed `tags`. Set `source` to `siemens`, `abb`, or
   `rockwell` to identify the body syntax. The builder emits all three
   target formats. Write one assignment per line. Prefix Siemens local
   symbols with `#`. Use plain symbols for ABB and Logix, and untyped
   decimal DINT literals for Logix.
2. For MELSEC migration, export a text instruction list and run the
   legacy analyzer. Use its cross-reference and `[VERIFY]` register to
   review behavior and retain the source rung or step identifiers.
   [MELSEC migration reference](MELSEC-MIGRATION.md)
3. Record LD, FBD, SFC, timers, latches, retained state, PID, vendor
   communications, safety functions, and binary projects as separate
   engineering work. Identify the source and define the implementation
   and tests in the target IDE.
   [IEC 61131-3 programming guide](../gateway/docs/IEC-PROGRAMMING.md)

## Builder contract

Each entry in `tags` declares a `name`, `type` (`BOOL` or `DINT`), and
`role` (`input`, `output`, or `temp`). Assign every output once. Assign
temporary values before reading them. The generated body preserves source
assignment order on each scan and carries no state between scans.

| Statement | Rule |
| --- | --- |
| Direct assignment | The source and target types must match. Supported literals are `TRUE`, `FALSE`, and signed DINT values. |
| `NOT`, `AND`, `OR`, `XOR` | Use Boolean operands. Split compound expressions across temporary tags. |
| `=`, `<>`, `<`, `<=`, `>`, `>=` | The result is BOOL. Equality requires matching types. Ordered comparisons require DINT. |
| Unsupported syntax, duplicate assignment, input write, or unassigned output | The builder returns a validation error before generating drafts. |

Call `plc_build_engineering_project` with `{"project": {...}}`. MCP returns
file names and contents in memory. For a repeatable build, run
`rosetta-engineering SPEC --output DIR` with a new output directory. That is
the Python command. The Rust binary of the same name takes a subcommand:
`target/release/rosetta-engineering build SPEC --output DIR`.
Keep the source specification, generated diff, and generator version in
the project review. [Native Rust CLI and MCP setup](RUST-ENGINEERING.md)

H11 checks known safety terms in names and labels.
The engineer must review the declared scope and classify the function.
[Safety policy](../SAFETY.md)

## Progress and artifact attribution

When the MCP client requests progress notifications, each message starts
with `DummVinci™`. Source drafts carry the mark in a comment. Both CSV
inventories include a final `generated_by` column. The HMI manifest
includes `generated_by`, which the Gateway shows in its footer. Use the
Gateway from the same checkout to load branded manifests. The Gateway
also accepts manifests without the optional field.

Legacy MELSEC migration drafts include the mark in ST and SCL comments, a PLCopen
XML comment, and the report's generator field. Report authorship remains
available in `Prepared by`.

## Compile in the vendor IDE

| File | Procedure |
| --- | --- |
| `siemens.scl` | Add an SCL external source in TIA Portal and generate the block. Confirm CPU and access settings, call an instance from the appropriate OB, and compile. |
| `abb.st` | Create an ST function block in Automation Builder. Copy the declarations and body, call an instance from a scheduled program, and build. |
| `rockwell.st` | Create the required program- or controller-scoped tags using `tags.csv`. Paste the body into a Studio 5000 ST routine, call it from the intended execution path, and run Verify. |
| `tags.csv` | Use the tag inventory during review and tag creation. Select the scope, I/O bindings, and task schedule in the target project. |

## Configure HMI and SCADA

Add `display` to the project specification. Set the controller, title,
and up to 32 widgets. Each widget references an input or output tag and
a Gateway alias. Set `alarm_when` to `"true"` or `"false"` for a BOOL tag.
The `unit` field labels the display value. Apply the scaling defined in
the project.

1. Use `hmi-bindings.csv` to map aliases. Select S7 TCP, OPC UA, Modbus TCP,
   or Logix CIP in the [Gateway configuration](../gateway/config.example.toml).
   Use the project's addresses and types. Start bench testing with one
   confirmed tag.
2. Run `plc-gateway --config CONFIG api --hmi hmi.json` and open `/hmi`.
   For a physical target, enter the Gateway API token when prompted. The
   page holds it in memory for the session. The display identifies
   simulated data and shows read status, active Boolean alarms, and the
   sample time.
3. For a custom SCADA client, use `POST /v1/read` and the OpenAPI
   reference at `/docs`. Check `tags[].status`, any quality indication
   the PLC publishes, and the source timestamp when available. Set data
   expiry and retention in the client. The HMI schedules another poll
   about two seconds after each request finishes. Use the PLC task
   configuration for scan timing.
4. In WinCC, ABB Panel Builder 600, or FactoryTalk View, use the CSV as a
   binding inventory. Create tags and screens in the vendor editor,
   select a driver supported by the CPU and client, and bench-test access,
   scaling, and alarm behavior.

Before handover, run both test suites and record a successful case and a
data-unavailable case. Record compile and bench evidence separately from
simulator results. For migration, run the baseline and converted version
against the same test scenarios.
