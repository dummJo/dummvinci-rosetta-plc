# ABB AC500 V3 dan VSD

Gunakan **PS5605-Drives** dengan library **ABB_Drives_AC500** pada AC500 V3. ABB menyertakan library ini di Automation Builder 2.2 atau lebih baru. Untuk proyek AC500 V2, paket yang dicatat ABB adalah **PS553-Drives**, dengan nama function block yang berbeda. [Pemasangan Automation Builder](https://en.help.plc.abb.com/library_acs_dcs_drives_installation.html) · [Perbandingan V2/V3](https://en.help.plc.abb.com/Comparison_of_V2_and_V3_drives_library.html)

```text
VSD ABB / adapter Modbus TCP
  ↔ DrvModbusTcp (di AC500)
  → DriveData
  → FB_AbbDriveTelemetry
  → buffer Modbus server AC500
  → PLC Gateway (CLI, REST, MCP)
```

## Hubungkan VSD ke AC500

1. Cocokkan model CPU, versi Automation Builder, firmware drive, dan adapter dengan dokumentasi ABB. Untuk ACS via Modbus TCP, ABB mencantumkan Ethernet onboard AC500 dan adapter FENA-01/11/21 atau FMBT-21. Cakupan aktual bergantung pada kombinasi model, firmware, dan adapter. Jika proyek memerlukan device description, ambil file yang cocok dari ABB Library. [Prasyarat Modbus TCP](https://en.help.plc.abb.com/Modbus_TCP_preconditions.html) · [Matriks uji ABB](https://en.help.plc.abb.com/Compatibility.html) · [Device description ABB](https://library.abb.com/r?cid=9AAC113393&dkg=dkg_software)
2. Di proyek AC500 V3, buka **Library Manager → Add Library**, lalu pilih `ABB_Drives_AC500` dari instalasi Automation Builder. Catat versi library yang di-resolve bersama versi CPU, firmware, dan adapter. Binary library ABB dipasang dari distribusi vendor. [Library Manager](https://en.help.plc.abb.com/Search_for_libraries_and_add_libraries.html) · [Persyaratan perangkat](https://en.help.plc.abb.com/Hardware_and_software_requirement.html)
3. Konfigurasikan `DrvModbusTcp` sesuai interface library yang terpasang dan alamat adapter VSD. Gunakan satu instance dan satu `DrvDataType` per drive. Cocokkan `EnhancedProfile` dengan profil Classic atau Enhanced di adapter. Untuk percobaan monitoring, set `EnableWrite := FALSE` secara eksplisit. Untuk proyek yang juga mengontrol drive, ABB mendokumentasikan `DrvControlModbusACS` dan opsi `DrvScaling` pada sisi PLC. [Skema ACS ABB](https://en.help.plc.abb.com/acs_drives.html) · [Classic](https://en.help.plc.abb.com/DrvModbusTcp_ABB_drives_classic_profile.html) · [Enhanced](https://en.help.plc.abb.com/DrvModbusTcp_ABB_drives_enhanced_profile.html)
4. Buat POU ST dari [FB_AbbDriveTelemetry.st](FB_AbbDriveTelemetry.st). Jika library memakai namespace wajib, gunakan nama tipe lengkap (dengan namespace) yang ditampilkan di Library Manager. Panggil POU sesudah `DrvModbusTcp` dengan `DriveData` yang sama. Isi `xRxValid` dari diagnostik pembacaan proyek, dengan kondisi invalid saat startup, komunikasi putus, atau nilai kedaluwarsa. `ModMastErrorAct` hanya aktif satu siklus saat terjadi error. ABB mendeskripsikan `DriveData.xOnline` dengan syarat keberhasilan baca dan tulis, sehingga contoh ini memakai input validitas terpisah untuk monitoring baca saja. [Diagnostik ABB](https://en.help.plc.abb.com/DrvModbusTcp_Diagnosis.html) · [Struktur DriveData](https://en.help.plc.abb.com/Structure_DrvDataType.html)

## Publikasikan ke gateway

Map output POU ke buffer telemetri PLC dan sesuaikan [config.toml](config.toml) dengan Modbus server **AC500**. Offset di bawah adalah contoh PDU berbasis nol yang dipilih untuk buffer PLC.

| Offset contoh | Output PLC | Alias | Interpretasi |
| --- | --- | --- | --- |
| 100 | `wStatusWord` | `status_word` | WORD tanpa tanda |
| 101 | `iActual1Raw` | `actual1_raw` | INT bertanda |
| 102 | `iActual2Raw` | `actual2_raw` | INT bertanda |
| 103 | `wRxValid` | `rx_valid` | 1 jika data valid, 0 jika invalid |

Library ABB bisa mempertahankan nilai terakhir saat komunikasi terganggu. Gunakan `rx_valid` untuk menentukan apakah nilai bisa dipakai. Raw actual value baru boleh dikonversi ke rpm, torsi, atau satuan lain setelah mapping dan skala drive dikonfirmasi. Jika PLC memublikasikan buffer sebagai input register, ubah `table` menjadi `input`. Kontrak ini memakai pembacaan Modbus biasa, sehingga alias yang sama tersedia di REST dan MCP.

```sh
uv run plc-gateway --config examples/abb_ac500_vsd/config.toml list
uv run plc-gateway --config examples/abb_ac500_vsd/config.toml read abb-vsd-via-ac500 status_word actual1_raw actual2_raw rx_valid
```

Verifikasi POU di Automation Builder dan cocokkan data valid, nilai bertanda, dan kondisi link terputus dengan bench AC500. ABB mendokumentasikan bahwa FB library berjalan dalam mode RUN PLC. Gateway dan pemetaan buffer diuji terhadap server Modbus lokal. POU contoh masih perlu dikompilasi dan diuji pada proyek AC500. [Prasyarat library ABB](https://en.help.plc.abb.com/Safety_instructions_and_preconditions_to_use_drives_library.html)
