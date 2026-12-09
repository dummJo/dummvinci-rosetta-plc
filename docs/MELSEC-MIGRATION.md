# MELSEC migration reference

Rosetta analyzes Mitsubishi MELSEC instruction-list exports and produces
migration drafts for ABB AC500 V3 and Siemens SCL. The ABB output includes
Structured Text and a PLCopen XML wrapper. The Siemens SCL skeleton still
requires project work, including timer instantiation. Use the
[installation guide](../gateway/docs/ENGINEERING.md) for the current runtime.

## Input and output

Export a plain-text instruction list from GX Developer or GX Works. Use the
vendor IDE to open proprietary project files and produce the export.
The parser preserves device references and reports unknown mnemonics.
Review the parse summary, including unparsed lines, before proceeding.

| Tool | Result |
| --- | --- |
| `plc_parse_melsec` | Parsed program, symbol table, instruction counts, and a session-local `program_id`. |
| `plc_device_xref` | Device read and write locations, including double coils and write-only devices. |
| `plc_flag_semantics` | A `[VERIFY]` register with the source step, severity, and decision required. |
| `plc_map_io` | A proposed X/Y mapping to ABB S500 channels and electrical review notes. |
| `plc_emit_st` | Draft IEC 61131-3 ST with hazard annotations. |
| `plc_emit_plcopen_xml` | PLCopen TC6 draft container for import testing. |
| `plc_emit_scl` | Siemens external-source skeleton for review. |
| `plc_lint_st` | Structural checks for unmatched blocks and remaining TODO or untranslated markers. |
| `plc_generate_report` | Migration report, cross-references, and a blocker sign-off table. |

## Review the hazard register

| Code | Finding | Review decision | Severity |
| --- | --- | --- | --- |
| H1 | Always-OFF contact in series | Determine whether the rung is intentionally disabled before changing it. | Blocker |
| H2 | Always-ON or startup special relays | Map each relay to the appropriate constant or startup behavior. | Minor |
| H3 | A-series accumulator `A0` or `A1` | Rewrite the arithmetic with explicit variables and verify the result. | Major |
| H4 | `MC/MCR` master-control zone | Verify what happens to coils and timers when the zone disengages. Preserve that behavior in the target logic. | Major |
| H5 | Index register `V` | Map the indexed access to the target data structure and verify bounds. | Major |
| H6 | `TO/FROM` special-module buffer | Design the equivalent communication path for the target network, including legacy OPCN-1 cases. | Blocker |
| H7 | `CJ` conditional jump | Verify the effect on execution order and any coils that retain their state when logic is skipped. | Major |
| H8 | Multiple `OUT` coils for one device | Review scan order and assign write ownership. | Major |
| H9 | Unknown mnemonic | Identify the instruction or document the parser gap. | Blocker |
| H10 | Wide `RST` or `FMOV K0` | Verify the affected range, trigger, and initial values. | Major |
| H11 | Safety marker | Refer the function for safety review. The legacy draft can contain a banner and TODO markers. | Blocker |

[H11 policy and safety handoff](../SAFETY.md)

## Migrate and verify

1. Preserve the source export, project revision, and symbol table. Parse
   the export, then use the same `program_id` for semantic analysis, the
   device cross-reference, and the report.
2. Resolve blocker decisions with the engineer responsible for the machine.
   Review intentional disables, startup relays, and I/O mappings. Check
   electrical differences such as sink-to-source polarity or relay output
   duty against the drawings and device specifications.
3. Generate the draft for the target and keep the source step references.
   In the vendor IDE, implement project-specific decisions such as the
   sequence FBs, fault handling, and drive communications. Compile and
   compare behavior against the source under the same test scenarios.
4. Record FAT, cold I/O checkout, and the final disposition of the
   `[VERIFY]` register. Use the
   [IEC programming guide](../gateway/docs/IEC-PROGRAMMING.md) for acceptance
   records.

The [centrifugal sample](../samples/centrifugal_excerpt.il) exercises
reset edges, startup and register presets, a disabled rung, master control,
accumulator operations, legacy module access, and a 32-bit counter.
The suite tests parsing, analysis, draft emission, and reporting against
fixtures. Verification with a live GX export and an Automation Builder
PLCopen import remains open. See [feature evidence](../feature_list.json).
