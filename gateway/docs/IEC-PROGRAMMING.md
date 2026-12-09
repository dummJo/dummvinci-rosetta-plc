# Standar kerja pemrograman PLC IEC 61131-3

**Revisi 00 · 9 Desember 2026 · R&D**

Panduan internal ini mengikuti praktik engineering yang menekankan spesifikasi
tertulis, keterlacakan, pemeriksaan antarmuka, dan penerimaan berbasis bukti.
Sebelum proyek dimulai, sepakati edisi standar, persyaratan pelanggan, dan aturan
site. Acuan dapat mencakup DIN EN IEC 61131-3 untuk bahasa PLC, DIN EN 60204-1
untuk perlengkapan listrik mesin, serta IEC 61508, IEC 62061, atau EN ISO 13849
untuk fungsi yang memang masuk lingkup keselamatan. Engineering safety mengikuti
lifecycle dan toolchain yang ditetapkan untuk proyek, termasuk batas H11
[Rosetta](../../SAFETY.md).

## 1. Bekukan basis desain

1. Catat model CPU, firmware, versi IDE, lisensi, bus, topologi, serta revisi GSDML,
   EDS, ESI, dan library bila digunakan.
2. Susun narasi kontrol, mode dan otoritas operator, urutan operasi, kondisi
   startup/restart, daftar I/O, matriks sebab-akibat, alarm, dan perilaku saat
   data hilang. Tetapkan sumber nilai, satuan, range, skala, dan validitas.
3. Untuk tiap fungsi, tulis ID kebutuhan dan kriteria uji observabel.
   Pisahkan persyaratan kontrol standar dan keselamatan sejak desain.
4. Catat asumsi atau data yang hilang dalam register `[VERIFY]`, bersama
   pemilik keputusan dan dampaknya terhadap desain atau commissioning.

## 2. Pilih bahasa dan struktur

| Bahasa | Pemakaian yang sesuai | Perhatian saat implementasi |
| --- | --- | --- |
| ST atau SCL Siemens | State machine, perhitungan, array, protokol, dan parsing. | Tulis keputusan dan konversi secara eksplisit. Uji batas numerik dan prioritas transisi. |
| LD atau LAD | Jalur logika bit yang perlu ditelusuri engineer lapangan. | Satu penulis untuk tiap coil. Periksa urutan network, set/reset, dan scan awal. |
| FBD | Aliran sinyal seperti scaling, filter, dan komposisi FB. | Periksa urutan eksekusi, tipe, initial value, dan enable setiap blok. |
| SFC atau GRAPH | Sequence bertahap dengan langkah dan transisi yang perlu divisualkan. | Dokumentasikan cabang, abort/reset, langkah paralel, dan timeout. Periksa dukungan target. |
| IL atau AWL/STL legacy | Pembacaan, audit, dan migrasi program lama. | Pertahankan semantik akumulator, jump, latch, first scan, timer, dan retensi. Catat fitur yang memerlukan redesign. |

| Bagian | Tanggung jawab |
| --- | --- |
| Task / OB / program entry | Menetapkan periode, prioritas, urutan panggilan, dan kepemilikan data. |
| I/O dan komunikasi | Memetakan perangkat fisik ke data bertipe, satuan, dan validitas. Mengelola status komunikasi dan kualitas. |
| Device FB | Satu instance per perangkat. Mengolah permintaan, permissive, status, dan diagnosis perangkat standar. |
| Sequence | Menjalankan transisi, timeout, recovery, dan abort proses. |
| Interface HMI/SCADA | Memisahkan perintah, status, alarm, dan konfigurasi. Publikasikan status runtime yang dibutuhkan Gateway. |
| Output mapping | Menjadi titik penulisan output standar. Tetapkan prioritas mode dan pemilik setiap keluaran. |

Untuk ABB gunakan task, PRG, FB, FUN, GVL/DUT sesuai Automation Builder.
Untuk Siemens petakan OB, FB/instance DB, FC dan PLC data type. Untuk Rockwell
petakan task, program, routine, AOI, dan UDT. Verifikasi perbedaan representasi
timer, data, scope, serta retensi sebelum menerapkan pola yang sama lintas vendor.

## 3. Aturan implementasi

- **Deklarasi.** Gunakan tipe eksplisit dan nama yang terbaca. Tambahkan satuan
  atau jelaskan bahwa nilai masih raw. Gunakan interface terstruktur untuk
  command, status, dan diagnosis pada perangkat yang kompleks.
- **Scan dan task.** Panggil FB stateful sesuai periodenya. Susun urutan
  read → normalisasi → logika → publish. Tetapkan satu penulis untuk data
  bersama. Bila task berbeda perlu snapshot konsisten, gunakan mekanisme
  transfer yang didukung target dan uji saat beban maksimum.
