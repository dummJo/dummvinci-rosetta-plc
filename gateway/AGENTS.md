# DummVinci PLC Gateway

Mulai dari [README](README.md) dan [catatan R&D](docs/RND.md). Gateway menangani pembacaan tag runtime melalui CLI, REST, dan MCP. Rosetta dan IDE vendor menangani source program dan verifikasi logika. Gunakan konfigurasi demo atau fixture sintetis untuk uji otomatis.

## Pembagian kerja

- **Koordinator** membekukan baseline, menentukan ruang lingkup data dan tes penerimaan, membagi tugas, dan memutuskan integrasi. Catat baseline memakai commit jika sudah ada Git, atau checksum paket.
- **Scanner** membaca source, konfigurasi contoh, dan hasil uji. Laporkan temuan dengan path, langkah reproduksi, dan implikasi. Pertahankan peran baca saja.
- **Editor** mengerjakan satu perubahan terdefinisi dalam checkout terpisah. Gunakan satu worktree per penulis pada baseline Git yang sama ketika repo tersedia.
- **Verifier** menjalankan ulang pemeriksaan dari patch atau paket, menguji kegagalan yang relevan, dan mencatat sendiri bukti reproduksi.

Orca adalah control plane pilot DummVinci. Desktop Commander adalah jalur file dan proses pada host yang berwenang. Catat kesiapan adapter secara terpisah dari login, kuota, hasil dispatch, dan hasil uji. Mulai dari satu tugas sintetis dan satu worker per provider. Ikuti batas pengeluaran pilot DummVinci.

## Kontrak tugas

Isi baseline, provider, peran, tujuan, path milik worker, data yang boleh dipakai, tes penerimaan, dan format hasil sebelum dispatch. Catat ID dispatch dan status terminal jika tersedia. Gunakan satu penulis per path. Di akhir tugas, serahkan diff atau temuan, hasil perintah, kondisi yang belum teruji, dan versi runtime.

Uji otomatis memakai server protokol lokal atau driver tiruan. Uji PLC fisik dijalankan sebagai aktivitas bench terpisah dengan konfigurasi dan izin lab yang spesifik. Simpan kredensial, konfigurasi site, dan tag pelanggan di lokasi operator yang sesuai. Untuk rilis, jalankan `uv run --locked pytest -q` dari isi paket sumber dan cek metadata lisensi pada wheel.
