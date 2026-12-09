# DummVinci PLC Gateway

Program mandiri untuk membaca tag runtime PLC melalui CLI, REST API, dan MCP stdio. Ketiganya memakai konfigurasi, adapter, dan format hasil yang sama. Rosetta PLC menangani ekspor program, analisis semantik, dan draft migrasi secara offline.

| PLC | Adapter | Data yang dibaca |
| --- | --- | --- |
| Siemens SIMATIC | S7 TCP via python-snap7 | Variabel pada DB beralamat absolut. Untuk DB dengan optimized block access, gunakan OPC UA jika CPU dan proyek mendukungnya. |
| Siemens SIMATIC atau ABB | OPC UA via asyncua | Node ID yang diekspos server CPU atau gateway. |
| ABB AC500 | Modbus TCP via pymodbus | Input dan holding register yang dipetakan oleh proyek. |
| Rockwell ControlLogix dan CompactLogix | EtherNet/IP CIP via pycomm3 | Tag Logix pada scope controller atau program. |

Setiap operasi runtime membuka sesi lalu membaca tag yang terdaftar. Hasil dapat menjadi bukti pengujian Rosetta jika dikaitkan dengan revisi program dan skenario uji. Pengeditan source, simulasi perilaku program, pengukuran scan time, dan deployment memakai toolchain engineering PLC.

[Panduan engineering](docs/ENGINEERING.md) mencakup instalasi Windows/Linux,
registrasi kedua MCP, pemetaan tag per vendor, dan lembar penerimaan bench.
[Standar pemrograman IEC 61131-3](docs/IEC-PROGRAMMING.md) memuat struktur proyek, contoh ST, dan kriteria FAT/SAT. Jalankan perintah gateway dari folder `gateway/`.

## Jalankan demo

Gunakan Python 3.11+ dan uv.

```sh
uv sync --locked
uv run plc-gateway --config config.demo.toml list
uv run plc-gateway --config config.demo.toml read siemens-demo running speed_rpm
uv run plc-gateway --config config.demo.toml api
```

Buka dokumentasi OpenAPI di `http://127.0.0.1:3000/docs`. Dari terminal lain, panggil API dengan request berikut.

```sh
curl -fsS http://127.0.0.1:3000/v1/controllers
curl -fsS http://127.0.0.1:3000/v1/read -H 'Content-Type: application/json' -d '{"controller":"abb-demo","tags":["pressure_bar"]}'
```

Respons demo memiliki `simulated: true`. Endpoint `/health` memeriksa proses API. Operasi baca memeriksa respons controller.

## Pakai MCP

Daftarkan MCP stdio di konfigurasi klien. Ganti path sesuai hasil instalasi. Di Windows, programnya berada di `.venv/Scripts/plc-gateway.exe`.

```json
{
  "mcpServers": {
    "dummvinci-plc-gateway": {
      "command": "/path/to/plc-gateway/.venv/bin/plc-gateway",
      "args": ["--config", "/path/to/plc-gateway/config.demo.toml", "mcp"]
    }
  }
}
```

- `plc_list_controllers` menampilkan controller dan alias tag.
- `plc_read_tags` menerima `{"request":{"controller":"rockwell-demo","tags":["running","batch_count"]}}`.

## Hubungkan controller

1. Salin `config.example.toml` ke `config.local.toml`. Sisakan controller yang dipakai, lalu isi alamat, route, dan alias tag dari konfigurasi proyek. Jalankan gateway di komputer yang punya jalur jaringan ke controller tersebut.
2. Cocokkan parameter per protokol.
   - **S7 TCP** memakai nomor DB, byte offset, dan bit untuk BOOL. Konfirmasi akses baca dan pengaturan CPU dengan engineer yang memelihara proyek.
   - **Modbus TCP** memakai offset PDU berbasis nol. Cocokkan unit ID, input/holding register, dan urutan word dengan register map. Nilai diberikan sesuai encoding register. Terapkan scaling sesuai register map di aplikasi pemakai.
   - **OPC UA** memakai Node ID dari server tujuan. Untuk login, gunakan akun baca dengan `username` dan `password_env`. Isi tabel `security` dengan sertifikat klien, private key, dan sertifikat server yang dipercaya. Mode sertifikat memakai `Basic256Sha256` dengan `SignAndEncrypt`. Gunakan path sertifikat absolut pada konfigurasi MCP.
   - **CIP** memakai IP/slot atau route CIP, ditambah nama tag Logix persis seperti proyek. Adapter mengambil metadata tag saat membuka sesi. Jika ada tag `Program:`, sesi juga memuat metadata program.
3. Jalankan `uv run plc-gateway --config config.local.toml read <controller> <tag>` untuk cek pertama. Untuk REST, set `PLC_GATEWAY_API_TOKEN` di environment proses dan kirim header `Authorization: Bearer <token>` pada rute `/v1/`. API bind ke loopback secara default. Jika API diakses dari host lain, gunakan HTTPS di depan gateway.

Klien meminta alias saja. Host, route, Node ID, dan alamat register berasal dari file konfigurasi operator. Batasnya 32 alias per request dan satu pembacaan aktif per controller per proses. Status `502` menandakan kegagalan sesi. Dalam respons sukses, cek `tags[].status` karena beberapa tag bisa gagal sementara tag lain berhasil. `completed_at` adalah waktu UTC saat gateway selesai membaca. OPC UA juga membawa `source_timestamp` bila tersedia. Tag dalam satu respons bisa berasal dari scan PLC yang berbeda.

## ABB AC500 dan VSD

Gunakan [contoh PS5605-Drives](examples/abb_ac500_vsd/README.md) untuk menghubungkan VSD ABB ke AC500 V3 dan membaca telemetrinya lewat gateway. Contoh memuat POU Structured Text dan konfigurasi Modbus untuk buffer AC500.

## HMI web dan SCADA

Jalankan API dengan opsi `--hmi` dan manifest hasil builder Rosetta. Layar
ada di `/hmi` dan membaca alias yang terdaftar lewat API Gateway. Untuk
integrasi SCADA, gunakan `POST /v1/read`, status kualitas tiap tag, serta
timestamp sumber jika tersedia. Lihat [playbook HMI/SCADA](../docs/ENGINEERING-AUTOMATION.md#bangun-layar-dan-integrasikan-scada).

## Verifikasi

```sh
uv run --locked pytest -q
```

Suite menguji REST, MCP stdio, konfigurasi, dan pengembalian error. Uji integrasi memakai server protokol lokal untuk Siemens S7, Modbus TCP, dan OPC UA. Adapter CIP Rockwell diuji dengan tiruan driver pycomm3. Verifikasi terhadap model, firmware, dan proyek PLC fisik dilakukan di lokasi pemakaian.

## R&D dan lisensi

Proyek ini berada pada tahap R&D. [Panduan agen](AGENTS.md) memuat pembagian kerja dan [catatan R&D](docs/RND.md) memuat bukti uji dan target berikutnya.

Kode gateway memakai [lisensi MIT](LICENSE), mengikuti Rosetta PLC. Dependensi memakai lisensi masing-masing. Paket sumber ini membawa konfigurasi contoh dan lockfile. Distribusi yang membundel dependensi, termasuk asyncua atau library native Snap7, perlu menyertakan pemberitahuan lisensi serta memenuhi kewajiban distribusi masing-masing.
