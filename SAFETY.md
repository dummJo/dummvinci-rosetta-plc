# Safety scope and H11 review

Rosetta is for standard PLC control. Assign safety functions to the safety
engineering lifecycle, controller, and toolchain specified for the project.
Review the applicable standards and editions with the responsible safety
engineer.

## What H11 means in each workflow

| Workflow | Behavior when H11 triggers |
| --- | --- |
| Portable engineering builder | Rejects the specification when it detects a supported safety marker in the program name, tag names, or HMI labels. |
| MELSEC migration | Records `H11-SAFETY-BOUNDARY` as a blocker and refuses every form of code for that program: ST, SCL, PLCopen XML and the project bundle. Analysis and the report stay available for the handoff. |

Refusal covers more than the rung that carries the marker. One program with
H11 withholds the code of the whole bundle: `MANIFEST.json` says
`"code_emitted": false`, `EMISSION_REFUSED.md` names the findings, and
`rosetta-plc build` ends with exit code 3. There is no override. Once
the responsible safety engineer has taken over the function, remove its rungs
from the export, record where they went, and run the build again. Deleting
only the comment hides the function from H11 and is not a handoff.

## What H11 reads, and what it cannot see

Detection relies on words. It reads device comments, the symbol table, line
comments, section headers, symbol rows and lines it cannot parse, and
program, project, routine, library and file names, in English, Indonesian and
Japanese. A description also counts when the listing reaches the device
without naming it: the rest of a `BMOV` range, the bits of `K1M0`, the upper
word of a 32-bit result, or anything an index register could reach. It also splits joined names such as `EMERGENCY_STOP` or
`ESTOPReset`. The vocabulary is in
`src/plc_mcp/analysis/safety_patterns.json`, shared by the Python and Rust
tools. Add project vocabulary when needed; never narrow a pattern to silence
a finding.

A safety device that is described but never used gives
`H11-DESCRIBED-NOT-USED`. The draft is written, and the finding asks where
its logic runs: another program, hard wiring, or a part missing from the
export.

A safety chain without comments looks like any other rung. When descriptions
are missing the verdict says `H11 SCREENING INCOMPLETE`. In either case, a
result without H11 does not establish the safety classification of the logic.

## Refer safety functions for review

1. Identify the complete safety function from sensor through logic solver
   to final element. Record the safety requirements, jurisdiction,
   equipment, and applicable standards. IEC 61508, IEC 61511, IEC 62061,
   and ISO 13849 apply to different contexts. For marine and offshore
   equipment, check the relevant classification and project requirements.
2. Ask the responsible safety engineer to confirm the required integrity
   and the controller, libraries, I/O, and toolchain authorized for the
   project. Where the project uses ABB AC500-S or PROFIsafe, follow the
   matching vendor safety manual and the project's safety lifecycle.
3. Track hazard analysis, requirements, verification, validation, and
   change control in the project safety records. A SIL applies to the
   complete safety function. Compile success alone does not demonstrate
   that the function meets its safety requirements.
4. Keep Rosetta output for standard control in draft status until it has
   passed the applicable vendor compile, FAT, and I/O checkout. Record
   safety acceptance separately with the responsible engineer.
