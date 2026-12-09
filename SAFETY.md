# Safety scope and H11 review

Rosetta is for standard PLC control. Assign safety functions to the safety
engineering lifecycle, controller, and toolchain specified for the project.
Review the applicable standards and editions with the responsible safety
engineer.

## What H11 means in each workflow

| Workflow | Behavior when H11 triggers |
| --- | --- |
| Portable engineering builder | Rejects the specification when it detects a supported safety marker in the program name, tag names, or HMI labels. |
| MELSEC migration | Records `H11-SAFETY-BOUNDARY` as a blocker. The legacy ST emitter can still return draft text with a `SAFETY BOUNDARY HIT` banner and TODO markers. Stop the migration path for the flagged function and refer it for safety review. |

Detection relies on names and symbols. It covers markers for emergency
stops, safe torque off, guard interlocks, watchdogs, load-moment protection,
anti-two-block, overhoist, overspeed, and related functions. A result
without H11 does not establish the safety classification of the logic.
Keep the checks in `_SAFETY_PATTERNS` and add project vocabulary when needed.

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
