# Panduan Pengguna: Riwayat Jabatan dan Team (Promosi, Demosi, dan Pindah Team di Tengah Bulan)

Dokumen ini menjelaskan cara mencatat perubahan jabatan dan perpindahan team karyawan sales di Odoo Online, dan bagaimana perubahan itu memengaruhi perhitungan insentif. Panduan pemasangan teknis ada di [README.md](README.md) bagian 15 (jabatan) dan 16 (team).

---

## 1. Tujuan dan Prinsip

Jabatan menentukan bobot FTE seseorang. Bila jabatan berubah di tengah bulan, FTE bulan itu dihitung dari **rata-rata tertimbang hari kerja**, bukan dari satu jabatan untuk satu bulan penuh. Perhitungan bulan lain tidak berubah.

Rumus:

`FTE bulan itu = (FTE jabatan lama x jumlah hari) + (FTE jabatan baru x jumlah hari)`, dibagi jumlah hari kerja karyawan di bulan itu.

Contoh: Team (FTE 1,0) sampai 14 Agustus 2026, Lead (FTE 1,5) mulai 15 Agustus 2026.

| Periode | Hari Team | Hari Lead | FTE |
|---|---|---|---|
| Juli 2026 | 31 | 0 | 1,000 |
| Agustus 2026 | 14 | 17 | (14 x 1,0 + 17 x 1,5) / 31 = **1,274** |
| September 2026 | 0 | 30 | 1,500 |

Hari dihitung berdasarkan hari kalender. Nilai FTE Branch dan FTE Individual diambil dari master FTE Designations, dan dihitung terpisah.

Perhitungan ini dipakai di dua tempat:

1. **Cascade Branch Target**: pembagian target individu dan bonus pool.
2. **Calculate**: pembagian pool branch payout antar anggota tim.

---

## 2. Siapa yang Menggunakan

| Peran | Hak |
|---|---|
| VIF Incentive / Administrator | Melihat, menambah, mengubah, dan menghapus riwayat. Mengakses menu Designation History. |
| VIF Incentive / Manager dan Salesperson | Hanya melihat riwayat miliknya (dan bawahannya untuk Manager). |

---

## 3. Sebelum Mulai (sekali saja)

Langkah ini dikerjakan oleh Administrator saat fitur pertama kali dipasang.

1. Pastikan model, field, automation, dan hak akses sudah dibuat (README bagian 15.2).
2. Jalankan **VIF: Backfill Designation History**:
   1. Buka Employees, pilih semua karyawan sales.
   2. Klik menu Action, pilih **VIF: Backfill Designation History**.
   3. Setiap karyawan mendapat satu baris riwayat: jabatan saat ini, mulai dari tanggal *Effective Target Start* (atau 01-01-2000 bila kosong).
3. Buka beberapa karyawan dan pastikan tab **Sales Incentive** menampilkan satu baris di **Designation History**.

Setelah karyawan memiliki riwayat, field **FTE Designation** di form Employee menjadi **hanya-baca**. Jabatan diubah hanya lewat riwayat.

---

## 4. Mencatat Promosi atau Demosi

Langkah yang sama berlaku untuk promosi maupun demosi.

1. Buka Employees, pilih karyawan, lalu tab **Sales Incentive**.
2. Di bagian **Designation History**, klik **Add a line**.
3. Isi:

   | Kolom | Isi |
   |---|---|
   | Designation | Jabatan baru |
   | From | Tanggal pertama jabatan baru berlaku (mis. 15-08-2026) |
   | To | Kosongkan |
   | Note | Opsional (mis. "Promosi Lead, SK 123/2026") |

4. Simpan.

Yang dilakukan sistem secara otomatis:

1. Baris jabatan lama ditutup: kolom **To** diisi tanggal From baru dikurangi satu hari (14-08-2026).
2. Bila tanggal From sudah berlaku, jabatan di form Employee ikut berubah.
3. Perubahan tercatat di chatter baris riwayat (nilai lama, nilai baru, pengguna, waktu).

