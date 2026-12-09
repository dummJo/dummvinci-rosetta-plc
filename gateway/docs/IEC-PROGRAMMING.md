# IEC 61131-3 programming and acceptance

Revision 00. 2026-12-09. Research and development.

Record the applicable standards and editions in the project design basis.
References may include IEC 61131-3 or its DIN EN adoption for programming
languages, IEC 60204-1 for electrical equipment of machines, and IEC 61508,
IEC 62061, or ISO 13849 for safety functions where applicable. Use the safety
lifecycle and toolchain specified for the project.
[Rosetta H11 safety policy](../../SAFETY.md)

## 1. Record the design basis

1. Record CPU model, firmware, IDE version, licenses, bus topology, and
   the versions of libraries and device descriptions such as GSDML, EDS,
   or ESI.
2. Define operating modes, operator authority, sequence, startup and
   restart behavior, I/O list, cause-and-effect matrix, alarms, and the
   response to missing data. For each signal, record its source, units,
   range, scaling, and validity.
3. Give each function a requirement ID and an observable acceptance
   criterion. Identify standard control and safety requirements at the
   design stage.
4. Add assumptions and missing data to the `[VERIFY]` register. Record
   the decision owner and the effect on design or commissioning.

## 2. Choose a programming language and structure

| Language | Application | Review |
| --- | --- | --- |
| ST or Siemens SCL | State machines, calculations, arrays, data handling, and parsing. | Specify conversions and transition priority. Test numeric bounds. |
| LD or LAD | Bit logic that field engineers need to trace. | Assign one writer to each coil. Check network order, set/reset behavior, and the first scan. |
| FBD | Signal flow such as scaling, filters, and function block composition. | Check execution order, data types, initial values, and enables. |
| SFC or GRAPH | Sequences that benefit from visible steps and transitions. | Define branches, abort, reset, parallel steps, and timeouts. Check target support. |
| IL or legacy AWL/STL | Review and migration of existing programs. | Preserve accumulator, jump, latch, first-scan, timer, and retention semantics. Record what requires redesign. |

| Layer | Responsibility |
| --- | --- |
| Task, OB, or program entry point | Define execution period, priority, call order, and data ownership. |
| I/O and communications | Map physical signals to typed values with units and validity. Track connection and data quality. |
| Device function block | Use one instance per device. Handle requests, permissives, status, and diagnostics for standard control. |
| Sequence | Evaluate transitions, timeouts, recovery, and process aborts. |
| HMI and SCADA interface | Separate commands, status, alarms, and configuration. Publish the runtime status required by Gateway. |
| Output mapping | Assign one writer to each standard output. Define mode priority and output ownership. |

In Automation Builder, map the design to tasks, programs (PRGs), function
blocks (FBs), functions, global variable lists, and data unit types. In
TIA Portal, use organization blocks (OBs), FBs and instance data blocks,
functions, and PLC data types. In Studio 5000, use tasks, programs, routines,
Add-On Instructions, and user-defined data types. Check timer representation,
data scope, and retention before porting the design.

## 3. Implement the program

- Declare explicit types and meaningful names. Specify the unit or label the
  value as raw. Use separate command, status, and diagnostic interfaces for
  devices with multiple signals.
- Call stateful FBs at their defined period. Read and normalize inputs,
  evaluate logic, then publish outputs. Assign one writer to shared data.
  When tasks need a consistent snapshot, use a target-supported transfer
  mechanism and test it under the specified peak load.
- Define who can issue commands in manual, automatic, remote, and service
  modes. Record the conditions for switching modes, reset, alarm
  acknowledgment, and permissive checks. Set priority for competing requests
  within one scan.
- Define states and transitions with testable conditions. Specify first-scan,
  cold and warm restart, communication loss, and recovery behavior. Record
  what must be retained and what happens after a data layout change.
- Use `TIME` and document the units. For analog data, define signedness,
  word order, range, saturation, and behavior for invalid input. Test limits,
  negative values, overflow, and stale data.
- Record the source of each fault, data validity, and how reset works.
  Expose process state, device state, communication state, and telemetry
  quality as distinct signals.
- Check I/O mapping against the drawings, I/O list, and signal types. Follow
  the site's commissioning procedure for channel and fieldbus checks.

## 4. Try the ST sequence example

The [state enumeration](../examples/iec61131/E_DemoBatchState.st) and
[sequence function block](../examples/iec61131/FB_DemoBatch.st) implement
a simulated batch without physical I/O. Create the enumeration and FB in
the target IDE, copy the declarations and body to the appropriate sections,
and call one instance on each scan. Drive `xSimulatedStepComplete` from the
test setup. Check enum qualification and POU terminators in the target
editor.

| ID | Initial state and action | Expected result |
| --- | --- | --- |
| ST-01 | Start is high when the CPU starts. | State stays Idle. |
| ST-02 | After Start goes low, apply a rising edge with the permissive and data validity set. | State becomes Running. Busy is true. |
| ST-03 | While Running, completion and invalid data arrive in the same scan. | State becomes Interrupted. |
| ST-04 | While Running, completion arrives with valid data. | State becomes Complete. Done stays true until reset with Start low. |
| ST-05 | In Complete or Interrupted, apply reset while Start stays high. | State stays unchanged. Apply reset with Start low to return to Idle. |
| ST-06 | After returning to Idle, raise Start while the previous completion flag is still high. | State stays Idle. Clear the completion flag and issue a new Start edge to run again. |

For physical equipment, establish the device FB interface and mode authority
first. See the [PS5605-Drives example](../examples/abb_ac500_vsd/README.md)
for ABB ACS communication. Compile and run the ST example in the target IDE
before using it as a project baseline.

## 5. Verify and hand over the change

| Stage | Acceptance evidence |
| --- | --- |
| G0 Design | Requirements, I/O list, cause-and-effect matrix, task architecture, version list, acceptance criteria, and safety requirements review. |
| G1 Implementation | Requirement-to-POU-to-test trace, code review, source backup, diff, and compile results for the target IDE and CPU. |
| G2 Offline verification | Normal and abnormal cases, startup and restart, timer behavior, communication loss, operating modes, and the disposition of `[VERIFY]` entries. |
| G3 Factory acceptance test (FAT) and bench tests | Standard control behavior, I/O ranges, worst-case scan time under defined conditions, diagnostics, and recovery. |
| G4 Site acceptance test (SAT) and handover | Cold I/O checkout, site test results, as-built baseline, rollback procedure, open items, and engineering or owner sign-off. |

For migration, run Rosetta against the previous export. Keep source and step
identifiers, and review semantic differences before changing the program.
For optimization, run the same scenarios with the same tools on both the
baseline and proposed version. Record input conditions and program versions.
Use Gateway values as runtime observations and verify scan-by-scan behavior
in the simulator or on the target platform.

The [integration guide](ENGINEERING.md) covers CLI, REST, and MCP setup,
vendor-specific bench checks, and the acceptance record.
