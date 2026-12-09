# Panduan engineering Rosetta PLC dan PLC Gateway

| Dokumen | Revisi | Status |
| --- | --- | --- |
| Panduan instalasi, integrasi, dan penerimaan bench | 00, 9 Desember 2026 | R&D |

Gunakan **Rosetta PLC** untuk membaca ekspor program MELSEC, menyusun register
`[VERIFY]`, dan menghasilkan draft migrasi. Gunakan **PLC Gateway** untuk
membaca tag yang dipublikasikan oleh PLC. Kompilasi, simulasi program, dan
penerimaan mesin memakai toolchain vendor yang sesuai. Lihat [standar pemrograman IEC dan contoh ST](IEC-PROGRAMMING.md) untuk desain PLC, implementasi, migrasi, dan FAT/SAT.

## 1. Instalasi dan uji demo

Clone repo ini, lalu jalankan perintah dari root checkout Rosetta. Gateway
memerlukan Python 3.11+ dan uv. Untuk Rosetta 0.2.0, batasi MCP SDK ke seri 1.x
agar impor FastMCP sesuai dengan kode di root.

**Linux**

```bash
uv venv --python 3.12 .venv-rosetta
uv pip install --python .venv-rosetta/bin/python -e . 'mcp>=1.30,<2'
uv sync --project gateway --locked
uv run --project gateway --locked plc-gateway --config gateway/config.demo.toml list
uv run --project gateway --locked plc-gateway --config gateway/config.demo.toml read siemens-demo running speed_rpm
```

**Windows PowerShell**

```powershell
uv venv --python 3.12 .venv-rosetta
uv pip install --python .venv-rosetta/Scripts/python.exe -e . 'mcp>=1.30,<2'
uv sync --project gateway --locked
uv run --project gateway --locked plc-gateway --config gateway/config.demo.toml list
uv run --project gateway --locked plc-gateway --config gateway/config.demo.toml read siemens-demo running speed_rpm
```

Demo mengembalikan `simulated: true`, `running: true`, dan `speed_rpm: 1450`.
Gunakan dua virtual environment agar pin MCP Rosetta dan Gateway terpisah.

## 2. Registrasi MCP dan pemanggilan

Gabungkan dua entri berikut ke `mcpServers` klien. Ganti semua path dengan path
absolut di host yang menjalankan MCP. Untuk Windows, gunakan
`.venv-rosetta/Scripts/python.exe` dan `gateway/.venv/Scripts/plc-gateway.exe`.

```json
{
  "mcpServers": {
    "dummvinci-rosetta-plc": {
      "command": "/abs/rosetta/.venv-rosetta/bin/python",
      "args": ["-m", "plc_mcp.server"]
    },
    "dummvinci-plc-gateway": {
      "command": "/abs/rosetta/gateway/.venv/bin/plc-gateway",
      "args": ["--config", "/abs/rosetta/gateway/config.demo.toml", "mcp"]
    }
  }
}
```

Setelah reload MCP, pastikan Rosetta menampilkan `plc_parse_melsec` dan
`plc_flag_semantics`, sedangkan Gateway menampilkan `plc_list_controllers` dan
`plc_read_tags`. Gunakan konfigurasi demo untuk smoke test klien.

- **Rosetta**, panggil `plc_parse_melsec` dengan
  `{"params":{"program_id":"demo","source":"0 LD X0\n1 OUT Y0\n2 END"}}`.
  Teruskan ID yang sama dalam `params.program_id` ke `plc_flag_semantics`,
  `plc_device_xref`, dan `plc_generate_report`. Resolusi blocker menjadi
  bagian review engineer sebelum draft dibawa ke IDE. Perlakukan H11 sebagai
  batas keras sesuai [kebijakan safety Rosetta](../../SAFETY.md).
- **Gateway**, panggil `plc_list_controllers` dengan `{}`, lalu
  `plc_read_tags` dengan
  `{"request":{"controller":"abb-demo","tags":["pressure_bar"]}}`.
  Hasil demo yang diharapkan adalah `3.25` dengan `simulated: true`.

