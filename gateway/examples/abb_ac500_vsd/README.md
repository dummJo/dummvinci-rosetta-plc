# ABB AC500 V3 drive telemetry

Use the **PS5605-Drives** package and its `ABB_Drives_AC500` library on AC500
V3. ABB includes the library in Automation Builder 2.2 or later. AC500 V2
uses PS553-Drives and different function block names.
[ABB installation guide](https://en.help.plc.abb.com/library_acs_dcs_drives_installation.html) ·
[V2 and V3 library comparison](https://en.help.plc.abb.com/Comparison_of_V2_and_V3_drives_library.html)

```text
ABB variable-speed drive and Modbus TCP adapter
    AC500 DrvModbusTcp
    DriveData
    FB_AbbDriveTelemetry
    AC500 Modbus server buffer
    PLC Gateway (CLI, REST, MCP)
```

## Connect the drive to the AC500

1. Match the CPU, Automation Builder version, drive firmware, and adapter
   to the ABB documentation. ABB lists onboard AC500 Ethernet with a
   FENA-01/11/21 or FMBT-21 adapter for ACS drives over Modbus TCP. Check
   the tested combination for the installed equipment. If the project
   requires a device description, obtain the matching file from ABB Library.
   [Modbus TCP prerequisites](https://en.help.plc.abb.com/Modbus_TCP_preconditions.html) ·
   [Tested combinations](https://en.help.plc.abb.com/Compatibility.html) ·
   [Device descriptions](https://library.abb.com/r?cid=9AAC113393&dkg=dkg_software)
2. In the AC500 V3 project, open **Library Manager**, select **Add Library**,
   and add `ABB_Drives_AC500` from the Automation Builder installation.
   Record the resolved library version, CPU, firmware, and adapter.
   [Library Manager instructions](https://en.help.plc.abb.com/Search_for_libraries_and_add_libraries.html) ·
   [Hardware and software requirements](https://en.help.plc.abb.com/Hardware_and_software_requirement.html)
3. Configure `DrvModbusTcp` using the installed library interface and drive
   adapter address. Use one FB instance and one `DrvDataType` for each
   drive. Match `EnhancedProfile` to the Classic or Enhanced adapter
   profile. For monitoring-only tests, set `EnableWrite := FALSE`.
   ABB documents `DrvControlModbusACS` and optional `DrvScaling` for
   projects that also control the drive from the PLC.
   [ABB ACS configuration](https://en.help.plc.abb.com/acs_drives.html) ·
   [Classic profile](https://en.help.plc.abb.com/DrvModbusTcp_ABB_drives_classic_profile.html) ·
   [Enhanced profile](https://en.help.plc.abb.com/DrvModbusTcp_ABB_drives_enhanced_profile.html)
4. Create an ST POU from [FB_AbbDriveTelemetry.st](FB_AbbDriveTelemetry.st).
   Use the qualified type from Library Manager if the library requires a
   namespace. Call the POU after `DrvModbusTcp` with the same `DriveData`.
   Set `xRxValid` from project read diagnostics. Mark the data invalid at
   startup, after a disconnect, or when values are stale.
   `ModMastErrorAct` is active for one scan when an error occurs. ABB
   defines `DriveData.xOnline` using read and write success. The telemetry
   example uses `xRxValid` for monitoring with writes disabled.
   [Diagnostics](https://en.help.plc.abb.com/DrvModbusTcp_Diagnosis.html) ·
   [DriveData structure](https://en.help.plc.abb.com/Structure_DrvDataType.html)

## Expose the telemetry buffer

Map the POU outputs to the AC500 telemetry buffer and match
[config.toml](config.toml) to the AC500 Modbus server. The table uses sample
zero-based PDU offsets.

| Offset | PLC output | Gateway alias | Representation |
| --- | --- | --- | --- |
| 100 | `wStatusWord` | `status_word` | Unsigned WORD |
| 101 | `iActual1Raw` | `actual1_raw` | Signed INT |
| 102 | `iActual2Raw` | `actual2_raw` | Signed INT |
| 103 | `wRxValid` | `rx_valid` | 1 for valid data, 0 for invalid data |

The ABB library may retain the last value when communications fail.
Check `rx_valid` before using a reading. Apply the project's mapping and
scale before converting raw actual values to rpm, torque, or another unit.
If the AC500 exposes the buffer as input registers, set `table = "input"`.
The CLI, REST API, and MCP server use the same aliases.

Run these commands from `gateway/` after setting the configuration to the
bench target.

```sh
uv run plc-gateway --config examples/abb_ac500_vsd/config.toml list
uv run plc-gateway --config examples/abb_ac500_vsd/config.toml read abb-vsd-via-ac500 status_word actual1_raw actual2_raw rx_valid
```

Compile the POU in Automation Builder. Compare valid data, signed readings,
and a disconnected link on the AC500 bench. ABB specifies RUN mode for
executing the library function blocks. The Gateway buffer mapping has
passed a local Modbus server test. The example POU still requires an AC500
compile and bench test.
[ABB library prerequisites](https://en.help.plc.abb.com/Safety_instructions_and_preconditions_to_use_drives_library.html)
