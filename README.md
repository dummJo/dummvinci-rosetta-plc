# DummVinci Rosetta PLC

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.svg">
  <img src="docs/assets/hero-light.svg" width="1280" height="660" alt="A modular PLC drawn like the Vitruvian Man, inside a square and a circle. The circle is the scan: read the inputs, solve the logic, write the outputs, housekeeping. The lamp of output Y30 is dark and ringed in red chalk with the note: Y30 never lights. On purpose?">
</picture>

[![Verify](https://github.com/dummJo/dummvinci-rosetta-plc/actions/workflows/verify.yml/badge.svg)](https://github.com/dummJo/dummvinci-rosetta-plc/actions/workflows/verify.yml)
![Version 0.4.0](https://img.shields.io/badge/version-0.4.0-5C4230)
![Python 3.10 or later](https://img.shields.io/badge/python-3.10%2B-5C4230)
[![License: proprietary, internal use at PTTS](https://img.shields.io/badge/license-proprietary-9C4325)](LICENSE)

*It reads the old controller's program with you and drafts it for the new one, without losing what it meant.*

> *Hostinato rigore.*
> Stubborn rigour, from Leonardo's notebooks.

The Rosetta Stone was useful because it carried one decree in three scripts. Rosetta PLC does that with a rung: MELSEC instruction list in, IEC Structured Text or Siemens SCL out, with the source step number kept beside every network. Your AI assistant does the talking. Rosetta does the part that must not be improvised.

Translating is the easy part. An old controller also holds decisions nobody wrote down: a contact that is always OFF, a counter that must survive a power cut, a multiply that quietly fills the next register. Rosetta finds those places, marks them, and leaves the decision to you. In the drawings here, red chalk means the same thing: this one is yours.

> [!IMPORTANT]
> **Everything it writes is a draft.** No output of this repository has been compiled in a vendor IDE or run on a controller yet. [Folio VII](#folio-vii-what-has-been-proven) lists what has been proven and how.

| Folio | What you find there |
| --- | --- |
| [I](#folio-i-one-rung-read-closely) | One rung, read closely |
| [II](#folio-ii-plug-it-in) | Install it and talk to it |
| [III](#folio-iii-choose-your-bench) | Supported IDEs: TIA Portal V12 to V21.1, CODESYS 4, CODESYS V3.5 and others |
| [IV](#folio-iv-from-melsec-to-a-new-controller) | A migration from export to bundle, and the hazard register |
| [V](#folio-v-portable-routines) | One routine for Siemens, ABB and Logix |
| [VI](#folio-vi-the-read-only-gateway) | Read live tags, without a write path |
| [VII](#folio-vii-what-has-been-proven) | What has been proven, and what is still open |

## Folio I: One rung, read closely

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/rung-dark.svg">
  <img src="docs/assets/rung-light.svg" width="1280" height="450" alt="Ladder diagram of the sample. The always OFF contact M9037 is ringed in red chalk and stops the current before coil Y30. Below, Y30 triggers the pulsed multiplication of D20 and D21. The result fills D22 and also D23, which is ringed in red chalk because the listing never names it.">
</picture>

This is [`samples/readme_rung.il`](samples/readme_rung.il), a pump that never starts.

```text
0     LD    X10           pump start
1     ANI   X11           tank low level
2     AND   M9037         always OFF
3     OUT   Y30           transfer pump
4     LD    Y30
5     *P    D20 D21 D22   volume = flow x minutes
```

And this is what `plc_emit_st` returns for it. Declarations are left out here.

```iecst
(* ---- step 0 ---- *)
(* TODO [H1-ALWAYS-OFF-SERIES|BLOCKER] Open original in GX Developer: confirm NO vs NC and whether this is a deliberate commissioning disable. Document decision before porting. *)
xDO_Y30 := ((xDI_X10 AND NOT xDI_X11) AND FALSE);  (* transfer pump *)

(* ---- step 4 - accumulate volume ---- *)
(* TODO [H12-WIDE-RESULT|MAJOR] Check every independent use of the upper word elsewhere (aliasing), then decide whether to redeclare the pair as one DINT. *)
(* TODO [H13-PULSE-EXECUTION|MINOR] Confirm the behaviour when the condition is already ON at the first scan after RUN. *)
rtS5(CLK := xDO_Y30);
IF rtS5.Q THEN diS5 := INT_TO_DINT(D20) * INT_TO_DINT(D21); D22 := WORD_TO_INT(DWORD_TO_WORD(DINT_TO_DWORD(diS5))); D23 := WORD_TO_INT(DWORD_TO_WORD(SHR(DINT_TO_DWORD(diS5), 16))); END_IF;  (* flow, 0.1 m3/h *)
```

Notes in the margin:

- **Step 2.** `M9037` is always OFF on an A-series CPU, so `Y30` can never energise. Was the pump disabled during commissioning, or was the contact read wrong? A converter that deletes the "dead" rung answers that for you. Rosetta keeps it and blocks sign-off.
- **Step 5.** A 16-bit `*` on MELSEC stores a 32-bit product. `D23` belongs to the result although the listing never names it. If another rung uses `D23` as a spare register, you want to know now.
- **The `P`.** The multiply runs once per OFF-to-ON edge, not every scan. Hence the `R_TRIG`.

## Folio II: Plug it in

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/path-dark.svg">
  <img src="docs/assets/path-light.svg" width="1280" height="388" alt="From the old controller to the new one: export the program as text, let Rosetta and your assistant write a bundle, close the hazard register, import and compile in the vendor IDE, then test, accept and download. The last two steps are drawn in red chalk because they are yours.">
</picture>

Rosetta runs on your own computer, works on text exports, and has no connection to either controller. What your assistant reads from Rosetta goes to the AI service you use, so check your customer's rules before you load their program.

**Claude Desktop.** Pack the extension, then double-click the `.mcpb` file it names. Desktop installs the Python parts by itself.

```bash
pip install -e .
```

```bash
python scripts/build_mcpb.py
```

**Claude Code.** After the same `pip install`:

```bash
claude mcp add --scope user rosetta-plc -- dummvinci-rosetta-plc
```

**Any other MCP client.** Start `dummvinci-rosetta-plc` over stdio, or copy [`.mcp.json.example`](.mcp.json.example).

Then talk to it as you would to a colleague at the panel:

> Read `C:\Jobs\pump\MAIN.il` with the comments in `COMMENT.csv`. Which rungs can never switch on, and why?

> Which outputs are written from more than one place?

> Build a bundle for TIA Portal in `C:\Jobs\pump\out`. List the blockers I have to close first.

| Step | Tools |
| --- | --- |
| Observe | `plc_parse_melsec`, `plc_list_programs`, `plc_device_xref` |
| Judge | `plc_flag_semantics`, `plc_map_io`, `plc_generate_report` |
| Sketch | `plc_emit_st`, `plc_emit_scl`, `plc_emit_plcopen_xml`, `plc_emit_plcopen_project` |
| Build | `plc_list_targets`, `plc_export_project`, `plc_build_project`, `plc_build_engineering_project` |
| Check | `plc_lint_st`, then the vendor IDE |

Only `plc_export_project` and `plc_build_project` write to disk, into the directory you name. Rosetta reads a file only when a call or a build config names it. Without an assistant, the `rosetta-plc` command covers `targets`, `analyze`, `build` and `validate-xml`.

CODESYS has its own MCP server, and a community one exists for TIA Portal. Rosetta drafts, they import and compile. [IDE hand-off](docs/IDE-HANDOFF.md) shows how to pair them, and where each one stops.

## Folio III: Choose your bench

| Your IDE | `target` | What you get |
| --- | --- | --- |
| TIA Portal V12, V13, V14, V15, V16, V17, V18, V19, V20, V21, V21.1 | `siemens_tia` | One SCL source per program, the same text for every release |
| CODESYS 4 | `codesys_v4` | One text file per object, for the project folder |
| CODESYS V3.5 | `codesys_v35` | PLCopen XML and an import script |
| ABB Automation Builder 2.x, AC500 V3 | `abb_ac500_v3` | PLCopen XML and an import script |
| Schneider Machine Expert, WAGO | `schneider_machine_expert`, `wago_codesys35` | PLCopen XML and an import script |
| TwinCAT 3 | `beckhoff_twincat3` | PLCopen XML |
| Other IEC editors, for example OpenPLC | `generic_plcopen` | Strict PLCopen XML |

These are the releases the files are written for, not releases we have compiled in. The TIA source leaves out everything we found to differ between releases: pinned instruction versions, `R_TRIG` on old S7-1200 firmware, Unicode where only ASCII is documented. Evidence is thinnest for V12, where we had no source file to compare with. [What we know per release](docs/IDE-HANDOFF.md#releases-v12-to-v211).

Rockwell Logix and AC500 V2 are refused with a reason. They need another kind of file.

## Folio IV: From MELSEC to a new controller

Export the program as a text instruction list, and the device comments as CSV. Both UTF-8 and Shift-JIS are read. Proprietary project files stay in GX Works.

Look before you build:

```bash
rosetta-plc analyze samples/process_excerpt.il --symbols samples/centrifugal_comments.csv
```

Then build a bundle from a small [JSON config](samples/project_jmr_example.json):

```bash
rosetta-plc build samples/project_jmr_example.json
```

```text
build/jmr_demo/
├── IMPORT.md              steps for your IDE, libraries, open decisions
├── analysis/<program>/    hazard register, cross-reference, I/O worksheet, report
├── plcopen/<project>.xml  import this (CODESYS family)
├── st/                    one file per POU and GVL, for review and diff
├── ide/import_build.py    scripted import and compile check, on a project copy
├── scl/FB_<program>.scl   instead of the three above, for siemens_tia
├── codesys4/              instead of the three above, for codesys_v4
└── MANIFEST.json          SHA-256 of every input and output
```

The same input always gives the same bytes, so you can put the bundle under version control and review a new revision as a diff.

| Exit code | Meaning |
| --- | --- |
| 0 | Draft written, no blockers |
| 2 | Blockers open. The draft is written unless `MANIFEST.json` says `"code_emitted": false` |
| 3 | A safety function was found. Analysis only, no code |
| 1 | The build failed |

### The hazard register

These are the places where a faithful-looking translation goes wrong. Each finding names the source step and the decision it needs. [How to review each one](docs/MELSEC-MIGRATION.md#review-the-hazard-register).

| Code | What the old program does | Severity |
| --- | --- | --- |
| H1 | Always-OFF contact in series: the rung is dead, perhaps on purpose | Blocker |
| H2 | Special relays: always-ON, first scan, and system devices with no equivalent | Minor to blocker |
| H3 | Accumulators `A0`, `A1` | Major |
| H4 | `MC`/`MCR` zone: coils drop out when the zone opens | Major |
| H5 | Index registers | Major |
| H6 | `TO`/`FROM` to a special module | Blocker |
| H7 | `CJ`: skipped coils keep their last state. `CALL`/`RET`: a subroutine | Major to blocker |
| H8 | Two `OUT` coils on one device: scan order decides | Major |
| H9 | Damaged or unknown source text, steps missing or out of order, code after `END` | Minor to blocker |
| H10 | Block copy and fill: `BMOV`, `FMOV` | Major |
| H11 | A safety function, or descriptions too thin to rule one out | Major to blocker, blocker writes no code |
| H12 | 32-bit results that use the next register | Major |
| H13 | Pulse instructions such as `MOVP` | Minor |
| H14 | `T200` to `T255` on A series: 10 ms by default, not 100 ms | Major |
| H15 | A timer preset of 0 or in a register, or a write to a current value (`MOV K0 T5`) | Minor to blocker |

### When it puts the pen down

Rosetta refuses to write code when the listing is damaged: a line it cannot read, an instruction without its operand, an `ANB` with nothing to join, code after `END`. It also refuses when any comment, symbol or name points to a safety function. One refused program withholds the code of the whole project, because a project with a program missing looks complete.

An instruction it cannot translate does not stop the draft. In its place stands a name that nobody declares, such as `UNTRANSLATED_S120` or `UNMAPPED_D10Z_index_modified`. A compiler has to stop there, so the gap cannot slip through as plausible logic. `IMPORT.md` lists these names; any other compile error points to the IDE setup or to a defect of Rosetta.

## Folio V: Portable routines

For new logic that must exist on several platforms, write the routine once as a [typed specification](docs/ENGINEERING-AUTOMATION.md). The Rust compiler returns Siemens SCL, ABB ST and Logix ST, a tag list and HMI bindings. The [Rust server](docs/RUST-ENGINEERING.md) offers the same tool, `plc_build_engineering_project`, without Python. The language is deliberately small: `BOOL` and `DINT` assignments, Boolean operators and comparisons. No timers and no retained state.

Rust 1.88 or later:

```bash
cargo build --release --locked
```

```bash
target/release/rosetta-engineering build samples/engineering/pump_status.json --output pump-draft
```

## Folio VI: The read-only gateway

PLC Gateway reads tags over S7 TCP, OPC UA, Modbus TCP and Logix CIP, and offers them through REST, a CLI, MCP and a small web HMI. It has no write path. To try it with synthetic values, after the build in Folio V:

```bash
uv sync --project gateway --locked
```

```bash
uv run --project gateway --locked plc-gateway --config samples/engineering/gateway.demo.toml api --hmi pump-draft/hmi.json
```

Open the [HMI](http://127.0.0.1:3000/hmi) or the [API reference](http://127.0.0.1:3000/docs). For real controllers, start with the [gateway guide](gateway/docs/ENGINEERING.md) and the [AC500 drive example](gateway/examples/abb_ac500_vsd/README.md).

## The line we do not cross

> [!CAUTION]
> Rosetta neither writes nor translates safety functions. A clean H11 result is **not** a clearance.

Emergency stops, overload and load-moment protection, anti-two-block, overhoist, guard interlocks, safe torque off, safety watchdogs: these belong to the responsible safety engineer and a certified toolchain. H11 looks for them in names and comments, in English, Indonesian and Japanese. It would rather stop you ten times for nothing than miss one.

It works on words. A safety chain with no comments looks like any other rung, so H11 cannot see it. When descriptions are missing, the report says that the screening is incomplete. Read the [safety policy](SAFETY.md).

## Folio VII: What has been proven

| Claim | Evidence | Status |
| --- | --- | --- |
| The translator keeps MELSEC meaning for contacts, blocks, coils, timers, counters, compares and 16-bit arithmetic | Random programs run through [two simulators](tests/test_oracle.py), one for the list and one for the draft, and compared after every scan. Both simulators are ours, written from the manuals | Tested |
| The PLCopen file is well-formed | Validated against the official TC6 v2.01 schema | Tested |
| It imports and compiles in Automation Builder, CODESYS V3.5 or TwinCAT | None yet | **Open** |
| The SCL source compiles in TIA Portal V12 to V21.1 | Written to the published rules; run in no release | **Open** |
| The text files compile in CODESYS 4 | Written to the published file format; never opened | **Open** |
| The extension runs in Claude Desktop | The packed bundle starts on Linux; never installed in Desktop | **Open** |
| The parser reads a real plant export | Only synthetic excerpts so far | **Open** |
| The gateway reads physical controllers | Local protocol servers and mocks only | **Open** |

[`feature_list.json`](feature_list.json) holds the test behind every line. If you close one of the open rows, record the IDE version, the error count and the warning count there.

Your own acceptance still applies: resolve the register with someone who knows the machine, compile, compare old and new under the same inputs, then FAT, cold I/O checkout and SAT.

## Workshop rules

Run the checks before and after a change:

```bash
bash scripts/verify.sh
```

```bash
cargo test --locked
```

```bash
uv run --project gateway --locked pytest -q gateway/tests
```

[CLAUDE.md](CLAUDE.md) holds the rules for contributors and coding agents. Two matter most: never let the tool resolve a hazard silently, and never call something passing without the evidence beside it.

## License

Proprietary, not open source. Copyright (c) 2026 Adam Muhammad (dummJo).

- **At PTTS** you may install, run and change Rosetta for company work, customer projects included.
- **What it generates** may go to the customer. Rosetta itself may not.
- **Everyone else** needs written permission first, although the repository can be read here.

The [license](LICENSE) is the text that counts. Commits published earlier under MIT stay under MIT, and third-party parts keep their own terms ([notice](NOTICE)).
