# PLC Gateway R&D record

Baseline recorded on 2026-12-09 for Gateway 0.1.0. The tests below cover
runtime tag reads. Use the Rosetta IR and vendor IDE results to assess
program behavior.

| Interface | Baseline evidence | Open bench check |
| --- | --- | --- |
| Rockwell Logix CIP | Mocked pycomm3 driver for batch reads, single reads, and partial failure. | Confirm route and slot on a ControlLogix or CompactLogix. Read controller- and program-scoped BOOL and DINT tags. Check missing tags or denied read access. |
| Siemens S7 TCP | Local S7 server with BOOL and UINT reads and a missing data block. | Compare an absolutely addressed data block against a watch table on the test CPU. |
| Siemens or ABB OPC UA | Local server with anonymous access and a `Basic256Sha256` session using `SignAndEncrypt`. | Read a published node. On Siemens, include a tag from an optimized data block if the CPU and project support it. |
| ABB Modbus TCP | Local server with unit ID, input and holding registers, float decoding, word order, and an invalid offset. | Compare unit ID, offset, type, word order, scaling, and value against the AC500 reference. |

Start with one alias per controller. After the first read, test a typed
value, a missing tag, and recovery after a disconnect. Record CPU,
firmware, project revision, Gateway version, test conditions, expected
value, observed value, and the reference tool. Verify scan-by-scan
equivalence in simulation or on the bench with controlled inputs.
