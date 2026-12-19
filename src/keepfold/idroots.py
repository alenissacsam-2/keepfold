"""Indonesian roots and the words that only look affixed, for `keepfold.idaffix`.

ROOTS: common Indonesian root words (4 or more letters, plus the few 3-letter roots that take
menge-). A query that is not in Indonesian by the two-marker test (`langpack.engaged`) still has
its words expanded when a root of the word is in this set (`belajar mesin`, two words, holds no
marker). It is a gate and nothing else: a word is never changed into a root only because the root
is listed. Written from everyday and campus vocabulary, 18 Dec 2026, before the affix bench set
was scored; not a dictionary. Add a root here when a real query misses.

LOOKS_AFFIXED: real roots and loanwords that pass the strip rules as if they were affixed
(`mereka`, `menara`, `diskusi`, `berita`): they stay whole in every query.
"""

ROOTS = frozenset(
    """
    abai abu acara adil agama ajak ajar akal akhir aksi aktif akun alam alamat alas alat alir
    amal ambil aman ampun anak angka angkat angkut anjur antar antara apung arah arti asah asal
    asam asap asuh atur awal awas ayun
    baca badan bagi bahagia bahas baik bajak baju baku balik bangun bangkit bantu barang baru
    basah batal batas bawa bayar bayang beban beda begitu bekas beku beli benar bentuk bentang
    beri berkas bersih bicara bidik bina bingung bisik bocor bohong bola boleh bongkar buang
    buat buka buku bukti bumbu bunga bunyi buru butuh
    cabut cahaya campur cantik capai cari cegah cepat cerita cetak cinta contoh cuci curiga
    dagang dahulu dalam damai dandan dapat dasar datang debat dekat dengar derita desak detik
    diam dirikan dorong duduk dukung dulu
    edar ejek ekor ketik emas encer enak entah erat
    fokus
    gabung gagal gaji galak ganti garis gaul gelar gembira gerak getar giat gigit gosok guna
    guncang
    habis hadap hadir hafal hajar halang hancur hangat hapus harap harga hasil hati hemat henti
    hias hidup hilang hitung hormat hubung hujan hukum
    ikat ikut impi indah ingat ingin ini inti isi izin
    jadi jaga jago jahit jajan jalan jamin jangka janji jatuh jauh jawab jebak jelas jemput
    jenuh jual juang jumpa jumlah
    kabar kabur kait kaji kali kalah kampung kandung kantor karang karya kasih kata kaya kebun
    kecil kejar kejut kelola keluar kembali kembang kenal kendali kerja kering keruh ketuk
    khawatir kibar kikis kira kirim kosong kuat kumpul kunci kunjung kurang kurung kuasa
    lahir laku lalu lampau lanjut lapor larang latih lawan layan lebih lekat lempar lengkap
    lepas letak libat lihat lindung lipat lompat lukis lulus lupa
    macam mahal main makan maju makna malas mampu mandi mandiri manfaat mantap marah masak
    masuk mati mau mudah mulai muncul mundur murah mulia musuh
    nafas nama nampak nanti naik nikah nilai niat nyala nyanyi nyata
    obat olah omong ongkos orang
    pacu pakai paham pakat panas panggil pangkat panjang pantau papar parkir pasang pasti
    patuh pecah pegang peduli pelan pelihara pemuda penuh perang perhati periksa persen
    pikir pilih pimpin pindah pinjam pintar pisah potong praktik pukul pulang pulih punya
    putar putus
    rabun rajin rakit ramah ramai rancang rapat rasa rawat rebus reka rencana renang rindu
    robek rugi ruang rumah runtuh
    sabar sadar sahabat saing sakit salah salin sama sambut sampai sampul sangka santai sapa
    sapu sarana sasar satu sayang sebar sedia sedih segar sehat sejuk selesai sembuh sempat
    senang sendiri serah serang serta siap sibuk siram sisa skripsi sorot suap suara subur
    sukses suling sumbang sunting surat susun suruh susul
    tabung tahan temu tahu tahun tajam tak tamat tampil tanam tanda tangan tanggap tangkap tanya
    tarik tata tawar tegas teliti teman tempat tempuh tenang tentu tepat terang tetap tiba
    tidur tiru titip tolak tolong tonton tukar tulis tumbuh tunggu tunjuk turun tutup tutur
    ubah ucap udara ukur ulang ulas umum ungkap untung urai urus usaha usul utama
    wajib warna waspada wujud
    yakin
    zaman
    cat bom tik las pos
    """.split()
)

LOOKS_AFFIXED = frozenset(
    """
    mereka menara melati mewah merdeka mentah menteri medan mesin menit menu meja memang meski
    mental berita beras berani berat berkas berlian beruang bersama bernama berapa beruntung
    pertama perang peran perak perlu pergi perempuan pelan pesan pesta penting peduli pecah
    pegang pintar pemuda peluang petani
    dingin dinding dimana diri dia dinas disiplin diskusi dimensi digital diagram dialog
    direktur distribusi diploma dinamis dilema diet
    terminal terapi teras terus terima terlalu terigu
    kemarin kenapa kemudian kecil
    """.split()
)