Jika MCP berjalan sebagai proses lokal pada host yang sama, Rosetta bisa
membaca file yang tersedia di host tersebut. Sintaks path berbeda pada patch
[Rosetta PR #5](https://github.com/dummJo/dummvinci-rosetta-plc/pull/5).
Contoh inline di atas dapat digunakan tanpa mengandalkan path file.

## 3. REST API dan konfigurasi untuk bench

Mulai API demo dari root checkout. Buka `http://127.0.0.1:3000/docs` untuk
mencoba request yang sama di Windows maupun Linux.

```bash
uv run --project gateway --locked plc-gateway --config gateway/config.demo.toml api
```

| Endpoint | Fungsi |
| --- | --- |
| `GET /health` | Status proses gateway. Validasi koneksi CPU dengan perintah baca. |
| `GET /v1/controllers` | ID controller dan daftar alias. |
| `POST /v1/read` | Baca hingga 32 alias dari satu controller. Body: `{"controller":"abb-demo","tags":["pressure_bar"]}`. |

Salin [config.example.toml](../config.example.toml) ke
`gateway/config.local.toml`. Sisakan controller bench dan ganti alamat
dokumentasi, route, dan alias dengan mapping yang disetujui. Untuk REST dengan
konfigurasi fisik, suplai `PLC_GATEWAY_API_TOKEN` dari environment proses dan
kirim sebagai Bearer token pada permintaan `/v1/`. Uji dari jaringan lab yang
berwenang. Jika API dijangkau host lain, gunakan HTTPS dan batasi akses ke
klien yang membutuhkan.

```bash
uv run --project gateway --locked plc-gateway --config gateway/config.local.toml list
uv run --project gateway --locked plc-gateway --config gateway/config.local.toml read CONTROLLER_ID TAG_ALIAS
```

Gunakan alias dari hasil `list`. `401` menunjukkan token API bermasalah,
`404` controller atau alias tidak terdaftar, `422` request tidak valid,
`429` pembacaan pada controller yang sama sedang berjalan, dan `502` kegagalan
sesi/read. Status HTTP 200 bisa memuat kegagalan per tag. Periksa
`tags[].status`, `tags[].error`, dan indikator validitas dari PLC jika ada.

`completed_at` adalah waktu selesai baca di gateway dalam UTC. OPC UA juga
dapat membawa `source_timestamp`. Beberapa tag dalam satu request mungkin
berasal dari scan PLC berbeda. Untuk aplikasi yang membutuhkan data satu scan,
tentukan kontrak snapshot di sisi PLC dan verifikasi konsistensinya.

## 4. Pemetaan dan penerimaan per vendor

| Jalur | Pemetaan yang dicatat | Penerimaan minimal di bench |
| --- | --- | --- |
| Siemens S7 TCP | CPU/firmware, rack/slot, nomor DB, offset byte/bit, dan tipe. Gunakan DB dengan alamat absolut yang diizinkan proyek. | Baca BOOL dan angka. Bandingkan dengan watch table TIA Portal. Uji satu alamat yang tidak tersedia. |
| Siemens atau ABB OPC UA | Endpoint, keamanan, Node ID, tipe, dan izin akun baca. Untuk DB Siemens optimized, gunakan tag simbolik yang dipublikasikan bila didukung. | Cocokkan nilai dan kualitas. Periksa timestamp sumber jika tersedia. Uji Node ID yang tidak tersedia. |
| ABB AC500 Modbus TCP | Unit ID, tabel input/holding, offset PDU berbasis nol, tipe, signedness, urutan word dan scaling. | Bandingkan dua nilai bertipe dengan watch list/register map. Uji register di luar mapping. |
| ABB AC500 dan VSD | AC500 V3, PS5605-Drives, versi `ABB_Drives_AC500`, drive/firmware, adapter, profil Classic/Enhanced, dan mapping buffer. | Cocokkan status word dan actual value dengan Drive Composer/watch list. Periksa `rx_valid` saat link putus dan pulih. |
| Rockwell Logix CIP | CPU/firmware, IP/slot atau route, scope tag, jenis data, dan izin baca. | Baca BOOL dan DINT dari controller scope dan program scope. Uji tag tidak tersedia dan pemulihan sesi. |

Untuk VSD ABB, ikuti [contoh integrasi DrvModbusTcp](../examples/abb_ac500_vsd/README.md).
Gunakan manual CPU, drive, dan adapter sesuai model. [ABB Drive Library](https://en.help.plc.abb.com/library_acs_dcs_drives.html) · [Rockwell Logix 5000 Data Access](https://literature.rockwellautomation.com/idc/groups/literature/documents/pm/1756-pm020_-en-p.pdf)

## 5. Bukti uji dan sign-off

Simpan catatan bench bersama dokumen engineering proyek. Isi satu baris per
skenario. Referensikan bukti menggunakan lokasi yang sesuai dengan kebutuhan
akses proyek.

| ID uji | CPU dan firmware | IDE dan revisi proyek | Adapter/profil | Alias dan tipe | Expected | Actual | PASS/FAIL/DEFERRED | Bukti dan reviewer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BENCH-01 | isi | isi | isi | isi | isi | isi | DEFERRED | isi |

Untuk kegiatan migrasi, tambahkan revisi/identitas ekspor, draft Rosetta,
register `[VERIFY]`, hasil kompilasi vendor, serta hasil FAT/cold I/O checkout
sesuai kebutuhan proyek. Untuk optimasi, simpan baseline dan skenario uji yang
sama sebelum dan sesudah. Ukur target seperti waktu scan maksimum pada
platform yang relevan dan cek kembali perilaku urutan output, timer, serta
restart. Pisahkan hasil test simulator dari penerimaan hardware.

```bash
bash scripts/verify.sh
uv run --project gateway --locked pytest -q gateway/tests
```

Status baseline dan gap perangkat fisik dicatat di [catatan R&D](RND.md).