- **Mode dan prioritas.** Buat tabel otoritas manual, auto, remote, dan service.
  Tetapkan syarat perpindahan mode, reset, ack, permissive, dan prioritas bila
  beberapa permintaan datang dalam scan yang sama.
- **State dan restart.** Gunakan enum serta daftar transisi yang dapat diuji.
  Definisikan perilaku first scan, cold/warm restart, kehilangan komunikasi,
  dan pemulihan. Pilih retensi per data dengan alasan, termasuk perilaku ketika
  versi DB berubah.
- **Timer dan data.** Gunakan tipe `TIME` serta unit terdokumentasi. Untuk
  analog, tentukan signedness, word order, range, saturasi, dan respons ketika
  sensor invalid. Uji min/max, nilai negatif, overflow, dan stale data.
- **Diagnostik.** Catat sumber error, validitas, dan arti reset. Bedakan status
  proses, status perangkat, status komunikasi, dan kualitas telemetri.
- **I/O nyata.** Cocokkan mapping dengan gambar, I/O list, dan tipe sinyal.
  Gunakan prosedur commissioning site untuk verifikasi kanal dan fieldbus.

## 4. Contoh ST berurutan

[Enum state](../examples/iec61131/E_DemoBatchState.st) dan
[FB_DemoBatch](../examples/iec61131/FB_DemoBatch.st) adalah sequence simulator
tanpa I/O fisik. Buat DUT/enum dan FB di IDE target, salin deklarasi dan
implementasi ke bagian yang sesuai, lalu panggil satu instance setiap scan.
Isi `xSimulatedStepComplete` melalui test harness proyek. Periksa nama enum
dan aturan terminasi POU sesuai editor vendor.

| ID | Kondisi awal dan aksi | Hasil yang diharapkan |
| --- | --- | --- |
| ST-01 | CPU mulai dengan Start sudah tinggi. | State tetap Idle. |
| ST-02 | Setelah Start rendah, berikan tepi naik dengan permissive dan data valid. | Running dan Busy. |
| ST-03 | Complete dan invalid terjadi pada scan Running yang sama. | Interrupted menang atas Complete. |
| ST-04 | Complete valid dari Running. | Complete dan Done sampai reset dengan Start rendah. |
| ST-05 | Reset ditekan saat Start masih tinggi di Complete atau Interrupted. | State tetap. Setelah reset dengan Start rendah, kembali Idle. |
| ST-06 | Setelah kembali Idle, Start tinggi dengan indikator Complete lama masih aktif. | Tetap Idle. Mulai ulang melalui tepi Start baru setelah indikator lama rendah. |

Untuk integrasi perangkat nyata, mulai dari kontrak Device FB dan keputusan
mode proyek. Untuk komunikasi ACS ABB, gunakan
[contoh PS5605-Drives](../examples/abb_ac500_vsd/README.md). Contoh ST simulator
perlu dikompilasi dan dijalankan di IDE target sebelum dipakai sebagai baseline.

## 5. Alur perubahan, migrasi, dan penerimaan

| Gate | Bukti penerimaan |
| --- | --- |
| G0 — Desain | Spesifikasi, I/O list, cause-effect, arsitektur task, daftar versi, acceptance criteria, dan review kebutuhan keselamatan. |
| G1 — Implementasi | Requirement ↔ POU ↔ test, code review, backup source, diff, serta hasil kompilasi pada IDE/CPU target. |
| G2 — Verifikasi offline | Skenario normal dan abnormal, startup/restart, timer, kehilangan komunikasi, mode, dan rekonsiliasi register `[VERIFY]`. |
| G3 — FAT / bench | Bukti fungsi standar, range I/O, worst-case waktu scan di kondisi yang ditetapkan, diagnostics, dan pemulihan. |
| G4 — SAT / handover | Cold I/O checkout dan uji lapangan sesuai prosedur site, baseline as-built, rollback, open items, serta tanda terima pemilik/fungsi engineering. |

Untuk migrasi, jalankan Rosetta dari ekspor versi lama, pertahankan
id/step asal, dan review ketidaksesuaian sebelum mengubah program. Untuk
optimasi, bandingkan baseline dengan perubahan menggunakan skenario dan alat
yang sama. Telusuri hasil ke kondisi input dan versi program. Nilai Gateway
menjadi bukti observasi runtime. Kesetaraan perilaku per scan tetap diperiksa
di simulator atau platform target.

Gunakan [panduan integrasi](ENGINEERING.md) untuk instalasi CLI/REST/MCP,
matriks vendor, format lembar bench, dan pemanggilan kedua server.
