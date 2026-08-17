#!/usr/bin/env python3
"""Fail-closed finalization for the Indonesian DMOI HTML reader.

The PreTeXt/Runestone build is authoritative.  This script performs only the
small, deterministic release repairs which cannot presently be expressed in
that build:

* remove generated permalink controls whose fragment does not exist in the
  same document;
* turn the three absent index-letter jumps into plain text;
* localize a bounded set of generated reader controls;
* install the complete Indonesian Runestone catalogue and localize the two
  components whose pinned bundles still hard-code their interface strings;
* remove source maps and their terminal references;
* remove unreferenced precompressed ``.gz`` build artifacts, including
  compressed source maps and stale pre-localization bundle copies;
* remove exact AppleDouble sidecars emitted by the upstream asset archive;
* repair the redirect/standalone titles and a few accessibility attributes.

Running without ``--apply`` is a dry run.  It copies a raw reader to a
temporary directory, finalizes and audits that copy, and never alters the
input.  ``--apply`` finalizes a sibling staging copy, audits it, atomically
swaps it into place, and retains the original as a timestamped backup.
Already-final readers are audited in place and left byte-for-byte unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import sys
import tempfile
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote


REPO = Path(__file__).resolve().parents[1]
DEFAULT_READER = REPO / "output" / "web4"

EXPECTED_HTML_FILES = 553
EXPECTED_RAW_DEAD_AUTOPERMLINKS = 3_091
EXPECTED_RAW_MISSING_INDEX = {
    "backmatter-5.html#indexletter-q",
    "backmatter-5.html#indexletter-x",
    "backmatter-5.html#indexletter-y",
}
EXPECTED_RAW_MAP_FILES = 104
EXPECTED_REAL_MAP_FILES = 53
EXPECTED_RAW_TERMINAL_MAP_REFS = 53
EXPECTED_RAW_APPLEDOUBLE_FILES = 221
EXPECTED_RAW_GZIP_FILES = 108
EXPECTED_RAW_DUPLICATE_ID_DOCUMENTS = 44
EXPECTED_RAW_DUPLICATE_ID_VALUES = 301
EXPECTED_RAW_DUPLICATE_ID_PROFILES = {
    (("li", "", "answer"), ("li", "", "feedback")): 255,
    (("details", "ptx-footnote", ""), ("div", "ptx-footnote__contents", "")): 45,
    (("div", "para", ""), ("div", "para", "")): 1,
}

REDIRECT_TITLE = "Matematika Diskret — Pengalihan"
HANOI_TITLE = "Teka-teki Menara Hanoi — Matematika Diskret"
HANOI_IFRAME_LABEL = "Teka-teki Menara Hanoi interaktif"
GEOGEBRA_PATHS = (
    "sec_seq_intro.html",
    "interactive-hanoi-2.html",
    "knowl/xref/interactive-hanoi-2.html",
    "knowl/xref/interactive-hanoi.html",
)
QR_ALT = (
    "Kode QR menuju "
    "https://kokunoyumeto.github.io/discrete-mathematics-open-introduction-id/"
)

I18N_CHUNKS = {
    "_static/49.ec404219b760dc60.js": 90049,
    "_static/114.43a5d8dc2986fa22.js": 90114,
    "_static/250.4dbd59dcd5d9b850.js": 90250,
    "_static/497.ac2a38d7494b576a.js": 90497,
    "_static/717.c3fd6d1dff2bb1f3.js": 90717,
}
I18N_MARKER = "/*dmoi-id-catalog*/"
RUNESTONE_COMPONENT_PROFILE = {
    "activecode": 6,
    "dragndrop": 6,
    "fillintheblank": 3,
    "multiplechoice": 60,
    "parsons": 12,
    "shortanswer": 65,
}
EXPECTED_COMPONENT_IDS = 134

# Complete Indonesian catalog for every key shipped by the four Runestone
# components in this reader.  The two ``sctivecode`` keys preserve upstream
# typo aliases which are referenced at runtime but absent from its English
# catalog.  Positional placeholders are intentionally unchanged.
ID_CATALOG = {
    "msg_no_answer": "Tidak ada jawaban yang diberikan.",
    "msg_fitb_check_me": "Periksa jawaban",
    "msg_fitb_compare_me": "Bandingkan jawaban",
    "msg_fitb_randomize": "Acak",
    "msg_dragndrop_correct_answer": "Jawaban Anda benar!",
    "msg_dragndrop_incorrect_answer": (
        "Belum benar. Dari kartu yang telah Anda kelompokkan, $1 ditempatkan dengan benar "
        "dan $2 ditempatkan dengan keliru. Masih ada $4 kartu yang harus ditempatkan."
    ),
    "msg_dragndrop_place_more": (
        "Tempatkan semua kartu sebelum memeriksa jawaban. Masih ada $1 kartu yang harus ditempatkan."
    ),
    "msg_dragndrop_check_me": "Periksa jawaban",
    "msg_dragndrop_reset": "Atur ulang",
    "msg_parson_check_me": "Periksa",
    "msg_parson_reset": "Atur ulang",
    "msg_parson_help": "Beri bantuan",
    "msg_parson_too_short": "Jawaban Anda terlalu pendek. Tambahkan lebih banyak blok.",
    "msg_parson_drag_from_here": "Seret dari sini",
    "msg_parson_drag_to_here": "Letakkan blok di sini",
    "msg_parson_correct_first_try": (
        "Sempurna! Anda menyelesaikannya hanya dalam satu percobaan. Bagus sekali!"
    ),
    "msg_parson_correct": (
        "Sempurna! Anda memerlukan $1 percobaan untuk menyelesaikannya. Klik Atur ulang "
        "untuk mencoba menyelesaikannya dalam satu percobaan."
    ),
    "msg_parson_correct_runnable": "Klik Jalankan di bawah untuk menguji solusi Anda.",
    "msg_parson_wrong_indent": (
        "Blok ini tidak terindentasi dengan benar. Tambah indentasinya dengan menyeretnya ke kanan "
        "atau kurangi indentasinya dengan menyeretnya ke kiri."
    ),
    "msg_parson_wrong_indents": (
        "Blok-blok ini tidak terindentasi dengan benar. Untuk menambah indentasi suatu blok, "
        "seret ke kanan. Untuk mengurangi indentasinya, seret ke kiri."
    ),
    "msg_parson_wrong_order": (
        "Blok yang disorot dalam jawaban Anda keliru atau berada dalam urutan yang keliru. "
        "Perbaiki dengan memindahkan, menghapus, atau mengganti blok yang disorot."
    ),
    "msg_parson_arrow_navigate": (
        "Gunakan tombol panah untuk bernavigasi. Tekan spasi untuk memilih atau batal memilih blok yang akan dipindahkan."
    ),
    "msg_parson_help_info": (
        "Klik tombol Beri bantuan jika Anda ingin membuat soal ini lebih mudah."
    ),
    "msg_parson_not_solution": (
        "Satu blok kode yang tidak diperlukan (bukan bagian dari solusi) telah dinonaktifkan."
    ),
    "msg_parson_provided_indent": "Indentasi telah diberikan.",
    "msg_parson_combined_blocks": "Dua blok kode telah digabungkan menjadi satu.",
    "msg_parson_remove_incorrect": "Satu blok kode yang keliru akan dihapus dari area jawaban.",
    "msg_parson_will_combine": "Dua blok akan digabungkan.",
    "msg_parson_atleast_three_attempts": (
        "Anda harus melakukan sekurang-kurangnya tiga percobaan lengkap yang berbeda sebelum memperoleh bantuan."
    ),
    "msg_parson_three_blocks_left": (
        "Hanya tersisa tiga blok yang benar. Anda seharusnya dapat mengurutkannya."
    ),
    "msg_parson_will_provide_indent": "Indentasi akan diberikan.",
    "msg_activecode_load_history": "Muat Riwayat",
    "msg_activecode_audio_tour": "Tur Audio",
    "msg_activecode_loaded_code": "Kode tersimpan Anda telah dimuat.",
    "msg_activecode_no_saved_code": "Tidak ada kode tersimpan.",
    "msg_activecode_run_code": "Jalankan",
    "msg_activecode_input_submit": "Kirim",
    "msg_activecode_input_label": "Masukan program",
    "msg_activecode_show_feedback": "Tampilkan Umpan Balik",
    "msg_activecode_show_code": "Tampilkan Kode",
    "msg_activecode_hide_code": "Sembunyikan Kode",
    "msg_activecode_show_codelens": "Tampilkan CodeLens",
    "msg_activecode_show_in_codelens": "Tampilkan dalam CodeLens",
    "msg_activecode_hide_codelens": "Sembunyikan CodeLens",
    "msg_activecode_reformat": "Format Ulang",
    "msg_activecode_parse_error": (
        "Kesalahan penguraian berarti Python tidak memahami sintaks pada baris yang ditunjuk oleh pesan kesalahan. "
        "Contoh umum adalah lupa menulis koma di antara argumen atau lupa menulis tanda titik dua pada pernyataan for."
    ),
    "msg_activecode_parse_error_fix": (
        "Untuk memperbaikinya, periksa dengan cermat baris yang ditunjuk dan mungkin baris sebelumnya. "
        "Pastikan keduanya mematuhi semua aturan Python."
    ),
    "msg_sctivecode_parse_error": (
        "Kesalahan penguraian berarti Python tidak memahami sintaks pada baris yang ditunjuk oleh pesan kesalahan. "
        "Contoh umum adalah lupa menulis koma di antara argumen atau lupa menulis tanda titik dua pada pernyataan for."
    ),
    "msg_sctivecode_parse_error_fix": (
        "Untuk memperbaikinya, periksa dengan cermat baris yang ditunjuk dan mungkin baris sebelumnya. "
        "Pastikan keduanya mematuhi semua aturan Python."
    ),
    "msg_activecode_type_error": (
        "Kesalahan tipe paling sering terjadi ketika suatu ekspresi mencoba menggabungkan dua objek dengan tipe yang tidak dapat digabungkan, misalnya memangkatkan string."
    ),
    "msg_activecode_type_error_fix": (
        "Telusuri kode Anda dan pastikan setiap variabel mempunyai tipe yang Anda harapkan. "
        "Mencetak setiap variabel selama penelusuran dapat membantu memastikan nilainya."
    ),
    "msg_activecode_name_error": (
        "Kesalahan nama hampir selalu berarti bahwa Anda menggunakan variabel sebelum variabel itu mempunyai nilai. "
        "Penyebabnya sering kali salah ketik, jadi periksa ejaannya dengan cermat."
    ),
    "msg_activecode_name_error_fix": (
        "Periksa ruas kanan pernyataan penugasan dan pemanggilan fungsi; di situlah NameError paling mungkin ditemukan."
    ),
    "msg_activecode_value_error": (
        "ValueError paling sering terjadi ketika Anda memberikan parameter bertipe lain daripada tipe yang diharapkan fungsi."
    ),
    "msg_activecode_value_error_fix": (
        "Pesan kesalahan biasanya menunjukkan nama fungsi dan nilai yang keliru. Periksa pesannya, lalu telusuri kembali variabel yang memuat nilai bermasalah itu."
    ),
    "msg_activecode_attribute_error": (
        "Pesan ini menunjukkan bahwa objek di sebelah kiri tanda titik tidak mempunyai atribut atau metode di sebelah kanannya."
    ),
    "msg_activecode_attribute_error_fix": (
        "Varian yang paling umum menyatakan bahwa objek yang tidak terdefinisi tidak mempunyai atribut X. "
        "Telusuri variabel di sebelah kiri tanda titik dan cetak nilainya pada beberapa tempat sampai Anda menemukan saat nilainya menjadi tidak terdefinisi. "
        "Jika bukan itu penyebabnya, periksa salah ketik pada atribut di sebelah kanan tanda titik."
    ),
    "msg_activecode_token_error": (
        "Kesalahan ini biasanya menunjukkan bahwa Anda lupa menulis tanda kurung kanan atau menutup sepasang tanda petik."
    ),
    "msg_activecode_token_error_fix": (
        "Periksa setiap baris program dan pastikan semua tanda kurung berpasangan."
    ),
    "msg_activecode_time_limit_error": (
        "Program Anda berjalan terlalu lama. Sebagian besar program dalam buku ini seharusnya selesai jauh sebelum 10 detik. Program Anda mungkin berada dalam perulangan tak berhingga."
    ),
    "msg_activecode_time_limit_error_fix": (
        "Tambahkan beberapa pernyataan print untuk mengetahui apakah program berada dalam perulangan tak berhingga. "
        "Jika tidak, Anda dapat menambah batas waktu dengan sys.setExecutionLimit(msecs)."
    ),
    "msg_activecode_general_error": (
        "Program Anda berjalan terlalu lama. Sebagian besar program dalam buku ini seharusnya selesai jauh sebelum 30 detik. Program Anda mungkin berada dalam perulangan tak berhingga."
    ),
    "msg_activecode_general_error_fix": (
        "Tambahkan beberapa pernyataan print untuk mengetahui apakah program berada dalam perulangan tak berhingga. "
        "Jika tidak, Anda dapat menambah batas waktu dengan sys.setExecutionLimit(msecs)."
    ),
    "msg_activecode_syntax_error": (
        "Pesan ini menunjukkan bahwa Python tidak dapat memahami sintaks suatu pernyataan, misalnya penugasan kepada literal atau pemanggilan fungsi."
    ),
    "msg_activecode_syntax_error_fix": (
        "Periksa pernyataan penugasan dan pastikan ruas kirinya berupa variabel, bukan literal atau fungsi."
    ),
    "msg_activecode_key_error": (
        "Pesan ini menunjukkan bahwa Anda mencoba mengakses unsur kamus dengan kunci yang tidak dimiliki kamus tersebut."
    ),
    "msg_activecode_key_error_fix": (
        "Mungkin ada salah ketik pada nama kunci. Sebaiknya periksa keberadaan kunci dengan pernyataan seperti if key in mydict. "
        "Anda juga dapat memakai mydict.get(key, defaultvalue) agar memperoleh nilai bawaan jika kunci tidak ada."
    ),
    "msg_activecode_index_error": (
        "Pesan ini berarti bahwa Anda mencoba memakai indeks yang melampaui akhir string atau daftar. "
        "Misalnya, daftar dengan tiga unsur tidak mempunyai unsur pada posisi 3 atau lebih."
    ),
    "msg_activecode_index_error_fix": (
        "Ingat bahwa unsur pertama daftar atau string berada pada indeks 0. Kesalahan ini sering terjadi karena selisih satu; pada daftar berpanjang 3, indeks terakhir yang sah adalah 2."
    ),
    "msg_activecode_uri_error": "",
    "msg_activecode_uri_error_fix": "",
    "msg_activecode_import_error": (
        "Pesan ini menunjukkan bahwa Anda mencoba mengimpor modul yang tidak ada."
    ),
    "msg_activecode_import_error_fix": (
        "Mungkin hanya ada salah ketik. Mungkin pula Anda mencoba mengimpor modul yang tersedia dalam Python biasa tetapi tidak tersedia dalam buku ini. "
        "Jika demikian, ajukan permintaan fitur agar modul tersebut ditambahkan."
    ),
    "msg_activecode_reference_error": (
        "Ini kemungkinan besar merupakan kesalahan internal, terutama jika pesannya menyebut konsol."
    ),
    "msg_activecode_reference_error_fix": (
        "Coba muat ulang halaman. Jika kesalahan berlanjut, kirim laporan kutu beserta kode Anda."
    ),
    "msg_activecode_zero_division_error": (
        "Pesan ini menunjukkan bahwa Anda mencoba membagi dengan 0, biasanya karena variabel pada penyebut bernilai 0."
    ),
    "msg_activecode_zero_division_error_fix": (
        "Anda mungkin perlu mencegah pembagian dengan 0 menggunakan pernyataan if, atau meninjau kembali asumsi tentang nilai variabel yang sah. "
        "Mungkin ada pernyataan sebelumnya yang tanpa sengaja memberikan nilai nol kepada variabel tersebut."
    ),
    "msg_activecode_range_error": (
        "Pesan ini hampir selalu muncul dalam bentuk Maximum call stack size exceeded."
    ),
    "msg_activecode_range_error_fix": (
        "Ini selalu terjadi ketika fungsi memanggil dirinya sendiri. Kemungkinan Anda tidak bermaksud melakukannya, kecuali dalam bab tentang rekursi. "
        "Jika Anda berada dalam bab itu, mungkin Anda belum menentukan kasus dasar yang tepat."
    ),
    "msg_activecode_internal_error": (
        "Kesalahan internal dapat berarti bahwa Anda memicu kutu dalam implementasi Python kami."
    ),
    "msg_activecode_internal_error_fix": "Laporkan kesalahan ini sebagai kutu beserta kode Anda.",
    "msg_activecode_indentation_error": (
        "Kesalahan ini terjadi ketika indentasi kode tidak tepat, paling sering sebagai bagian dari pernyataan if, for, while, atau def."
    ),
    "msg_activecode_indentation_error_fix": (
        "Periksa pernyataan if, def, for, dan while serta pastikan baris di bawahnya terindentasi dengan tepat. "
        "Kesalahan ini juga dapat muncul setelah menyalin dan menempel kode yang menyisakan potongan yang tidak lagi diperlukan."
    ),
    "msg_activecode_not_implemented_error": (
        "Kesalahan ini terjadi ketika Anda mencoba memakai fungsi bawaan Python yang belum diterapkan dalam versi Python di peramban ini."
    ),
    "msg_activecode_not_implemented_error_fix": (
        "Untuk saat ini, jangan gunakan fungsi tersebut. Mungkin ada cara lain. Jika fungsi itu benar-benar diperlukan, ajukan laporan kutu dan jelaskan cara Anda hendak memakainya."
    ),
    "msg_activecode_file_not_found": "Berkas tidak ditemukan: '$1'",
    "msg_activecode_no_file_or_dir": "[Errno 2] Tidak ada berkas atau direktori seperti ini: '$1'",
    "msg_activecode_starting": "Klik tombol putar untuk memulai $1",
    "msg_activecode_playing": "Memutar $1",
    "msg_activecode_loading_audio": (
        "Memuat audio. Harap tunggu. Jika tur tidak segera dimulai, klik tombol kendali paling kiri (Putar audio pertama dalam tur)."
    ),
    "msg_activecode_pause_current_audio": "Jeda audio saat ini",
    "msg_activecode_pause_audio": "Jeda audio",
    "msg_activecode_play_paused_audio": "Putar audio yang dijeda",
    "msg_activecode_audio_paused": "$1 telah dijeda. Klik tombol putar untuk melanjutkan tur.",
    "msg_activecode_input_prg": "Masukan untuk Program",
    "msg_activecode_were_compiling_err": "Terjadi kesalahan saat mengompilasi kode Anda. Lihat di bawah.",
    "msg_activecode_compile_only": "Kode berhasil dikompilasi. Tidak ada program yang dapat dijalankan.",
    "msg_activecode_time_limit_exc": "Program Anda melampaui batas waktu",
    "msg_activecode_server_err": "Terjadi kesalahan server",
    "msg_activecode_compiling_running": "Sedang Mengompilasi dan Menjalankan Kode Anda...",
    "msg_activecode_server_comm_err": "Terjadi kesalahan saat berkomunikasi dengan server.",
    "msg_activecode_save_run": "Simpan & Jalankan",
    "msg_activecode_run_button_title": "Simpan & Jalankan (ctrl-s)",
    "msg_activecode_render": "Simpan & Render",
    "msg_activecode_assertion_error": (
        "Kesalahan asersi terjadi ketika Python menjumpai pernyataan assert. Python menilai ekspresi di sebelah kanan kata assert; "
        "jika ekspresi itu True, program berlanjut. Jika False, Python memunculkan kesalahan dan berhenti."
    ),
    "msg_activecode_assertion_error_fix": (
        "Periksa ekspresi di sebelah kanan assert. Ekspresi itu bernilai False dan Anda perlu menentukan penyebabnya. "
        "Mencetak setiap bagian ekspresi dapat membantu Anda memahaminya."
    ),
    "msg_activecode_load_db": "Memuat basis data...",
    "msg_activecode_code_coach": "Pelatih Kode",
    "msg_activecode_passed": "Lulus",
    "msg_activecode_failed": "Gagal",
    "msg_activecode_unit_test_results": "Hasil Uji Unit",
    "msg_activecode_test_run_error": "Kesalahan waktu jalan",
    "msg_activecode_test_compile_error": "Kesalahan kompilator",
    "msg_activecode_iotest_results": "Uji masukan/keluaran selesai. Lihat tabel untuk hasilnya.",
    "msg_activecode_assertions_checked": "Asersi yang diperiksa:",
}
EXPECTED_ID_CATALOG_KEYS = 115


@dataclass(frozen=True)
class LiteralRepair:
    before: str
    after: str
    expected: int


@dataclass(frozen=True)
class BundleLiteralRepair:
    relative_path: str
    before: str
    after: str
    expected: int = 1


# These are deliberately complete markup fragments, not global word
# replacements.  The Material Symbols ligature ``close`` remains as the
# visual glyph token but is explicitly hidden from assistive technology.
HTML_LITERAL_REPAIRS = (
    LiteralRepair('title="Search book"', 'title="Telusuri buku"', 83),
    LiteralRepair(
        '<span class="name">Search Book</span>',
        '<span class="name">Telusuri Buku</span>',
        83,
    ),
    LiteralRepair('aria-label="Search term"', 'aria-label="Istilah pencarian"', 83),
    LiteralRepair('placeholder="Search term"', 'placeholder="Istilah pencarian"', 83),
    LiteralRepair(
        '<button title="Close search" id="closesearchresults" class="closesearchresults">',
        '<button title="Tutup pencarian" aria-label="Tutup pencarian" '
        'id="closesearchresults" class="closesearchresults">',
        83,
    ),
    LiteralRepair(
        '<span class="material-symbols-outlined">close</span>',
        '<span class="material-symbols-outlined" aria-hidden="true">close</span>',
        83,
    ),
    LiteralRepair('title="Embed this page"', 'title="Sematkan halaman ini"', 83),
    LiteralRepair(
        '<span class="name">Embed</span>',
        '<span class="name">Sematkan</span>',
        83,
    ),
    LiteralRepair(
        '<p>Copy the code below to embed this page in your own website or LMS page.</p>',
        '<p>Salin kode di bawah ini untuk menyematkan halaman ini di situs web atau halaman LMS Anda.</p>',
        83,
    ),
    LiteralRepair('aria-label="textbox"', 'aria-label="Kode sematan"', 83),
    LiteralRepair('title="Copy embed code"', 'title="Salin kode sematan"', 83),
    LiteralRepair(
        '<span class="name">Copy</span>',
        '<span class="name">Salin</span>',
        83,
    ),
    LiteralRepair('title="Dark Mode"', 'title="Mode Gelap"', 83),
    LiteralRepair(
        '<span class="name">Dark Mode</span>',
        '<span class="name">Mode Gelap</span>',
        83,
    ),
    LiteralRepair('alt="Logo image"', 'alt="Gambar logo"', 83),
    LiteralRepair(
        'alt="Runstone Academy logo"',
        'alt="Logo Runestone Academy"',
        81,
    ),
    LiteralRepair('title="details"', 'title="perincian"', 8),
    LiteralRepair(
        'data-placeholder="You can write here, and it will be saved on this device, '
        'but your response will not be graded."',
        'data-placeholder="Tuliskan jawaban Anda di sini. Jawaban akan disimpan pada '
        'perangkat ini, tetapi tidak akan dinilai."',
        65,
    ),
    LiteralRepair('placeholder="Number"', 'placeholder="Bilangan"', 5),
)

JS_LITERAL_REPAIRS = (
    LiteralRepair(
        'expander.title = "Close" + (itemType !== "" ? " " + itemType : "");',
        'expander.title = "Tutup" + (itemType !== "" ? " " + '
        '({frontmatter:"bagian awal",chapter:"bab",section:"bagian",'
        'backmatter:"bagian akhir",appendix:"lampiran"}[itemType] || itemType) : "");',
        1,
    ),
    LiteralRepair(
        'expander.title = "Expand" + (itemType !== "" ? " " + itemType : "");',
        'expander.title = "Buka" + (itemType !== "" ? " " + '
        '({frontmatter:"bagian awal",chapter:"bab",section:"bagian",'
        'backmatter:"bagian akhir",appendix:"lampiran"}[itemType] || itemType) : "");',
        2,
    ),
    LiteralRepair(
        "modeButton.querySelector('.name').innerText = isDark ? \"Light Mode\" : \"Dark Mode\";",
        "modeButton.querySelector('.name').innerText = isDark ? \"Mode Terang\" : \"Mode Gelap\";",
        1,
    ),
    LiteralRepair(
        'title="Copy code" role="button" aria-label="Copy code"',
        'title="Salin kode" role="button" aria-label="Salin kode"',
        1,
    ),
    LiteralRepair(
        'console.log("Embed code copied to clipboard!")',
        'console.log("Kode sematan disalin ke papan klip!")',
        1,
    ),
    LiteralRepair(
        'console.error("Failed to copy embed code: ", err)',
        'console.error("Gagal menyalin kode sematan: ", err)',
        1,
    ),
)

# The pinned Runestone 8.2.5 multiple-choice and short-answer components do not
# use rsi18n for these strings.  Bind every change to one exact generated
# bundle and one exact literal so CDN drift fails closed rather than triggering
# a broad replacement.
BUNDLE_LITERAL_REPAIRS = (
    BundleLiteralRepair(
        "external/7bridges.svg",
        'inkscape:export-filename="/home/olevin/Documents/Teaching/Graphs/7bridges.png"',
        'inkscape:export-filename="7bridges.png"',
    ),
    BundleLiteralRepair(
        "external/cover.svg",
        'inkscape:export-filename="/home/oscar/GitHub/discrete-book/images/cover.png"',
        'inkscape:export-filename="cover.png"',
    ),
    BundleLiteralRepair(
        "external/cover2.svg",
        'inkscape:export-filename="/home/oscar/GitHub/discrete-book/images/cover.png"',
        'inkscape:export-filename="cover.png"',
    ),
    BundleLiteralRepair(
        "external/cover2016-6x9.svg",
        'inkscape:export-filename="/home/oscar/GitHub/discrete-book/images/coverbg.png"',
        'inkscape:export-filename="coverbg.png"',
    ),
    BundleLiteralRepair(
        "external/cover3.svg",
        'inkscape:export-filename="/home/oscar/GitHub/discrete-book/images/coverbg.png"',
        'inkscape:export-filename="coverbg.png"',
    ),
    BundleLiteralRepair(
        "external/images/cover.svg",
        'inkscape:export-filename="/home/oscar/GitHub/discrete-book/images/cover.png"',
        'inkscape:export-filename="cover.png"',
    ),
    BundleLiteralRepair(
        "_static/717.c3fd6d1dff2bb1f3.js",
        'this.timestamps=["Original"]',
        'this.timestamps=["Asli"]',
    ),
    BundleLiteralRepair(
        "_static/139.d758ae6538902b45.js",
        'e.setAttribute("aria-label","input area")',
        'e.setAttribute("aria-label","Kolom jawaban")',
    ),
    BundleLiteralRepair(
        "_static/717.c3fd6d1dff2bb1f3.js",
        'screenReaderLabel:"ActiveCode Editor"',
        'screenReaderLabel:"Editor ActiveCode"',
    ),
    BundleLiteralRepair(
        "_static/717.c3fd6d1dff2bb1f3.js",
        'n.setAttribute("aria-label","History slider")',
        'n.setAttribute("aria-label","Penggeser riwayat")',
    ),
    BundleLiteralRepair(
        "_static/717.c3fd6d1dff2bb1f3.js",
        'this.timestampP.textContent=`${s} - ${t+1} of ${o}`',
        'this.timestampP.textContent=`${s} - ${t+1} dari ${o}`',
    ),
    BundleLiteralRepair(
        "_static/717.c3fd6d1dff2bb1f3.js",
        'this.timestampP.textContent=`${s} - ${i+1} of ${r}`',
        'this.timestampP.textContent=`${s} - ${i+1} dari ${r}`',
    ),
    BundleLiteralRepair(
        "_static/717.c3fd6d1dff2bb1f3.js",
        'n.setAttribute("aria-label","CodeMirror Editor")',
        'n.setAttribute("aria-label","Editor CodeMirror")',
    ),
    BundleLiteralRepair(
        "_static/717.c3fd6d1dff2bb1f3.js",
        'this.output.setAttribute("aria-label","Output")',
        'this.output.setAttribute("aria-label","Keluaran")',
    ),
    BundleLiteralRepair(
        "_static/420.6e23e25f2afb52d8.js",
        '>or</span>{',
        '>atau</span>{',
        2,
    ),
    BundleLiteralRepair(
        "_static/420.6e23e25f2afb52d8.js",
        '`${i} blocks are missing here`',
        '`${i} blok belum ditempatkan di sini`',
    ),
    BundleLiteralRepair(
        "_static/420.6e23e25f2afb52d8.js",
        '`${i} block is missing here`',
        '`Satu blok belum ditempatkan di sini`',
    ),
    BundleLiteralRepair(
        "_static/349.229775734b8c2564.js",
        'a.innerHTML="Incorrect drop zone for "+s.innerHTML',
        'a.innerHTML="Tempat penempatan yang salah untuk "+s.innerHTML',
    ),
    BundleLiteralRepair(
        "_static/919.418ace202c450968.js",
        '"Choose all that apply"',
        '"Pilih semua yang berlaku"',
    ),
    BundleLiteralRepair(
        "_static/919.418ace202c450968.js",
        '"Choose one"',
        '"Pilih satu"',
    ),
    BundleLiteralRepair(
        "_static/919.418ace202c450968.js",
        '"Check Me"',
        '"Periksa jawaban"',
    ),
    BundleLiteralRepair(
        "_static/919.418ace202c450968.js",
        '"Compare me"',
        '"Bandingkan jawaban"',
    ),
    BundleLiteralRepair(
        "_static/919.418ace202c450968.js",
        '<p>Your answer has been recorded</p>',
        '<p>Jawaban Anda telah dicatat</p>',
        2,
    ),
    BundleLiteralRepair(
        "_static/919.418ace202c450968.js",
        'renderMCMAFeedBack(){var e="answers",t=this.givenArray.length;'
        '1===t&&(e="answer");',
        'renderMCMAFeedBack(){var e="jawaban",t=this.givenArray.length;'
        '1===t&&(e="jawaban");',
    ),
    BundleLiteralRepair(
        "_static/919.418ace202c450968.js",
        "You gave ${t} ${e} and got ${i} correct of ${s} needed.",
        "Anda memberikan ${t} ${e}; ${i} benar dari ${s} yang diperlukan.",
    ),
    BundleLiteralRepair(
        "_static/919.418ace202c450968.js",
        "<table><tr><th>Student</th><th>Answer(s)</th></tr>",
        "<table><tr><th>Mahasiswa</th><th>Jawaban</th></tr>",
    ),
    BundleLiteralRepair(
        "_static/919.418ace202c450968.js",
        "<tr><th>Answer</th><th>Percent</th></tr>",
        "<tr><th>Jawaban</th><th>Persentase</th></tr>",
    ),
    BundleLiteralRepair(
        "_static/919.418ace202c450968.js",
        "% correct for all questions</p>",
        "% benar untuk semua soal</p>",
    ),
    BundleLiteralRepair(
        "_static/919.418ace202c450968.js",
        '"Close"',
        '"Tutup"',
    ),
    BundleLiteralRepair(
        "_static/919.418ace202c450968.js",
        '"Distribution of Answers"',
        '"Distribusi Jawaban"',
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        '"Write your answer here"',
        '"Tuliskan jawaban Anda di sini"',
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        'setAttribute("aria-label","textarea")',
        'setAttribute("aria-label","Kolom jawaban singkat")',
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        '"Your answer is automatically saved."',
        '"Jawaban Anda disimpan secara otomatis."',
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        '"Your answer has not been saved yet!"',
        '"Jawaban Anda belum disimpan."',
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        '"Save"',
        '"Simpan"',
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        '"Rendered Answer:"',
        '"Pratinjau Jawaban:"',
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        '"Your answer has been saved."',
        '"Jawaban Anda telah disimpan."',
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        '"View Attachment"',
        '"Lihat Lampiran"',
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        '"Show Late Answer"',
        '"Tampilkan Jawaban Terlambat"',
        2,
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        '"Show on-Time Answer"',
        '"Tampilkan Jawaban Tepat Waktu"',
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        "Submitted: ${n}",
        "Dikirim: ${n}",
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        "Score: ${e.score}",
        "Skor: ${e.score}",
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        "Attachment: ${e}",
        "Lampiran: ${e}",
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        "File type not allowed. Please upload a jpg, jpeg, png, gif, or pdf file.",
        "Jenis berkas tidak diizinkan. Unggah berkas jpg, jpeg, png, gif, atau pdf.",
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        "File size exceeds 5MB limit. Please upload a smaller file.",
        "Ukuran berkas melebihi batas 5 MB. Unggah berkas yang lebih kecil.",
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        '"Download PDF"',
        '"Unduh PDF"',
    ),
    BundleLiteralRepair(
        "_static/819.4a060ee345c19d0d.js",
        '"No attachment for this student."',
        '"Tidak ada lampiran untuk mahasiswa ini."',
    ),
)

AUTOPERMLINK_RE = re.compile(
    r'<div\b(?P<attrs>[^>]*\bclass="[^"]*\bautopermalink\b[^"]*"[^>]*)>'
    r'(?P<body>.*?)</div>',
    re.DOTALL,
)
INDEXJUMP_RE = re.compile(
    r'(?P<open><span\b[^>]*\bclass="[^"]*\bindexjump\b[^"]*"[^>]*>)'
    r'(?P<body>.*?)'
    r'(?P<close></span>)',
    re.DOTALL,
)
ANCHOR_RE = re.compile(
    r'<a\b(?P<attrs>[^>]*)\bhref="(?P<href>#[^"]+)"(?P<tail>[^>]*)>'
    r'(?P<body>.*?)</a>',
    re.DOTALL,
)
TAG_RE = re.compile(r'<(?P<tag>img|iframe)\b(?P<attrs>[^>]*)>', re.DOTALL)
ATTR_RE = re.compile(r'(?P<name>[-:\w]+)\s*=\s*"(?P<value>[^"]*)"')
JS_TERMINAL_MAP_RE = re.compile(
    rb'(?:\r?\n)?//[#@]\s*sourceMappingURL=[^\r\n]*(?:\r?\n)?\Z'
)
CSS_TERMINAL_MAP_RE = re.compile(
    rb'(?:\r?\n)?/\*[#@]\s*sourceMappingURL=[^\r\n]*?\*/[ \t]*(?:\r?\n)?\Z'
)

PRIVACY_PATTERNS = [
    ("Windows user path", re.compile(rb'(?i)[a-z]:(?:\\\\|\\|/)+users(?:\\\\|\\|/)+')),
    ("POSIX user path", re.compile(rb'(?i)/(?:home|users)/[^/\x00-\x20<>"\']+')),
    ("local-file URI", re.compile(rb'(?i)(?:file|vscode):///')),
]
_operator_name = (os.environ.get("USERNAME") or os.environ.get("USER") or "").encode("utf-8")
if _operator_name:
    PRIVACY_PATTERNS.append(
        ("operator name", re.compile(rb"(?i)\b" + re.escape(_operator_name) + rb"\b"))
    )
PRIVACY_PATTERNS = tuple(PRIVACY_PATTERNS)

# Emscripten ships a synthetic build-time virtual filesystem user.  It is not
# a workstation identity.  Admit it only in one exact vendor bundle, with the
# exact pre/post-source-map hashes and exact occurrence profile.
SYNTHETIC_RUNTIME_PATH = "_static/249.7ec032cf0b3ede9a.js"
SYNTHETIC_RUNTIME_HASHES = {
    "35426a34e6887a4c44ff902535a087914a610b8d1e2c6989bc5d64eeb60b4040",
    "ac2b662a74531c1d4d2a08cd2279f272e07e35f0d5e22d1198f70cadcc33007b",
}
SYNTHETIC_RUNTIME_VALUE = b"/home/web_user"
SYNTHETIC_RUNTIME_COUNT = 2


class InventoryParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: set[str] = set()
        self.fragments: list[str] = []
        self.components: Counter[str] = Counter()
        self.component_ids: list[str] = []
        self.id_signatures: dict[str, list[tuple[str, str, str]]] = {}

    def handle_starttag(self, _tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        identifier = values.get("id")
        if identifier:
            self.ids.add(identifier)
            self.id_signatures.setdefault(identifier, []).append(
                (_tag, values.get("class", ""), values.get("data-component", ""))
            )
        href = values.get("href")
        if href and href.startswith("#") and len(href) > 1:
            self.fragments.append(unquote(href[1:]))
        component = values.get("data-component")
        if component in RUNESTONE_COMPONENT_PROFILE:
            self.components[component] += 1
            if identifier:
                self.component_ids.append(identifier)

    handle_startendtag = handle_starttag


def fail(message: str) -> RuntimeError:
    return RuntimeError(message)


def relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def strict_text(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise fail(f"not strict UTF-8: {path}: {exc}") from exc


def inventory_html(text: str) -> InventoryParser:
    parser = InventoryParser()
    parser.feed(text)
    parser.close()
    return parser


def attrs_of(tag: str) -> dict[str, str]:
    return {match.group("name"): html.unescape(match.group("value")) for match in ATTR_RE.finditer(tag)}


def validate_reader_root(root: Path) -> Path:
    root = root.resolve(strict=True)
    if root.is_symlink() or not root.is_dir():
        raise fail(f"unsafe reader root: {root}")
    for marker in ("dmoi4.html", "index.html", "_static"):
        if not (root / marker).exists():
            raise fail(f"reader marker is absent: {marker}")
    symlinks = [path for path in root.rglob("*") if path.is_symlink()]
    if symlinks:
        raise fail(f"reader contains symlinks; first is {relative(root, symlinks[0])}")
    return root


def html_files(root: Path) -> list[Path]:
    paths = sorted(path for path in root.rglob("*.html") if not path.name.startswith("._"))
    if len(paths) != EXPECTED_HTML_FILES:
        raise fail(f"expected {EXPECTED_HTML_FILES} HTML files, found {len(paths)}")
    return paths


def text_files(root: Path, glob: str) -> list[Path]:
    return sorted(path for path in root.rglob(glob) if path.is_file() and not path.name.startswith("._"))


def appledouble_files(root: Path) -> list[Path]:
    paths = sorted(path for path in root.rglob("._*") if path.is_file())
    if paths and len(paths) != EXPECTED_RAW_APPLEDOUBLE_FILES:
        raise fail(f"unexpected AppleDouble count: {len(paths)}")
    for path in paths:
        data = path.read_bytes()
        sibling = path.with_name(path.name[2:])
        if len(data) != 163 or not data.startswith(b"\x00\x05\x16\x07") or not sibling.is_file():
            raise fail(
                f"unsafe AppleDouble candidate {relative(root, path)}: "
                f"bytes={len(data)}, magic={data[:4].hex()}, sibling={sibling.is_file()}"
            )
    return paths


def gzip_files(root: Path) -> list[Path]:
    return sorted(
        path for path in root.rglob("*.gz") if path.is_file() and not path.name.startswith("._")
    )


def gzip_references(root: Path) -> list[tuple[str, str]]:
    """Return explicit public-text references to precompressed artifacts."""

    findings: list[tuple[str, str]] = []
    pattern = re.compile(r'''(?i)(?:href|src)=["'][^"']+\.gz(?:[?#][^"']*)?["']|url\([^)]*\.gz(?:[?#][^)]*)?\)''')
    for path in sorted(root.rglob("*")):
        if (
            not path.is_file()
            or path.name.startswith("._")
            or path.suffix.lower() not in {".html", ".css", ".js", ".json", ".xml"}
        ):
            continue
        text = path.read_text(encoding="utf-8", errors="strict")
        for match in pattern.finditer(text):
            findings.append((relative(root, path), match.group(0)))
    return findings


def duplicate_id_profile(root: Path) -> dict[str, object]:
    profiles: Counter[tuple[tuple[str, str, str], ...]] = Counter()
    documents: dict[str, list[str]] = {}
    for path in html_files(root):
        parser = inventory_html(strict_text(path))
        duplicate = {
            identifier: signatures
            for identifier, signatures in parser.id_signatures.items()
            if len(signatures) > 1
        }
        if not duplicate:
            continue
        if any(len(signatures) != 2 for signatures in duplicate.values()):
            raise fail(f"HTML id occurs more than twice in {relative(root, path)}")
        documents[relative(root, path)] = sorted(duplicate)
        for signatures in duplicate.values():
            profiles[tuple(signatures)] += 1
    values = sum(profiles.values())
    if values not in {0, EXPECTED_RAW_DUPLICATE_ID_VALUES}:
        raise fail(f"unexpected duplicate-id value count: {values}")
    if values and (
        len(documents) != EXPECTED_RAW_DUPLICATE_ID_DOCUMENTS
        or dict(profiles) != EXPECTED_RAW_DUPLICATE_ID_PROFILES
    ):
        raise fail(
            "unexpected duplicate-id profile: "
            f"documents={len(documents)}, profiles={dict(profiles)}"
        )
    return {
        "documents": documents,
        "document_count": len(documents),
        "value_count": values,
        "profiles": profiles,
    }


def runestone_component_profile(root: Path) -> tuple[Counter[str], int]:
    components: Counter[str] = Counter()
    identifiers: list[str] = []
    for path in html_files(root):
        parser = inventory_html(strict_text(path))
        components.update(parser.components)
        identifiers.extend(parser.component_ids)
    if dict(components) != RUNESTONE_COMPONENT_PROFILE:
        raise fail(f"unexpected Runestone component profile: {dict(sorted(components.items()))}")
    if len(set(identifiers)) != EXPECTED_COMPONENT_IDS:
        raise fail(
            f"expected {EXPECTED_COMPONENT_IDS} distinct Runestone component IDs, "
            f"found {len(set(identifiers))}"
        )
    return components, len(set(identifiers))


def unresolved_fragments(root: Path) -> Counter[tuple[str, str]]:
    unresolved: Counter[tuple[str, str]] = Counter()
    for path in html_files(root):
        parser = inventory_html(strict_text(path))
        for fragment in parser.fragments:
            if fragment not in parser.ids:
                unresolved[(relative(root, path), fragment)] += 1
    return unresolved


def dead_autopermalinks(root: Path) -> Counter[tuple[str, str]]:
    dead: Counter[tuple[str, str]] = Counter()
    for path in html_files(root):
        text = strict_text(path)
        ids = inventory_html(text).ids
        for block in AUTOPERMLINK_RE.finditer(text):
            if "<div" in block.group("body"):
                raise fail(f"nested div in autopermalink: {relative(root, path)}")
            anchors = list(ANCHOR_RE.finditer(block.group("body")))
            if len(anchors) != 1:
                raise fail(
                    f"autopermalink does not contain exactly one local anchor: {relative(root, path)}"
                )
            fragment = unquote(anchors[0].group("href")[1:])
            if fragment not in ids:
                dead[(relative(root, path), fragment)] += 1
    return dead


def missing_index_jumps(root: Path) -> Counter[tuple[str, str]]:
    missing: Counter[tuple[str, str]] = Counter()
    for path in html_files(root):
        text = strict_text(path)
        ids = inventory_html(text).ids
        for jump in INDEXJUMP_RE.finditer(text):
            for anchor in ANCHOR_RE.finditer(jump.group("body")):
                fragment = unquote(anchor.group("href")[1:])
                if fragment not in ids:
                    if not re.fullmatch(r"indexletter-[a-z]", fragment):
                        raise fail(
                            f"non-indexletter target missing inside indexjump: "
                            f"{relative(root, path)}#{fragment}"
                        )
                    missing[(relative(root, path), fragment)] += 1
    return missing


def literal_profile(root: Path, repairs: tuple[LiteralRepair, ...], glob: str) -> list[dict[str, int | str]]:
    texts = [strict_text(path) for path in text_files(root, glob)]
    profile: list[dict[str, int | str]] = []
    for repair in repairs:
        before = sum(text.count(repair.before) for text in texts)
        after = sum(text.count(repair.after) for text in texts)
        if before + after != repair.expected:
            raise fail(
                f"unexpected literal profile {repair.before!r}: raw={before}, "
                f"final={after}, expected total={repair.expected}"
            )
        profile.append({"raw": before, "final": after, "expected": repair.expected})
    return profile


def bundle_literal_profile(root: Path) -> list[dict[str, int | str]]:
    profile: list[dict[str, int | str]] = []
    cache: dict[str, str] = {}
    for repair in BUNDLE_LITERAL_REPAIRS:
        text = cache.setdefault(repair.relative_path, strict_text(root / repair.relative_path))
        before = text.count(repair.before)
        after = text.count(repair.after)
        if before + after != repair.expected:
            raise fail(
                f"unexpected pinned-bundle literal profile {repair.relative_path} "
                f"{repair.before!r}: raw={before}, final={after}, expected={repair.expected}"
            )
        profile.append(
            {
                "path": repair.relative_path,
                "raw": before,
                "final": after,
                "expected": repair.expected,
            }
        )
    return profile


def catalog_payload() -> str:
    if len(ID_CATALOG) != EXPECTED_ID_CATALOG_KEYS:
        raise fail(
            f"Indonesian Runestone catalogue has {len(ID_CATALOG)} keys, "
            f"expected {EXPECTED_ID_CATALOG_KEYS}"
        )
    return json.dumps({"id": ID_CATALOG}, ensure_ascii=False, separators=(",", ":"))


def catalog_injection(runtime_chunk: int) -> str:
    return (
        f";{I18N_MARKER}(self.webpackChunkWebComponents="
        "self.webpackChunkWebComponents||[]).push("
        f"[[{runtime_chunk}],{{}},n=>{{n(54250).Hh({catalog_payload()})}}]);"
    )


def catalog_state(root: Path) -> str:
    states: list[str] = []
    for relative_path, runtime_chunk in I18N_CHUNKS.items():
        text = strict_text(root / relative_path)
        injection = catalog_injection(runtime_chunk)
        marker_count = text.count(I18N_MARKER)
        injection_count = text.count(injection)
        if marker_count == 0 and injection_count == 0:
            if text.count("54250:") != 1 or text.count("Hh:()=>") != 1:
                raise fail(f"unexpected rsi18n module shape: {relative_path}")
            states.append("raw")
        elif marker_count == 1 and injection_count == 1:
            states.append("final")
        else:
            raise fail(
                f"unexpected Indonesian catalogue profile in {relative_path}: "
                f"marker={marker_count}, exact={injection_count}"
            )
    if len(set(states)) != 1:
        raise fail(f"mixed Indonesian Runestone catalogue state: {states}")
    return states[0]


def terminal_map_refs(root: Path) -> list[str]:
    refs: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".js", ".css"}:
            continue
        data = path.read_bytes()
        pattern = JS_TERMINAL_MAP_RE if path.suffix.lower() == ".js" else CSS_TERMINAL_MAP_RE
        if pattern.search(data):
            refs.append(relative(root, path))
    return refs


def privacy_findings(root: Path) -> list[tuple[str, str, int]]:
    findings: list[tuple[str, str, int]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        data = path.read_bytes()
        rel = relative(root, path)
        synthetic = rel == SYNTHETIC_RUNTIME_PATH
        if synthetic:
            digest = hashlib.sha256(data).hexdigest()
            if digest not in SYNTHETIC_RUNTIME_HASHES:
                raise fail(f"synthetic-runtime allowlist hash drift: {rel} {digest}")
            if data.lower().count(SYNTHETIC_RUNTIME_VALUE) != SYNTHETIC_RUNTIME_COUNT:
                raise fail(f"synthetic-runtime path profile drift: {rel}")
        for label, pattern in PRIVACY_PATTERNS:
            for match in pattern.finditer(data):
                if (
                    synthetic
                    and label == "POSIX user path"
                    and match.group(0).lower() == SYNTHETIC_RUNTIME_VALUE
                ):
                    continue
                findings.append((rel, label, match.start()))
    return findings


def metadata_state(root: Path) -> dict[str, str]:
    redirect = strict_text(root / "index.html")
    if '<html lang="id-ID" dir="ltr">' in redirect:
        redirect_html = "final"
    elif redirect.count("<html>") == 1 and "<html " not in redirect:
        redirect_html = "raw"
    else:
        raise fail("unexpected redirect <html> profile")
    if f"<title>{REDIRECT_TITLE}</title>" in redirect:
        redirect_title = "final"
    elif "<title" not in redirect:
        redirect_title = "raw"
    else:
        raise fail("unexpected redirect title profile")

    hanoi = strict_text(root / "interactive-hanoi-2.html")
    if f"<title>{HANOI_TITLE}</title>" in hanoi:
        hanoi_title = "final"
    elif len(re.findall(r"<title>\s*</title>", hanoi)) == 1:
        hanoi_title = "raw"
    else:
        raise fail("unexpected interactive-hanoi-2 title profile")
    return {
        "redirect_html": redirect_html,
        "redirect_title": redirect_title,
        "hanoi_title": hanoi_title,
    }


def qr_state(root: Path) -> str:
    path = root / "frontmatter-7.html"
    matches = []
    for match in TAG_RE.finditer(strict_text(path)):
        attrs = attrs_of(match.group(0))
        if match.group("tag") == "img" and attrs.get("src") == "external/images/qrcode.png":
            matches.append(attrs)
    if len(matches) != 1:
        raise fail(f"expected one QR image, found {len(matches)}")
    alt = matches[0].get("alt")
    if alt is None:
        return "raw"
    if alt == QR_ALT:
        return "final"
    raise fail(f"unexpected QR alt text: {alt!r}")


def geogebra_state(root: Path) -> str:
    target_paths = tuple(root / relative_path for relative_path in GEOGEBRA_PATHS)
    states: list[str] = []
    for path in target_paths:
        matches = []
        for match in TAG_RE.finditer(strict_text(path)):
            attrs = attrs_of(match.group(0))
            if match.group("tag") == "iframe" and attrs.get("src", "").startswith(
                "https://www.geogebra.org/material/iframe/id/rT5MXG9Q/"
            ):
                matches.append(attrs)
        if len(matches) != 1:
            raise fail(f"expected one target GeoGebra iframe in {path.name}, found {len(matches)}")
        title = matches[0].get("title")
        aria = matches[0].get("aria-label")
        if title is None and aria is None:
            states.append("raw")
        elif title == HANOI_IFRAME_LABEL and aria == HANOI_IFRAME_LABEL:
            states.append("final")
        else:
            raise fail(f"unexpected GeoGebra labels in {path.name}: title={title!r}, aria={aria!r}")
    if len(set(states)) != 1:
        raise fail(f"mixed GeoGebra attribute state: {states}")
    return states[0]


def classify(root: Path) -> tuple[str, dict[str, object]]:
    unresolved = unresolved_fragments(root)
    dead = dead_autopermalinks(root)
    index = missing_index_jumps(root)
    candidate = dead + index
    if candidate != unresolved:
        excess = unresolved - candidate
        missed = candidate - unresolved
        raise fail(
            "unresolved fragments are not exactly bounded repair candidates: "
            f"unhandled={sum(excess.values())}, inconsistent={sum(missed.values())}"
        )

    html_profile = literal_profile(root, HTML_LITERAL_REPAIRS, "*.html")
    js_profile = literal_profile(root, JS_LITERAL_REPAIRS, "*.js")
    bundle_profile = bundle_literal_profile(root)
    catalogue = catalog_state(root)
    components, component_ids = runestone_component_profile(root)
    duplicate_ids = duplicate_id_profile(root)
    appledouble = appledouble_files(root)
    gzip = gzip_files(root)
    gzip_refs = gzip_references(root)
    if gzip and (
        len(gzip) != EXPECTED_RAW_GZIP_FILES
        or any(not relative(root, path).startswith("_static/") for path in gzip)
    ):
        raise fail(f"unexpected precompressed-artifact profile: count={len(gzip)}")
    if gzip_refs:
        raise fail(f"precompressed artifact is referenced by public text: {gzip_refs[0]}")
    maps = sorted(relative(root, path) for path in root.rglob("*.map"))
    if maps and (len(maps) != EXPECTED_RAW_MAP_FILES or any(not item.startswith("_static/") for item in maps)):
        raise fail(f"unexpected source-map profile: count={len(maps)}")
    refs = terminal_map_refs(root)
    if len(refs) not in {0, EXPECTED_RAW_TERMINAL_MAP_REFS}:
        raise fail(f"unexpected terminal source-map reference count: {len(refs)}")

    metadata = metadata_state(root)
    qr = qr_state(root)
    geogebra = geogebra_state(root)
    privacy = privacy_findings(root)
    repairable_privacy_paths = {
        repair.relative_path
        for repair in BUNDLE_LITERAL_REPAIRS
        if repair.relative_path.endswith(".svg")
    }
    unhandled_privacy = [
        finding
        for finding in privacy
        if not finding[0].endswith(".map")
        and not (finding[0] in repairable_privacy_paths and finding[1] == "POSIX user path")
    ]
    if unhandled_privacy:
        first = unhandled_privacy[0]
        raise fail(f"privacy/path residue outside disposable source maps: {first}")

    raw_index = {f"{path}#{fragment}" for (path, fragment), count in index.items() for _ in range(count)}
    raw_checks = (
        sum(dead.values()) == EXPECTED_RAW_DEAD_AUTOPERMLINKS,
        raw_index == EXPECTED_RAW_MISSING_INDEX,
        all(item["raw"] == item["expected"] for item in html_profile),
        all(item["raw"] == item["expected"] for item in js_profile),
        len(maps) == EXPECTED_RAW_MAP_FILES,
        len(refs) == EXPECTED_RAW_TERMINAL_MAP_REFS,
        all(value == "raw" for value in metadata.values()),
        qr in {"raw", "final"},
        geogebra == "raw",
        all(item["raw"] == item["expected"] for item in bundle_profile),
        catalogue == "raw",
        len(appledouble) == EXPECTED_RAW_APPLEDOUBLE_FILES,
        len(gzip) == EXPECTED_RAW_GZIP_FILES,
        duplicate_ids["value_count"] == EXPECTED_RAW_DUPLICATE_ID_VALUES,
    )
    final_checks = (
        not unresolved,
        all(item["final"] == item["expected"] for item in html_profile),
        all(item["final"] == item["expected"] for item in js_profile),
        not maps,
        not refs,
        all(value == "final" for value in metadata.values()),
        qr == "final",
        geogebra == "final",
        not privacy,
        all(item["final"] == item["expected"] for item in bundle_profile),
        catalogue == "final",
        not appledouble,
        not gzip,
        duplicate_ids["value_count"] == 0,
    )
    compressed_final_checks = final_checks[:-2] + (
        len(gzip) == EXPECTED_RAW_GZIP_FILES,
        final_checks[-1],
    )
    if all(raw_checks):
        state = "raw"
    elif all(final_checks):
        state = "final"
    elif all(compressed_final_checks):
        state = "final-compressed"
    else:
        raise fail(
            "reader is neither the exact raw profile nor the complete final profile; "
            f"dead={sum(dead.values())}, index={sorted(raw_index)}, maps={len(maps)}, "
            f"terminal_refs={len(refs)}, metadata={metadata}, qr={qr}, geogebra={geogebra}"
        )

    report: dict[str, object] = {
        "state": state,
        "html_files": EXPECTED_HTML_FILES,
        "unresolved_same_document_fragments": sum(unresolved.values()),
        "dead_autopermalinks": sum(dead.values()),
        "missing_index_jumps": len(raw_index),
        "map_files": len(maps),
        "terminal_source_map_refs": len(refs),
        "privacy_path_findings": len(privacy),
        "appledouble_files": len(appledouble),
        "gzip_files": len(gzip),
        "gzip_references": len(gzip_refs),
        "duplicate_id_documents": duplicate_ids["document_count"],
        "duplicate_id_values": duplicate_ids["value_count"],
        "runestone_catalogue": catalogue,
        "runestone_components": dict(sorted(components.items())),
        "runestone_component_ids": component_ids,
        "metadata": metadata,
        "qr": qr,
        "geogebra": geogebra,
    }
    return state, report


def replace_literal_profile(root: Path, repairs: tuple[LiteralRepair, ...], glob: str) -> int:
    changed = 0
    paths = text_files(root, glob)
    for path in paths:
        text = strict_text(path)
        final = text
        for repair in repairs:
            final = final.replace(repair.before, repair.after)
        if final != text:
            path.write_bytes(final.encode("utf-8"))
            changed += 1
    return changed


def replace_bundle_literals(root: Path) -> int:
    changed = 0
    by_path: dict[str, list[BundleLiteralRepair]] = {}
    for repair in BUNDLE_LITERAL_REPAIRS:
        by_path.setdefault(repair.relative_path, []).append(repair)
    for relative_path, repairs in by_path.items():
        path = root / relative_path
        text = strict_text(path)
        final = text
        for repair in repairs:
            count = final.count(repair.before)
            if count != repair.expected:
                raise fail(
                    f"expected {repair.expected} raw bundle literal(s) in {relative_path}, "
                    f"found {count}: {repair.before!r}"
                )
            final = final.replace(repair.before, repair.after)
        if final != text:
            path.write_bytes(final.encode("utf-8"))
            changed += 1
    return changed


def install_runestone_catalogue(root: Path) -> int:
    changed = 0
    for relative_path, runtime_chunk in I18N_CHUNKS.items():
        path = root / relative_path
        text = strict_text(path)
        injection = catalog_injection(runtime_chunk)
        if I18N_MARKER in text:
            raise fail(f"refusing to overwrite existing catalogue marker in {relative_path}")
        footer = "\n//# sourceMappingURL="
        if text.count(footer) != 1:
            raise fail(f"expected one source-map footer before catalogue injection: {relative_path}")
        final = text.replace(footer, injection + footer, 1)
        path.write_bytes(final.encode("utf-8"))
        changed += 1
    return changed


def remove_appledouble(root: Path) -> int:
    paths = appledouble_files(root)
    if len(paths) != EXPECTED_RAW_APPLEDOUBLE_FILES:
        raise fail(
            f"expected {EXPECTED_RAW_APPLEDOUBLE_FILES} AppleDouble files during repair, "
            f"found {len(paths)}"
        )
    for path in paths:
        path.unlink()
    return len(paths)


def remove_gzip_artifacts(root: Path) -> int:
    paths = gzip_files(root)
    if len(paths) != EXPECTED_RAW_GZIP_FILES:
        raise fail(
            f"expected {EXPECTED_RAW_GZIP_FILES} precompressed artifacts during repair, "
            f"found {len(paths)}"
        )
    refs = gzip_references(root)
    if refs:
        raise fail(f"refusing to remove referenced precompressed artifact: {refs[0]}")
    for path in paths:
        rel = relative(root, path)
        if not rel.startswith("_static/"):
            raise fail(f"refusing to remove gzip artifact outside _static: {rel}")
        path.unlink()
    return len(paths)


def repair_duplicate_ids(root: Path) -> tuple[int, int]:
    profile = duplicate_id_profile(root)
    if profile["value_count"] != EXPECTED_RAW_DUPLICATE_ID_VALUES:
        raise fail(
            f"expected {EXPECTED_RAW_DUPLICATE_ID_VALUES} duplicate ids during repair, "
            f"found {profile['value_count']}"
        )
    changed_files = 0
    changed_values = 0
    documents = profile["documents"]
    for relative_path, identifiers in documents.items():
        path = root / relative_path
        text = strict_text(path)
        replacements: list[tuple[int, int, str]] = []
        for identifier in identifiers:
            pattern = re.compile(r'\bid="' + re.escape(identifier) + r'"')
            matches = list(pattern.finditer(text))
            if len(matches) != 2:
                raise fail(
                    f"expected exactly two literal id attributes for {identifier!r} "
                    f"in {relative_path}, found {len(matches)}"
                )
            replacement_id = f"{identifier}--duplicate-2"
            if replacement_id in text:
                raise fail(f"duplicate-id repair target already exists in {relative_path}: {replacement_id}")
            second = matches[1]
            replacements.append((second.start(), second.end(), f'id="{replacement_id}"'))
            changed_values += 1
        final = text
        for start, end, replacement in sorted(replacements, reverse=True):
            final = final[:start] + replacement + final[end:]
        if final == text:
            raise fail(f"duplicate-id repair made no change in {relative_path}")
        path.write_bytes(final.encode("utf-8"))
        changed_files += 1
    after = duplicate_id_profile(root)
    if after["value_count"] != 0:
        raise fail(f"duplicate ids remain after repair: {after['value_count']}")
    return changed_files, changed_values


def repair_fragments(root: Path) -> tuple[int, int, int]:
    changed_files = 0
    removed = 0
    downgraded = 0
    for path in html_files(root):
        text = strict_text(path)
        ids = inventory_html(text).ids

        def remove_dead(match: re.Match[str]) -> str:
            nonlocal removed
            anchors = list(ANCHOR_RE.finditer(match.group("body")))
            if len(anchors) != 1:
                raise fail(f"unexpected autopermalink structure in {relative(root, path)}")
            fragment = unquote(anchors[0].group("href")[1:])
            if fragment in ids:
                return match.group(0)
            removed += 1
            return ""

        final = AUTOPERMLINK_RE.sub(remove_dead, text)

        def repair_indexjump(jump: re.Match[str]) -> str:
            body = jump.group("body")

            def downgrade(anchor: re.Match[str]) -> str:
                nonlocal downgraded
                fragment = unquote(anchor.group("href")[1:])
                if fragment in ids:
                    return anchor.group(0)
                if not re.fullmatch(r"indexletter-[a-z]", fragment):
                    raise fail(f"unexpected missing index target {fragment!r} in {relative(root, path)}")
                inner = anchor.group("body")
                if "<" in inner or ">" in inner or inner.strip() != fragment[-1].upper():
                    raise fail(f"unexpected index anchor body {inner!r} for {fragment}")
                downgraded += 1
                return inner

            return jump.group("open") + ANCHOR_RE.sub(downgrade, body) + jump.group("close")

        final = INDEXJUMP_RE.sub(repair_indexjump, final)
        if final != text:
            path.write_bytes(final.encode("utf-8"))
            changed_files += 1
    if removed != EXPECTED_RAW_DEAD_AUTOPERMLINKS:
        raise fail(f"removed {removed} dead autopermalinks, expected {EXPECTED_RAW_DEAD_AUTOPERMLINKS}")
    if downgraded != len(EXPECTED_RAW_MISSING_INDEX):
        raise fail(f"downgraded {downgraded} index jumps, expected {len(EXPECTED_RAW_MISSING_INDEX)}")
    return changed_files, removed, downgraded


def repair_metadata(root: Path) -> int:
    changed = 0
    redirect_path = root / "index.html"
    redirect = strict_text(redirect_path)
    final = redirect.replace("<html>", '<html lang="id-ID" dir="ltr">', 1)
    head = re.search(r"<head\b[^>]*>", final)
    if head is None:
        raise fail("redirect head element is absent")
    if "<title" not in final:
        final = final[: head.end()] + f"\n<title>{REDIRECT_TITLE}</title>" + final[head.end() :]
    if final != redirect:
        redirect_path.write_bytes(final.encode("utf-8"))
        changed += 1

    hanoi_path = root / "interactive-hanoi-2.html"
    hanoi = strict_text(hanoi_path)
    final = re.sub(r"<title>\s*</title>", f"<title>{HANOI_TITLE}</title>", hanoi, count=1)
    if final != hanoi:
        hanoi_path.write_bytes(final.encode("utf-8"))
        changed += 1
    return changed


def add_attribute(tag: str, name: str, value: str) -> str:
    attrs = attrs_of(tag)
    if name in attrs:
        if attrs[name] != value:
            raise fail(f"refusing to replace unexpected {name}={attrs[name]!r}")
        return tag
    return tag[:-1] + f' {name}="{html.escape(value, quote=True)}">'


def repair_accessibility(root: Path) -> int:
    changed = 0
    qr_path = root / "frontmatter-7.html"
    qr = strict_text(qr_path)
    qr_hits = 0

    def fix_qr(match: re.Match[str]) -> str:
        nonlocal qr_hits
        attrs = attrs_of(match.group(0))
        if match.group("tag") != "img" or attrs.get("src") != "external/images/qrcode.png":
            return match.group(0)
        qr_hits += 1
        return add_attribute(match.group(0), "alt", QR_ALT)

    final = TAG_RE.sub(fix_qr, qr)
    if qr_hits != 1:
        raise fail(f"expected one QR image during repair, found {qr_hits}")
    if final != qr:
        qr_path.write_bytes(final.encode("utf-8"))
        changed += 1

    for relative_path in GEOGEBRA_PATHS:
        path = root / relative_path
        text = strict_text(path)
        hits = 0

        def fix_iframe(match: re.Match[str]) -> str:
            nonlocal hits
            attrs = attrs_of(match.group(0))
            if match.group("tag") != "iframe" or not attrs.get("src", "").startswith(
                "https://www.geogebra.org/material/iframe/id/rT5MXG9Q/"
            ):
                return match.group(0)
            hits += 1
            tag = add_attribute(match.group(0), "title", HANOI_IFRAME_LABEL)
            return add_attribute(tag, "aria-label", HANOI_IFRAME_LABEL)

        final = TAG_RE.sub(fix_iframe, text)
        if hits != 1:
            raise fail(f"expected one GeoGebra iframe during repair in {path.name}, found {hits}")
        if final != text:
            path.write_bytes(final.encode("utf-8"))
            changed += 1
    return changed


def remove_source_maps(root: Path) -> tuple[int, int, int]:
    map_paths = sorted(root.rglob("*.map"))
    if len(map_paths) != EXPECTED_REAL_MAP_FILES:
        raise fail(f"expected {EXPECTED_REAL_MAP_FILES} real source maps during repair, found {len(map_paths)}")
    for path in map_paths:
        if not relative(root, path).startswith("_static/"):
            raise fail(f"refusing to remove map outside _static: {relative(root, path)}")
        path.unlink()

    changed_files = 0
    removed_refs = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".js", ".css"}:
            continue
        data = path.read_bytes()
        pattern = JS_TERMINAL_MAP_RE if path.suffix.lower() == ".js" else CSS_TERMINAL_MAP_RE
        final, count = pattern.subn(b"", data)
        if count:
            path.write_bytes(final)
            changed_files += 1
            removed_refs += count
    if removed_refs != EXPECTED_RAW_TERMINAL_MAP_REFS:
        raise fail(
            f"removed {removed_refs} terminal source-map references, "
            f"expected {EXPECTED_RAW_TERMINAL_MAP_REFS}"
        )
    return len(map_paths), changed_files, removed_refs


def finalize_staging(root: Path) -> dict[str, object]:
    state, before = classify(root)
    if state == "final-compressed":
        gzip_removed = remove_gzip_artifacts(root)
        state, after = classify(root)
        if state != "final":
            raise fail(f"post-repair state must be final, found {state}")
        return {
            "before": before,
            "after": after,
            "changes": {"gzip_files_removed": gzip_removed},
        }
    if state != "raw":
        raise fail(f"staging input must be raw or final-compressed, found {state}")
    fragment_files, removed, downgraded = repair_fragments(root)
    duplicate_id_files, duplicate_id_values = repair_duplicate_ids(root)
    html_literal_files = replace_literal_profile(root, HTML_LITERAL_REPAIRS, "*.html")
    js_literal_files = replace_literal_profile(root, JS_LITERAL_REPAIRS, "*.js")
    bundle_literal_files = replace_bundle_literals(root)
    catalogue_files = install_runestone_catalogue(root)
    metadata_files = repair_metadata(root)
    accessibility_files = repair_accessibility(root)
    appledouble_removed = remove_appledouble(root)
    gzip_removed = remove_gzip_artifacts(root)
    map_files, map_ref_files, map_refs = remove_source_maps(root)
    state, after = classify(root)
    if state != "final":
        raise fail(f"post-repair state must be final, found {state}")
    return {
        "before": before,
        "after": after,
        "changes": {
            "fragment_files": fragment_files,
            "duplicate_id_files": duplicate_id_files,
            "duplicate_id_values_repaired": duplicate_id_values,
            "dead_autopermalinks_removed": removed,
            "index_jumps_downgraded": downgraded,
            "html_literal_files": html_literal_files,
            "js_literal_files": js_literal_files,
            "bundle_literal_files": bundle_literal_files,
            "runestone_catalogue_files": catalogue_files,
            "metadata_files": metadata_files,
            "accessibility_files": accessibility_files,
            "appledouble_files_removed": appledouble_removed,
            "gzip_files_removed": gzip_removed,
            "map_files_removed": map_files,
            "map_reference_files": map_ref_files,
            "terminal_map_references_removed": map_refs,
        },
    }


def tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        rel = relative(root, path).encode("utf-8")
        digest.update(len(rel).to_bytes(8, "big"))
        digest.update(rel)
        data = path.read_bytes()
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()


def dry_run(root: Path) -> dict[str, object]:
    state, report = classify(root)
    if state == "final":
        return {"mode": "check", "result": "already-final", "report": report, "tree_sha256": tree_digest(root)}
    with tempfile.TemporaryDirectory(prefix="dmoi-html-id-finalizer-") as temporary:
        staging = Path(temporary) / "reader"
        shutil.copytree(root, staging)
        result = finalize_staging(staging)
        result.update({"mode": "check", "result": "raw-profile-finalizes-cleanly", "tree_sha256": tree_digest(staging)})
        return result


def apply(root: Path) -> dict[str, object]:
    state, report = classify(root)
    if state == "final":
        return {"mode": "apply", "result": "already-final", "report": report, "tree_sha256": tree_digest(root)}

    token = uuid.uuid4().hex[:10]
    staging = root.with_name(f".{root.name}.finalize-stage-{token}")
    if staging.exists():
        raise fail(f"staging path unexpectedly exists: {staging}")
    backup = root.with_name(
        f"{root.name}.finalize-backup-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
    )
    shutil.copytree(root, staging)
    try:
        result = finalize_staging(staging)
        digest = tree_digest(staging)
        root.rename(backup)
        try:
            staging.rename(root)
        except BaseException:
            backup.rename(root)
            raise
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging)
        raise
    result.update(
        {
            "mode": "apply",
            "result": "finalized",
            "tree_sha256": digest,
            "backup": str(backup),
        }
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reader", nargs="?", type=Path, default=DEFAULT_READER)
    parser.add_argument("--apply", action="store_true", help="finalize through an audited staging copy")
    args = parser.parse_args()
    root = validate_reader_root(args.reader)
    result = apply(root) if args.apply else dry_run(root)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