Alternatif: menu **Sales Incentive > Operations > Designation History** menampilkan seluruh riwayat semua karyawan dan memakai langkah isian yang sama.

### 4.1 Karyawan yang belum punya riwayat

Jika karyawan belum punya riwayat saat baris pertama ditambahkan, sistem membuat baris awal dari **jabatan yang masih tertera di form Employee**, dari tanggal *Effective Target Start*, sampai sehari sebelum tanggal From baris baru.

Konsekuensinya: **jangan mengubah field FTE Designation di Employee lebih dulu**. Tambahkan baris baru di riwayat dengan jabatan baru, dan biarkan form Employee berisi jabatan lama.

### 4.2 Perubahan yang diinput lebih awal

Perubahan boleh diinput sebelum tanggalnya (mis. input 1 Agustus untuk promosi 15 Agustus). Perhitungan insentif langsung memakai tanggal From. Form Employee baru menampilkan jabatan baru pada tanggalnya, setelah **VIF: Sync Current Designation** berjalan (Scheduled Action harian, lihat README 15.2 langkah 7).

### 4.3 Karyawan resign

Isi **Resignation Date** di form Employee seperti biasa. Riwayat jabatan tidak perlu diubah. Baris terakhir dapat dibiarkan terbuka.

---

## 5. Urutan Kerja Bulanan

Lakukan setelah semua perubahan jabatan bulan itu dicatat, biasanya di akhir bulan.

1. Periksa Designation History: semua promosi dan demosi bulan itu sudah tercatat dengan tanggal yang benar.
2. Buka **Branch Targets**, lalu pastikan field **Re-cascade Reason** kosong. Bila terisi, lihat bagian 7.
3. Jalankan **Cascade Branch Target**: Preview, periksa kolom FTE dan Proration, lalu **Apply**.
4. Jalankan **Calculate**.

Pada langkah 3, kolom FTE di Preview untuk karyawan yang berganti jabatan menampilkan **rata-rata tertimbang** (mis. 1,274), bukan 1,0 atau 1,5.

Jika ada perubahan jabatan yang diinput **setelah** Cascade, Calculate otomatis diblokir sampai Cascade dijalankan ulang (centang *Overwrite Existing*).

---

## 6. Mengoreksi Salah Input

### 6.1 Memperbaiki tanggal perubahan

Saat sebuah baris baru diinput, tanggal To baris lama terisi otomatis. Bila tanggal From baris baru diubah **kemudian**, tanggal To baris lama **tidak ikut berubah**. Ubah keduanya, dengan urutan berikut:

| Kasus | Urutan |
|---|---|
| Perubahan ternyata **lebih lambat** (15 Agustus menjadi 20 Agustus) | 1. Ubah From baris baru menjadi 20-08-2026. 2. Ubah To baris lama menjadi 19-08-2026. |
| Perubahan ternyata **lebih awal** (15 Agustus menjadi 10 Agustus) | 1. Ubah To baris lama menjadi 09-08-2026. 2. Ubah From baris baru menjadi 10-08-2026. |

Mengubah From lebih dulu pada kasus kedua ditolak karena kedua baris tumpang tindih.

### 6.2 Jabatan salah pilih

Ubah kolom **Designation** pada baris yang bersangkutan.

### 6.3 Baris riwayat salah dan perlu dihapus

1. Hapus baris yang salah.
2. Buka baris sebelumnya, lalu **kosongkan kolom To** agar jabatan itu berlaku kembali tanpa celah.

Hapus baris hanya bila belum ada periode terkait yang berstatus approved atau locked.

### 6.4 Status periode menentukan prosedur

| Status | Prosedur |
|---|---|
| Periode masih draft atau open, belum ada cascade | Perbaiki riwayat langsung, lalu jalankan Cascade dan Calculate. |
| Sudah Cascade, belum approved | Perbaiki riwayat, jalankan Cascade ulang (Overwrite Existing dicentang), lalu Calculate. |
| Branch Target sudah approved | **Reset to Draft** pada Branch Target, perbaiki riwayat, Cascade ulang, Calculate. |
| Periode **approved** atau **locked** | Sistem menolak perubahan jabatan yang jatuh di periode itu. Reset periode lebih dulu atas persetujuan pihak berwenang. Koreksi bulan yang sudah dibayarkan perlu keputusan bisnis. |

