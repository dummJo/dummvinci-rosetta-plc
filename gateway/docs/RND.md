# R&D gateway PLC

Status awal 9 Desember 2026, WIB. Gateway 0.1.0 menyediakan pembacaan tag. Layer analisis program tetap mengikuti IR Rosetta dan hasil kompilasi di IDE vendor.

## Bukti protokol

| Jalur | Bukti baseline | Target bench |
| --- | --- | --- |
| Rockwell Logix via CIP | Tiruan driver pycomm3, termasuk batch, tag tunggal, dan kegagalan sebagian. | Buktikan route/slot pada satu ControlLogix atau CompactLogix. Uji tag scope controller dan program, nilai BOOL/DINT, dan tag hilang atau akses dibatasi. |
| Siemens S7 TCP | Server S7 lokal, pembacaan BOOL dan UINT, serta kegagalan DB hilang. | Cocokkan nilai satu DB beralamat absolut dengan watch table pada CPU uji. |
| Siemens atau ABB via OPC UA | Server lokal dengan endpoint anonim dan sesi Basic256Sha256 SignAndEncrypt. | Baca satu Node ID yang dipublikasikan. Untuk Siemens, sertakan satu tag dari DB optimized jika didukung CPU dan proyek. |
| ABB Modbus TCP | Server lokal dengan unit ID, input/holding register, float, word order, dan offset salah. | Cocokkan unit ID, offset, tipe, urutan word, scaling, dan nilai referensi pada AC500 uji. |

Mulai dari satu alias per controller. Setelah koneksi pertama, ulangi untuk nilai bertipe, tag hilang, dan pemulihan setelah koneksi putus. Catat CPU, firmware, revisi proyek, versi gateway, kondisi tes, nilai yang diharapkan, hasil aktual, serta alat referensi. Nilai runtime membantu verifikasi. Kesetaraan per scan tetap diuji lewat simulasi atau bench dengan skenario input terkontrol.
