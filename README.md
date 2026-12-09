# DummVinci Rosetta PLC

**Pemrograman PLC, konversi rutin, komunikasi, dan HMI/SCADA**

Rosetta **0.3.0** · PLC Gateway **0.2.0** · MIT · R&D

Rosetta menghasilkan artefak engineering yang bisa ditelusuri dari source dan
diverifikasi di IDE vendor. PLC Gateway membaca tag runtime untuk monitoring
dan integrasi. Keduanya dapat dipanggil oleh AI lewat MCP atau dijalankan dari
terminal.

## Cakupan saat ini

| Kebutuhan | Yang tersedia | Verifikasi di target |
| --- | --- | --- |
| **Pemrograman Siemens** | Draft blok SCL untuk TIA Portal dari spesifikasi rutin bertipe. | Generate blok di TIA Portal, sambungkan ke OB, lalu compile dan uji. |
| **Pemrograman ABB** | Draft FB Structured Text untuk AC500 V3/Automation Builder. Termasuk contoh telemetri AC500–VSD ABB. | Tambahkan POU, hubungkan ke task, petakan I/O, lalu compile dan uji. |
| **Pemrograman Allen-Bradley / Rockwell** | Draft rutin Logix ST dan inventaris tag bertipe untuk Studio 5000. | Buat tag dan rutin pada scope yang benar, lalu verifikasi di Studio 5000. |
| **Konversi Siemens ↔ ABB ↔ Rockwell** | Rutin ST/SCL sederhana berisi assignment bertipe BOOL/DINT, operasi Boolean, dan pembandingan. Tipe, simbol dan urutan assignment diverifikasi. | Uji hasil sebelum/sesudah pada input dan kondisi startup yang sama. |
| **Migrasi Mitsubishi MELSEC** | Baca ekspor IL GX Developer/GX Works, xref, register `[VERIFY]`, draft ABB ST/PLCopen, dan seed Siemens SCL. | Tinjau semantik, kompilasi dan uji I/O di toolchain vendor. |
| **Komunikasi PLC** | Siemens S7 TCP dan OPC UA, ABB Modbus TCP dan OPC UA, dan Rockwell Logix CIP. Gateway menyediakan HTTP, CLI, dan MCP baca-saja. | Cocokkan alamat, akses, tipe, firmware, unit, scaling, dan nilai referensi. |
| **HMI dan SCADA** | HMI web baca-saja dari manifest, inventaris binding CSV, status alarm Boolean aktif, dan REST API untuk aplikasi monitoring. | Hubungkan alias ke tag aktual. Gunakan tool HMI vendor untuk proyek WinCC, Panel Builder 600, atau FactoryTalk View. |

Cakupan konversi portabel adalah **body rutin yang dipilih**, dengan deklarasi
tag dari engineer. Format proyek vendor seperti `.apXX`, `.acd`, dan
`.project`, serta LD/FBD/SFC, timer, retensi, blok komunikasi, dan perpindahan
task memerlukan workflow migrasi tersendiri. HMI menampilkan kondisi alarm saat
ini. Historian, acknowledgement, kontrol operator, serta format proyek HMI
vendor berada di toolchain target.

## Coba dari satu contoh

Dari root checkout, jalankan kompilasi offline dan buka HMI dengan data simulasi.

```bash
uv venv --python 3.12 .venv-rosetta
uv pip install --python .venv-rosetta/bin/python -e .
mkdir -p build
.venv-rosetta/bin/rosetta-engineering samples/engineering/pump_status.json --output build/pump
uv sync --project gateway --locked
uv run --project gateway --locked plc-gateway --config samples/engineering/gateway.demo.toml api --hmi build/pump/hmi.json
```

Di Windows buat `build` dengan `New-Item -ItemType Directory -Force build`, lalu gunakan
`.venv-rosetta/Scripts/python.exe` dan `.venv-rosetta/Scripts/rosetta-engineering.exe`.
HMI tersedia di `http://127.0.0.1:3000/hmi`, REST API di
`http://127.0.0.1:3000/docs`. Konfigurasi ini hanya memuat data sintetis.
Output CLI mencakup tiga draft PLC, `tags.csv`, `hmi.json`, dan
`hmi-bindings.csv`.

## Panggil dari AI

| Tujuan | Server dan tool |
| --- | --- |
| Buat atau konversi rutin portabel dan hasilkan kontrak HMI | Rosetta · `plc_build_engineering_project`, dengan JSON `{"project": {...}}`. |
| Analisis ekspor MELSEC | Rosetta · `plc_parse_melsec` → `plc_flag_semantics`, `plc_device_xref`, `plc_generate_report`. |
| Baca tag runtime | Gateway · `plc_list_controllers` → `plc_read_tags`, dengan `{"request":{"controller":"...","tags":["..."]}}`. |

[Playbook engineering dan kontrak otomasi](docs/ENGINEERING-AUTOMATION.md)
menentukan input, hasil, batas konversi, dan gate review. [Panduan instalasi
kedua MCP](gateway/docs/ENGINEERING.md), [standar pemrograman IEC dan
FAT/SAT](gateway/docs/IEC-PROGRAMMING.md), serta [contoh ABB Drive
Library](gateway/examples/abb_ac500_vsd/README.md) menyediakan prosedur per
tahap.

## Review, uji, dan serah terima

1. Bekukan revisi source, I/O list, model CPU, firmware, IDE dan library.
2. Kaitkan setiap tag ke alamat sumber, tipe, unit, scaling, dan nilai
   referensi. Simpan ketidakpastian di register `[VERIFY]`.
3. Kompilasi di IDE vendor. Bandingkan perilaku dengan baseline untuk setiap
   skenario normal, abnormal, startup dan recovery. Ukur scan time sebelum
   dan sesudah bila tujuan proyek adalah optimasi.
4. Catat hasil simulator, bench, FAT/SAT, dan cold I/O checkout sesuai
   kebutuhan proyek. H11 dan fungsi keselamatan mengikuti
   [jalur engineering safety](SAFETY.md).

```bash
bash scripts/verify.sh
uv run --project gateway --locked pytest -q gateway/tests
```

Tes mencakup konversi rutin portabel, MCP, HMI/REST, simulasi protokol
S7/Modbus/OPC UA dan tiruan driver Logix. Kompilasi vendor dan uji CPU fisik
dicatat terpisah. [Referensi migrasi MELSEC](docs/MELSEC-MIGRATION.md) dan
[status fitur](feature_list.json) menyimpan detail serta hasil yang tersedia.
