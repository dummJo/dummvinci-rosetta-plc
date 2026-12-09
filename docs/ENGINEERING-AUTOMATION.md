# Playbook otomasi PLC, HMI, dan SCADA

**Revisi 01 · R&D**

## Data yang harus disiapkan

| Input | Asal | Penggunaan |
| --- | --- | --- |
| Rutin standar dan deklarasi tag | Ekspor teks, narasi kontrol, I/O list | Buat atau konversi body portabel. |
| Target CPU, firmware, IDE, dan library | Engineering basis proyek | Tentukan tipe, scope, task, dan tahap penerimaan. |
| Controller ID, alias runtime dan tag proyek | Konfigurasi Gateway dan register map | Hubungkan layar/SCADA ke nilai aktual. |
| Startup, recovery, expected result dan batas scan | Spesifikasi kontrol dan lembar bench | Uji sebelum dan sesudah perubahan. |

## Pilih jalur

1. **Rutin baru atau konversi ST ringan.** Gunakan
   [contoh proyek](../samples/engineering/pump_status.json). Tentukan
   `schema_version: 1`, `scope: "standard_process"`, nama, `source`,
   dan daftar `tags` bertipe. `source` menentukan format body input
   (`siemens`, `abb`, atau `rockwell`), sedangkan output selalu mencakup
   ketiga vendor. Isi body dengan satu assignment tiap baris. Siemens
   memakai prefix `#` untuk setiap simbol lokal. ABB/Logix memakai
   simbol biasa. Logix memakai literal DINT desimal.
2. **Migrasi MELSEC.** Ambil text list lalu panggil analis legacy.
   Gunakan xref dan register `[VERIFY]` sebagai dasar pemetaan
   semantik. Pertahankan identitas rung/step sumber. [Jalur MELSEC](MELSEC-MIGRATION.md)
3. **Format atau logika lain.** Untuk LD, FBD, SFC, timer, latch, retensi,
   PID, komunikasi vendor, safety, dan binary proyek, catat kebutuhan
   dan sumber di register review. Tentukan implementasi dan uji di IDE
   target sesuai [panduan IEC](../gateway/docs/IEC-PROGRAMMING.md).

## Kontrak builder

`tags` berisi `name`, `type` (`BOOL` atau `DINT`), dan `role`
(`input`, `output`, atau `temp`). Setiap tag output ditulis satu kali.
Data sementara wajib ditulis sebelum dibaca. Daftar assignment dievaluasi
sesuai urutan source pada setiap scan, tanpa state yang dipertahankan.

| Bentuk | Aturan |
| --- | --- |
| Assignment langsung | Tipe source dan target sama. Literal `TRUE`/`FALSE` dan DINT bertanda didukung. |
| `NOT`, `AND`, `OR`, `XOR` | Operasi Boolean. Gunakan temp untuk ekspresi bertingkat. |
| `=`, `<>`, `<`, `<=`, `>`, `>=` | Hasil BOOL. Kesetaraan menerima tipe yang sama. Pembandingan berurutan memakai DINT. |
| Baris di luar grammar, nama ganda, write input, atau output tanpa assignment | Builder berhenti dengan penyebab. Tidak ada draft hasil validasi yang gagal. |

Panggil `plc_build_engineering_project` dengan `{"project": {...}}`.
MCP mengembalikan nama dan isi file tanpa menulis ke disk. Untuk build
yang bisa diulang di CI, jalankan `rosetta-engineering SPEC --output DIR`
ke direktori baru. Simpan spec, diff, dan versi generator dalam review
proyek. Validator H11 memakai penanda umum pada nama/label dan deklarasi
cakupan hasil review engineer. Nama yang lolos pemeriksaan tidak membuktikan
bahwa fungsi bebas dari kebutuhan safety.

### Bawa ke IDE vendor

| File | Langkah di workstation engineering |
| --- | --- |
| `siemens.scl` | Tambah sebagai SCL external source di TIA Portal, generate blok, sesuaikan atribut CPU/akses, sambungkan instance ke OB, lalu compile. |
| `abb.st` | Buat FB ST pada Automation Builder. Salin deklarasi dan body ke bagian yang sesuai, sambungkan instance ke program yang dijadwalkan task, lalu build. |
| `rockwell.st` | Buat tag scope program atau controller dari `tags.csv`, buat ST routine di Studio 5000, tempel body, lalu panggil rutin sekali dari jalur eksekusi yang tepat dan jalankan Verify. |
| `tags.csv` | Inventaris deklarasi untuk review dan pembuatan tag. Kolom role menandai fungsi logis tag. Engineering target menentukan scope, koneksi I/O, dan jadwal task. |

## Bangun layar dan integrasikan SCADA

Tambahkan `display` pada spec. Isi controller, judul, dan maksimal 32 widget.
Setiap widget menunjuk tag `input` atau `output` dan satu alias Gateway.
`alarm_when` menerima `"true"` atau `"false"` pada tag BOOL. Field
`unit` adalah label tampilan. Scaling ditentukan dari kontrak proyek.

1. Buat binding dari `hmi-bindings.csv`. Gunakan
   [konfigurasi Gateway](../gateway/config.example.toml) untuk memilih
   S7 TCP, OPC UA, Modbus TCP, atau Logix CIP. Isi alamat dan tipe dari
   pemetaan proyek. Untuk lab gunakan satu tag terverifikasi dulu.
2. Jalankan `plc-gateway --config CONFIG api --hmi hmi.json`, lalu buka
   `/hmi`. Dengan target fisik, isi token API melalui input pada halaman
   saat diminta. Token dipakai dalam sesi halaman. Layar menunjukkan
   data simulator, status baca, alarm Boolean aktif, dan waktu sampel.
3. Untuk **SCADA kustom**, gunakan skema di `/docs` dan
   `POST /v1/read`. Periksa `tags[].status`, kualitas dari PLC, dan
   waktu sumber bila tersedia. Aplikasi pemakai menetapkan batas
   kedaluwarsa dan kebijakan histori. Polling sekitar dua detik pada
   HMI demo tidak mewakili periode scan PLC.
4. Untuk **WinCC, ABB Panel Builder 600, dan FactoryTalk View**, gunakan
   inventaris binding sebagai basis pembuatan tag dan layar di editor
   vendor. Pilih driver yang didukung oleh panel/SCADA dan CPU. Verifikasi
   mapping, jaringan, akses, alarm, dan skala di bench. Jangan memperlakukan
   inventaris CSV sebagai format impor native.

Sebelum menyerahkan paket, jalankan tes Rosetta/Gateway dan catat 1 skenario
berhasil serta 1 kondisi data tidak tersedia. Simpan hasil compile/bench
secara terpisah dari hasil uji simulator. Untuk migrasi, tambahkan bukti
perilaku baseline dan versi hasil pada skenario uji yang sama.
