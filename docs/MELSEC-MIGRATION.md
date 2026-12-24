# MELSEC migration reference

Rosetta analyzes Mitsubishi MELSEC instruction-list exports and writes
migration drafts: Structured Text and PLCopen XML for the CODESYS family
(ABB AC500 V3, CODESYS V3.5, TwinCAT 3, Machine Expert, WAGO), text files for
CODESYS 4, and SCL sources for Siemens TIA Portal. Run `rosetta-plc targets` for the current list. Use the
[installation guide](../gateway/docs/ENGINEERING.md) for the runtime and the
[IDE hand-off](IDE-HANDOFF.md) for the import.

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
| `plc_emit_plcopen_project` | PLCopen project with GVLs and one POU per segment. |
| `plc_emit_scl` | SCL function block for TIA Portal from a `program_id`. With `st_code` it only wraps text and leaves the timers to you. |
| `plc_export_project`, `plc_build_project` | The complete bundle on disk, from a loaded program or a JSON config. |
| `plc_list_targets` | Target platforms, libraries, import steps and limits. |
| `plc_lint_st` | Structural checks for unmatched blocks and remaining TODO or untranslated markers. |
| `plc_generate_report` | Migration report, cross-references, and a blocker sign-off table. |

## Review the hazard register

| Code | Finding | Review decision | Severity |
| --- | --- | --- | --- |
| H1 | Always-OFF contact in series | Determine whether the rung is intentionally disabled before changing it. | Blocker |
| H2 | Special relays and system devices | Map each to a constant, startup behaviour or a target system function. Devices without a known equivalent leave a hole in the draft. | Minor to blocker |
| H3 | A-series accumulator `A0` or `A1` | Rewrite the arithmetic with explicit variables and verify the result. | Major |
| H4 | `MC/MCR` master-control zone | Verify what happens to coils and timers when the zone disengages. Preserve that behavior in the target logic. | Major |
| H5 | Index register `V` or `Z` | Map the indexed access to the target data structure and verify bounds. | Major |
| H6 | `TO/FROM` special-module buffer | Design the equivalent communication path for the target network, including legacy OPCN-1 cases. | Blocker |
| H7 | `CJ` conditional jump, `CALL`/`RET` subroutine | Verify the effect on execution order and any coils that retain their state when logic is skipped. Convert a subroutine to its own POU. | Major to blocker |
| H8 | Multiple `OUT` coils for one device | Review scan order and assign write ownership. | Major |
| H9 | Unknown mnemonic, unreadable line, missing operand, constant out of range, broken `ANB`/`ORB`/`MPS` stack, code after `END`, step numbers missing or out of order | Compare with the original export. Damaged source blocks the draft; an unknown mnemonic leaves an undeclared name. | Minor to blocker |
| H10 | Block copy or fill (`BMOV`, `FMOV`) | Verify the range, trigger, and initial values, then write an array copy or fill. | Major |
| H11 | Safety marker | Refer the function for safety review. No code is written. Two lesser findings ask for missing descriptions, and for a described safety device that the listing never uses. | Major to blocker |
| H12 | Result or operand that uses two registers (`*`, `/`, `D+`, `DMOV`) | Check every other use of the upper word, then decide whether to declare the pair as one `DINT`. | Major |
| H13 | Pulse instruction (`MOVP`, `INCP`) | Confirm the behaviour when the condition is already ON in the first scan. | Minor |
| H14 | `T200` to `T255` on A series | Read the timer base from the PLC parameters: 10 ms by default, 100 ms for `T0` to `T199`. | Major |
| H15 | Timer preset of 0 or in a register; write to a timer or counter current value | Find out what the old CPU did with a preset of 0: an A CPU never times out, a Q CPU at once. Check whether a preset register changes while the timer runs, because S7-1200/1500 keep the old preset until the next start. Write a changed current value by hand. | Minor to blocker |

[H11 policy and safety handoff](../SAFETY.md)

The severity in the table is the usual one. The register of your program is
authoritative, because some codes rise to blocker in specific cases.

Two kinds of gap look different in the draft:

- **Not translated.** The draft uses a name that nobody declares:
  `UNTRANSLATED_S<step>` for an instruction, `UNMAPPED_<device>_<use>` for an
  operand. The project cannot compile until you replace it. This covers
  `MC`, `CJ`, `CALL`, `TO`, `FROM`, `BMOV`, `FMOV`, indexed devices and
  unknown mnemonics.
- **Translated, but your decision.** Rungs under H1 and the networks inside
  an H4 zone are written with a TODO marker. They compile, and that is why the
  register must be closed before the draft is used: the compiler will not
  remind you.

## How counters and shared conditions are written

A MELSEC counter stops at its preset and keeps its contact until `RST`, even
when the preset register changes afterwards. The IEC `CTU` block does neither,
so a counter becomes three variables: `<name>_CV`, `<name>_Q` and `<name>_CU`
for the coil. `RST` clears all three, so an input that is still ON counts
again. The manual text we read says this for Q CPUs. Confirm it for A CPUs.
[VERIFY]

When one network drives several outputs and an early output changes a device
that the condition reads, the condition is stored first, in a local variable
`xS<step>`. The old controller evaluates the condition once as well.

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

The [process sample](../samples/process_excerpt.il) exercises reset edges,
register presets, a disabled rung, master control, accumulator operations,
legacy module access and a 32-bit counter. The
[centrifugal sample](../samples/centrifugal_excerpt.il) adds a safety marker
and shows the refusal. The suite tests parsing, analysis, draft emission and
reporting against these fixtures. Verification with a live GX export and an
import into a vendor IDE remain open. See [feature evidence](../feature_list.json).