Tanggal perubahan yang dicek adalah tanggal From (kecuali baris pertama) dan tanggal To ditambah satu hari.

---

## 7. Pesan Error dan Peringatan

| Pesan | Penyebab | Tindakan |
|---|---|---|
| `... the "To" date is before the "From" date.` | Tanggal To lebih kecil dari From. | Perbaiki tanggal. |
| `... already holds [jabatan] from [tgl] to [tgl]. Two designations cannot overlap...` | Dua baris karyawan yang sama memiliki rentang tanggal tumpang tindih. | Sesuaikan tanggal salah satu baris (lihat 6.1). |
| `Designation [x] has no FTE...` | Jabatan memiliki FTE Branch dan FTE Individual keduanya nol. | Pilih jabatan lain, atau perbaiki master FTE Designations. |
| `The designation of [nama] changes on [tgl], which is inside period [nama periode] ([status])...` | Perubahan jatuh di periode approved atau locked. | Reset periode, atau jadikan perubahan berlaku di periode yang masih terbuka. |
| `The designation history of [nama] leaves [n] working day(s) of [periode] without a designation...` (saat Cascade Preview) | Ada hari kerja yang tidak tercakup riwayat. | Tutup celah: sesuaikan To baris lama atau From baris baru. |
| Re-cascade Reason: `Designation history has a gap for: ...` | Sama dengan di atas, terdeteksi setelah cascade. | Tutup celah, lalu jalankan Cascade ulang. |
| Re-cascade Reason: `Working days or designation changed for: ...` | Jabatan atau hari kerja berubah setelah cascade. | Jalankan Cascade ulang (Overwrite Existing dicentang). |
| `Access Error ... x_incentive_designation_history` | Pengguna belum punya hak akses. | Minta Administrator menambahkan hak akses (README 15.2 langkah 2a). |

---

## 8. Pertanyaan yang Sering Diajukan

**Apakah bulan-bulan sebelumnya ikut berubah?**
Tidak. Hanya bulan yang memuat tanggal perubahan dan bulan sesudahnya yang terpengaruh. Bulan yang sudah approved atau locked tidak dapat diubah.

**Apakah perlu mengisi tanggal To?**
Tidak. Biarkan kosong pada jabatan yang sedang berlaku. Baris sebelumnya ditutup otomatis.

**Apakah FTE Designation di Employee boleh diubah langsung?**
Tidak, setelah karyawan memiliki riwayat field itu hanya-baca. Gunakan riwayat.

**Bagaimana dengan karyawan yang belum punya riwayat?**
Perhitungan memakai jabatan di form Employee, sama seperti sebelumnya.

**Bagaimana dengan pindah cabang atau pindah tipe bisnis (B2B/B2C) di tengah bulan?**
Belum ditangani oleh fitur ini. Hubungi tim implementasi.

**Mengapa flag eligible tidak mengikuti riwayat?**
Flag Branch Incentive Eligible dan Individual Incentive Eligible di Employee masih mengikuti jabatan saat ini. Hal ini hanya relevan bila jabatan lama dan baru berbeda status eligible-nya.

---

## 9. Pindah Team (Cabang atau Tipe Bisnis)

Riwayat yang sama mencatat **team** karyawan (Sales Branch + Business Type). Contoh: Januari sampai Maret di Jakarta, April sampai Juni di Bandung.

### 9.1 Mencatat perpindahan

1. Buka Employees, pilih karyawan, tab **Sales Incentive**, bagian **Designation & Team History**.
2. Klik **Add a line** dan isi:

   | Kolom | Isi |
   |---|---|
   | Designation | Jabatan di team baru (pilih jabatan yang sama bila tidak berubah) |
   | Sales Branch | Cabang baru (mis. Bandung) |
   | Business Type | Tipe bisnis. Kosongkan bila sama dengan sebelumnya. |
   | From | Hari pertama di team baru (mis. 16-04-2026) |
   | To | Kosongkan |

