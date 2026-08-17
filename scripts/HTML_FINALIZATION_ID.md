# Finalisasi pembaca HTML Bahasa Indonesia

Dokumen ini mengikat tahap pascapembuatan yang deterministik untuk pembaca
HTML edisi Bahasa Indonesia. Sumber PreTeXt, aset yang dihasilkan, dan hasil
pembuatan tetap menjadi otoritas isi. `finalize_html_id.py` hanya memperbaiki
keluaran yang tidak dapat dinyatakan secara andal melalui PreTeXt 2.27 dan
Runestone 8.2.5 yang dipatok oleh proyek.

## Perintah wajib

Dari akar repositori, setelah satu pembuatan `web4` yang bersih:

```powershell
..\.venv\Scripts\python.exe scripts\finalize_html_id.py output\web4 --apply
..\.venv\Scripts\python.exe scripts\finalize_html_id.py output\web4
..\.venv\Scripts\python.exe scripts\qa_html_reader_id.py output\web4
```

Perintah pertama bekerja pada salinan staging, mengaudit hasilnya, lalu
menukar direktori. Perintah kedua harus melaporkan `already-final`; perintah
ketiga adalah QA pembaca lengkap. Jangan mengemas keluaran mentah atau
melewati kedua pemeriksaan terakhir.

## Profil keluaran mentah yang diterima

Finalizer menolak keluaran yang tidak sama dengan salah satu profil yang
dikenal. Profil mentah saat ini mempunyai 553 HTML, 3.091 permalink mati,
tiga lompatan huruf indeks tanpa sasaran, 301 nilai ID ganda dalam 44 dokumen,
104 source map, 53 referensi terminal source-map, 108 arsip `.gz` yang tidak
direferensikan, 221 sidecar AppleDouble, dan 214 temuan jalur lokal yang
seluruhnya berasal dari source map. Profil interaktifnya ialah enam
ActiveCode, enam card-sort, tiga fill-in-the-blank, 60 multiple-choice, 12
Parsons, dan 65 short-answer, dengan 134 ID komponen unik.

## Transformasi yang dibatasi

Finalizer:

- menghapus hanya permalink yang sasaran fragmennya tidak ada dan menurunkan
  hanya Q/X/Y indeks tanpa sasaran menjadi teks;
- memberi sufiks hanya pada kemunculan kedua dari 301 pasangan ID ganda yang
  profil elemennya telah dipatok;
- memasang katalog Runestone `id` berisi 115 kunci ke lima chunk pemuat yang
  tepat, lalu memperbaiki 47 literal bundel yang dipatok;
- melokalkan chrome pencarian/sematan/tema, bidang jawaban, UI ActiveCode,
  card-sort, Parsons, multiple-choice, dan short-answer, termasuk label bagi
  pembaca layar;
- memberi judul/label pada redirect, QR, dan keempat iframe GeoGebra;
- menghapus hanya 53 source map beserta footer terminalnya, 108 salinan gzip
  yang tidak direferensikan, dan 221 sidecar AppleDouble;
- menolak tautan lokal yang rusak, ID ganda, jalur profil lokal, rahasia,
  source map, gzip, atau sidecar yang tersisa.

Transformasi tidak mengubah sumber terjemahan, rumus, isi latihan, data
WeBWorK, atau aset LaTeX/PreFigure.

## Saksi yang diterima pada 2026-08-17

Keluaran final DOI-bearing `output/web4`:

- 1.228 berkas; 30.393.585 byte; 553 HTML;
- tree SHA-256
  `62b91c7a314342fab5e1cb3123dbf08c8f971a4fc3ce18ec89964a2be83b574c`;
- manifest kanonis SHA-256
  `2caa42a40dce5f16d13b03c76006fdfa81a09f480733c44b724d28f6b3f7e5a9`;
- 37.754 tautan lokal dan 29.834 referensi fragmen terverifikasi;
- 204/204 SVG LaTeX, manifest SHA-256
  `430a85d99d214d83ca73d31768de9869b1b0bfb963478ef2a2bca3326f4413cc`;
- 243 representasi WeBWorK dan 66 berkas gambar dengan nol rujukan yang
  hilang;
- nol ID ganda, tautan/fragmen lokal rusak, source map, gzip, AppleDouble,
  jalur profil lokal, atau temuan rahasia kuat.

Replay baca-saja dari backup keluaran mentah menghasilkan tree SHA-256 final
yang sama persis. Audit DOM tanpa mengaktifkan kontrol atau audio memuat 36
halaman yang mempunyai komponen interaktif dan memeriksa 158 kontainer
Runestone; tidak ditemukan lagi UI, placeholder, tooltip, atau label aksesibel
berbahasa Inggris. Layanan eksternal, penskoran jarak jauh, dan keluaran audio
tidak diaktifkan dalam audit ini.

Script yang mengikat saksi ini:

- `scripts/finalize_html_id.py`: 70.442 byte, SHA-256
  `7ea112f3ae34323b9edd17f861694061f53a7b7c407ca585dafd0ce9fe8e9047`;
- `scripts/qa_html_reader_id.py`: 30.692 byte, SHA-256
  `2e83c67ad6e26ac5a20677667ff4cf4d74ed0feaa2e1d6bc2673a22d4646c81b`.

Selisih 95 byte terhadap saksi CP0008 adalah satu baris DOI terbitan yang
ditambahkan melalui sumber kolofon sebelum pembuatan ulang. Profil transformasi
mentah, seluruh jumlah perubahan mekanis, dan permukaan interaktif tetap sama.

Backup mentah/staging dan server HTTP lokal adalah bukti sementara, bukan
bagian pembaca publik. Pertahankan backup mentah sampai paket rilis lolos
verifikasi; setelah itu hapus hanya direktori backup yang dinamai tepat dan
hentikan hanya proses server lokal yang dibuat untuk audit ini.
