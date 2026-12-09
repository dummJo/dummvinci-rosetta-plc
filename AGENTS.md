# DummVinci Rosetta PLC

Ikuti [README](README.md) untuk cakupan saat ini dan
[playbook engineering](docs/ENGINEERING-AUTOMATION.md) untuk kontrak AI.
Panduan ini melengkapi [instruksi Rosetta](CLAUDE.md) dan
[instruksi Gateway](gateway/AGENTS.md).

- Gunakan tool Rosetta yang sesuai dengan tipe source. Untuk rutin IEC portabel,
  isi schema 1 dan lampirkan tipe tag. Laporkan konstruksi yang tidak didukung
  dan pertahankan jejak kebutuhan sumber.
- Simpan konfigurasi contoh dan fixture sintetis di repo. Gunakan konfigurasi
  operator untuk koneksi fisik dan alias yang sudah diperiksa.
- Pisahkan draft source, hasil kompilasi IDE vendor, dan bukti bench. Bukti
  simulasi Gateway hanya mendukung hasil uji komunikasi dan tampilan.
- Jalankan `bash scripts/verify.sh` dan
  `uv run --project gateway --locked pytest -q gateway/tests` sebelum serah terima.