3. Simpan. Baris team lama ditutup otomatis (To = 15-04-2026).

Jika Sales Branch atau Business Type dikosongkan, sistem menyalinnya dari baris sebelumnya. Setelah karyawan punya riwayat, field Sales Branch dan Business Type di form Employee menjadi hanya-baca. Gunakan riwayat untuk mengubahnya.

Perpindahan juga bisa digabung dengan promosi di baris yang sama (jabatan dan team baru sekaligus), atau dicatat sebagai baris terpisah dengan tanggal berbeda.

### 9.2 Pengaruh ke perhitungan

| Komponen | Perlakuan di bulan perpindahan |
|---|---|
| Target individu | Satu baris target per team (kolom Branch Target di daftar target). Besar tiap baris = target cabang x FTE / total FTE x hari di team itu / hari periode. Target karyawan di payout adalah jumlah semua baris. |
| Achievement dan tier | Satu per karyawan. Penjualan dari semua team digabung dan dibandingkan dengan total target. |
| Penjualan per cabang | Tiap transaksi dicatat ke team karyawan pada **tanggal invoice**. Net sales cabang hanya menghitung transaksi yang dibuat saat karyawan berada di cabang itu. |
| Bonus pool | Hari karyawan yang pindah dari suatu team dihitung sebagai kursi kosong di team itu, sama seperti karyawan yang resign. Bonus dibagikan ke karyawan team itu yang bekerja penuh sebulan. |
| Branch payout | Karyawan masuk pool kedua cabang. Bobot FTE dan kontribusi Payout Current ke pool dibagi menurut hari di tiap cabang. Hasil tiap cabang tampil sebagai satu baris di form Payout (tab Branch > Branch Payout per Team). Branch Payout karyawan adalah jumlah barisnya. |
| Carry-forward | Hanya ditambahkan di team tempat karyawan berada pada hari terakhir periode. |

### 9.3 Urutan kerja di bulan perpindahan

1. Pastikan riwayat karyawan lengkap tanpa celah.
2. Jalankan **Cascade Branch Target** untuk **kedua** team (cabang lama dan baru). Karyawan muncul di kedua preview dengan proration masing-masing.
3. Jalankan **Calculate**, baik dari **Incentive Period** (semua team sekaligus) maupun dari tiap **Branch Target**. Calculate dari satu Branch Target hanya memperbarui bagian team itu di baris Branch Payout per Team. Bagian team lain tetap, dan total Branch Payout karyawan adalah jumlah semua bagian. Agar totalnya lengkap, hitung kedua team.

Jika cascade hanya dijalankan untuk satu team, Re-cascade Reason di Branch Target team lainnya berisi "No target yet for: [nama]" dan Calculate diblokir.

### 9.4 Koreksi

Aturan koreksi sama dengan bagian 6. Tambahan untuk perpindahan:

| Kasus | Tindakan |
|---|---|
| Tanggal pindah salah | Ubah From baris team baru dan To baris team lama (urutan di 6.1). Jalankan Cascade untuk kedua team lagi (Overwrite Existing dicentang). |
| Karyawan ternyata tidak pindah | Hapus baris team baru, kosongkan To baris team lama, lalu Cascade ulang kedua team. Baris target team baru otomatis dinolkan. |
| Salah pilih cabang | Ubah Sales Branch pada baris riwayat, lalu Cascade ulang kedua team. |

Perubahan yang jatuh di periode approved atau locked ditolak, sama seperti perubahan jabatan.

### 9.5 Yang perlu diketahui

- Paruh bulan di team baru sebelum karyawan tiba tidak dibagikan sebagai bonus, karena bonus hanya berasal dari kursi yang kosong akibat keluar atau resign.
- Payout karyawan yang pindah tercatat di team akhir periode.
- Pindah team belum diuji di Odoo. Gunakan database duplikat lebih dulu.
