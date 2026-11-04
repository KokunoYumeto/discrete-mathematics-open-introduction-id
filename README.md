# Matematika Diskret: Sebuah Pengantar Terbuka — terjemahan Bahasa Indonesia

Terjemahan Bahasa Indonesia yang lengkap dari *Discrete Mathematics: An Open Introduction*, edisi keempat, karya Oscar
Levin: tujuh bab dengan latihan, petunjuk dan penyelesaian terpilih, diagram, kode Python dan Sage, GeoGebra, serta 243
latihan WeBWorK, sebagai pembaca HTML interaktif, PDF, dan sumber PreTeXt.

## Cara pembuatan

Terjemahan dikerjakan oleh AI: OpenAI Codex gpt-5.6-sol, Ultra, dari sumber bahasa Inggris pada commit
[`82336dc8`](https://github.com/oscarlevin/discrete-book/tree/82336dc87d77c3f18d2cdbc8ec1e74eb3ba38799) repositori `oscarlevin/discrete-book`. Struktur PreTeXt, matematika, latihan, petunjuk, penyelesaian,
WeBWorK, kode, dan fitur aksesibilitas dipertahankan. Log pemeriksaan ada di arsip provenans rilis.

## Status

Edisi lengkap, versi 2026.08.17. PDF (613 halaman) tidak memiliki struktur tag; pembaca yang memakai teknologi bantu
sebaiknya menggunakan HTML. Layanan penskoran dan komputasi eksternal tidak diaktifkan dalam pemeriksaan rilis, dan
ketersediaannya bergantung pada penyedianya. Masih mungkin ada kesalahan.

## Isi

- [Pembaca HTML interaktif](https://kokunoyumeto.github.io/discrete-mathematics-open-introduction-id/), titik awal
  utama, dengan antarmuka Bahasa Indonesia.
- [Rilis v2026.08.17](https://github.com/KokunoYumeto/discrete-mathematics-open-introduction-id/releases/tag/v2026.08.17): [PDF pembaca](https://github.com/KokunoYumeto/discrete-mathematics-open-introduction-id/releases/download/v2026.08.17/00_MATEMATIKA_DISKRET_EDISI_KEEMPAT_BAHASA_INDONESIA_READER.pdf),
  arsip HTML, sumber yang dapat disunting, arsip provenans, manifes, dan `SHA256SUMS`.
- [Rilis backend-v1](https://github.com/KokunoYumeto/discrete-mathematics-open-introduction-id/releases/tag/backend-v1): backend modular netral-lokal (163.583 rekaman dalam 32 tabel) dengan skema
  dan proyeksi CSV.
- Di repositori: sumber PreTeXt (`project.ptx`, `source/`), latihan WeBWorK (`webwork/`), aset, skrip, dan `backend/`.

## Membangun dari sumber

Lingkungan yang diterima memakai PreTeXt 2.27.0, sebagaimana dipatok di `requirements.txt`.

```powershell
python -m pip install -r requirements.txt
pretext build print
pretext build web4
python scripts/finalize_html_id.py output/web4 --apply
python scripts/finalize_html_id.py output/web4
python scripts/qa_html_reader_id.py output/web4
```

Representasi WeBWorK dan aset LaTeX yang dibekukan disertakan agar hasil terbitan dapat direproduksi tanpa bergantung
pada perubahan layanan luar. Masalah khusus edisi Bahasa Indonesia dapat dilaporkan melalui *Issues* repositori ini.

## Sumber dan atribusi

- Oscar Levin, *Discrete Mathematics: An Open Introduction*, edisi keempat, sumber [`oscarlevin/discrete-book`](https://github.com/oscarlevin/discrete-book/tree/82336dc87d77c3f18d2cdbc8ec1e74eb3ba38799).
- Soal yang berasal dari WeBWorK Open Problem Library mempertahankan pemberitahuan komponennya; lihat
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Edisi ini bukan terbitan resmi Oscar Levin atau University of Northern Colorado dan tidak menyiratkan dukungan mereka.

## Lisensi

Teks buku dan terjemahannya tersedia menurut CC BY-NC-SA 4.0. Berkas soal dari WeBWorK Open Problem Library
mempertahankan lisensi komponennya, umumnya CC BY-NC-SA 3.0 kecuali dinyatakan lain. Lihat [LICENSE](LICENSE).
