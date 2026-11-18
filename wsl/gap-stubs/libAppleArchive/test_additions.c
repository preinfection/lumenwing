#define _GNU_SOURCE
#include "AppleArchive_additions.h"

#include <assert.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void test_in_memory_aar_roundtrip(void) {
    uint8_t mem_buf[8192];
    memset(mem_buf, 0, sizeof(mem_buf));

    AAByteStream out_bs = AAMemoryOutputStreamOpen(mem_buf, sizeof(mem_buf));
    assert(out_bs != NULL);
    AAArchiveStream enc = AAArchiveStreamCreate(out_bs, 1 /* encode */);
    assert(enc != NULL);

    /* Entry 1: directory */
    AAHeader dir_h = AAHeaderCreate();
    AAHeaderSetFieldUInt(dir_h, UINT32_MAX, AA_FIELD_C("TYP"), AA_ENTRY_TYPE_DIR);
    AAHeaderSetFieldString(dir_h, UINT32_MAX, AA_FIELD_C("PAT"), "Payload", 7);
    AAHeaderSetFieldUInt(dir_h, UINT32_MAX, AA_FIELD_C("MOD"), 0755);
    assert(AAArchiveStreamWriteHeader(enc, dir_h) == 0);
    AAHeaderDestroy(dir_h);

    /* Entry 2: regular file with DAT blob */
    const char *msg = "DeviceHub .aar payload contents verified!";
    size_t msg_len = strlen(msg);
    AAHeader file_h = AAHeaderCreate();
    AAHeaderSetFieldUInt(file_h, UINT32_MAX, AA_FIELD_C("TYP"), AA_ENTRY_TYPE_REG);
    AAHeaderSetFieldString(file_h, UINT32_MAX, AA_FIELD_C("PAT"), "Payload/manifest.json", 21);
    AAHeaderSetFieldUInt(file_h, UINT32_MAX, AA_FIELD_C("MOD"), 0644);
    AAHeaderSetFieldBlob(file_h, UINT32_MAX, AA_FIELD_C("DAT"), msg_len);
    assert(AAArchiveStreamWriteHeader(enc, file_h) == 0);
    assert(AAArchiveStreamWriteBlob(enc, AA_FIELD_C("DAT"), msg, msg_len) == 0);
    AAHeaderDestroy(file_h);

    assert(AAArchiveStreamClose(enc) == 0);
    size_t aar_size = 0;
    assert(AAMemoryOutputStreamCloseWithSize(out_bs, &aar_size) > 0);
    assert(aar_size > 20);
    assert(memcmp(mem_buf, "AA01", 4) == 0);

    /* Decode back via AAByteStreamCreateWithMemoryBuffer + AAArchiveStreamCreate */
    AAByteStream in_bs = AAByteStreamCreateWithMemoryBuffer(mem_buf, aar_size);
    assert(in_bs != NULL);
    AAArchiveStream dec = AAArchiveStreamCreate(in_bs, 0 /* decode */);
    assert(dec != NULL);

    AAHeader rh1 = NULL;
    assert(AAArchiveStreamReadHeader(dec, &rh1) == 1 && rh1 != NULL);
    uint64_t typ1 = 0;
    assert(AAHeaderGetFieldUInt(rh1, (uint32_t)AAHeaderGetKeyIndex(rh1, AA_FIELD_C("TYP")), &typ1) == 0);
    assert(typ1 == AA_ENTRY_TYPE_DIR);
    AAHeaderDestroy(rh1);

    AAHeader rh2 = NULL;
    assert(AAArchiveStreamReadHeader(dec, &rh2) == 1 && rh2 != NULL);
    char pat2[128] = "";
    assert(AAHeaderGetFieldString(rh2, (uint32_t)AAHeaderGetKeyIndex(rh2, AA_FIELD_C("PAT")), sizeof(pat2), pat2, NULL) == 0);
    assert(strcmp(pat2, "Payload/manifest.json") == 0);
    uint64_t bsz = 0, boff = 99;
    assert(AAHeaderGetFieldBlob(rh2, (uint32_t)AAHeaderGetKeyIndex(rh2, AA_FIELD_C("DAT")), &bsz, &boff) == 0);
    assert(bsz == msg_len && boff == 0);

    char read_payload[128] = "";
    assert(AAArchiveStreamReadBlob(dec, AA_FIELD_C("DAT"), read_payload, msg_len) == 0);
    assert(memcmp(read_payload, msg, msg_len) == 0);
    AAHeaderDestroy(rh2);

    /* Clean EOF */
    AAHeader rh3 = NULL;
    assert(AAArchiveStreamReadHeader(dec, &rh3) == 0 && rh3 == NULL);
    assert(AAArchiveStreamClose(dec) == 0);
    assert(AAByteStreamClose(in_bs) == 0);
    printf("  [PASS] in-memory .aar (AA01) encode/decode roundtrip (%zu bytes)\n", aar_size);
}

static void test_compressed_directory_archive_and_extract(void) {
    char src_dir[] = "/tmp/aa-src-XXXXXX";
    char dst_dir[] = "/tmp/aa-dst-XXXXXX";
    assert(mkdtemp(src_dir) != NULL);
    assert(mkdtemp(dst_dir) != NULL);

    char sub[1024], fpath[512], lpath[512], aar_path[512];
    snprintf(sub, sizeof(sub), "%s/Bundle.app", src_dir);
    mkdir(sub, 0755);
    snprintf(fpath, sizeof(fpath), "%s/Bundle.app/Info.plist", src_dir);
    FILE *fp = fopen(fpath, "wb");
    assert(fp != NULL);
    const char *plist_txt = "<plist><dict><key>CFBundleName</key><string>DeviceHubTest</string></dict></plist>\n";
    fwrite(plist_txt, 1, strlen(plist_txt), fp);
    fclose(fp);
    snprintf(lpath, sizeof(lpath), "%s/Bundle.app/CurrentPlist", src_dir);
    assert(symlink("Info.plist", lpath) == 0);

    snprintf(aar_path, sizeof(aar_path), "%s/archive.aar", dst_dir);

    /* Archive directory -> ZLIB-compressed .aar file */
    AAFieldKeySet ks = AAFieldKeySetCreateWithString("TYP,PAT,LNK,MOD,DAT,UID,GID,MTM");
    assert(ks != NULL && AAFieldKeySetGetKeyCount(ks) == 8);
    char ser[64];
    assert(AAFieldKeySetSerialize(ks, sizeof(ser), ser) == 0);

    AAPathList pl = AAPathListCreateWithDirectoryContents(src_dir, "Bundle.app", NULL, NULL, 0, 1);
    assert(pl != NULL);

    AAByteStream raw_out = AAFileStreamOpenWithPath(aar_path, O_CREAT | O_TRUNC | O_WRONLY, 0644);
    assert(raw_out != NULL);
    AAByteStream cmp_out = AACompressionOutputStreamOpen(raw_out, AA_COMPRESSION_ALGORITHM_ZLIB, 65536, 0, 1);
    assert(cmp_out != NULL);
    AAArchiveStream enc = AAEncodeArchiveOutputStreamOpen(cmp_out, NULL, NULL, 0, 1);
    assert(enc != NULL);

    assert(AAArchiveStreamWritePathList(enc, pl, ks, src_dir, NULL, NULL, 0, 1) == 0);
    assert(AAArchiveStreamClose(enc) == 0);
    assert(AAByteStreamClose(cmp_out) == 0);
    assert(AAByteStreamClose(raw_out) == 0);
    AAPathListDestroy(pl);
    AAFieldKeySetDestroy(ks);

    /* Decompress + extract into dst_dir/out */
    char out_sub[512];
    snprintf(out_sub, sizeof(out_sub), "%s/out", dst_dir);
    mkdir(out_sub, 0755);

    AAByteStream raw_in = AAFileStreamOpenWithPath(aar_path, O_RDONLY, 0);
    assert(raw_in != NULL);
    AAByteStream dec_in = AADecompressionInputStreamOpen(raw_in, 0, 1);
    assert(dec_in != NULL);
    AAArchiveStream dec_as = AADecodeArchiveInputStreamOpen(dec_in, NULL, NULL, 0, 1);
    AAArchiveStream ext_as = AAExtractArchiveOutputStreamOpen(out_sub, NULL, NULL, 0, 1);
    ssize_t entries = AAArchiveStreamProcess(dec_as, ext_as, NULL, NULL, 0, 1);
    assert(entries == 3); /* Bundle.app dir + Info.plist + CurrentPlist symlink */
    AAArchiveStreamClose(ext_as);
    AAArchiveStreamClose(dec_as);
    AAByteStreamClose(dec_in);
    AAByteStreamClose(raw_in);

    /* Verify extracted file and symlink */
    char ext_file[1024], ext_link[1024], link_val[256] = "", read_buf[256] = "";
    snprintf(ext_file, sizeof(ext_file), "%s/Bundle.app/Info.plist", out_sub);
    snprintf(ext_link, sizeof(ext_link), "%s/Bundle.app/CurrentPlist", out_sub);
    FILE *rf = fopen(ext_file, "rb");
    assert(rf != NULL);
    size_t nr = fread(read_buf, 1, sizeof(read_buf) - 1, rf);
    fclose(rf);
    assert(nr == strlen(plist_txt) && strcmp(read_buf, plist_txt) == 0);
    ssize_t lr = readlink(ext_link, link_val, sizeof(link_val) - 1);
    assert(lr > 0 && strcmp(link_val, "Info.plist") == 0);

    /* Clean temp directories */
    unlink(fpath); unlink(lpath); rmdir(sub); rmdir(src_dir);
    unlink(ext_file); unlink(ext_link);
    snprintf(sub, sizeof(sub), "%s/Bundle.app", out_sub);
    rmdir(sub); rmdir(out_sub); unlink(aar_path); rmdir(dst_dir);
    printf("  [PASS] compressed directory .aar archive + extract (%zd entries: dir, file, symlink)\n", entries);
}

static void test_entry_index_and_symbol_count(void) {
    AAEntryIndex idx = AAEntryIndexCreate();
    assert(idx != NULL);
    assert(AAEntryIndexAddEntry(idx, "Symbols/App.dSYM/DWARF", 128, 65536, AA_ENTRY_TYPE_REG) == 0);
    assert(AAEntryIndexGetCount(idx) == 1);
    uint64_t off = 0, sz = 0;
    AAEntryType tp = 0;
    assert(AAEntryIndexLookupPath(idx, "Symbols/App.dSYM/DWARF", &off, &sz, &tp) == 0);
    assert(off == 128 && sz == 65536 && tp == AA_ENTRY_TYPE_REG);
    AAEntryIndexDestroy(idx);

    /* Verify dynamic library loads and exports core + AEA symbols */
    void *h = dlopen("./libAppleArchive_additions.so", RTLD_NOW);
    assert(h != NULL);
    const char *spot_checks[] = {
        "AAByteStreamCreateWithMemoryBuffer", "AAArchiveStreamCreate", "AAEntryIndexCreate",
        "AAEncodeArchiveOutputStreamOpen", "AADecodeArchiveInputStreamOpen",
        "AAExtractArchiveOutputStreamOpen", "AAArchiveStreamProcess",
        "AAHeaderCreateWithEncodedData", "AAFieldKeySetCreateWithString",
        "AEAContextCreateWithProfile", "AEADecryptionInputStreamOpen"
    };
    for (size_t i = 0; i < sizeof(spot_checks) / sizeof(spot_checks[0]); i++) {
        assert(dlsym(h, spot_checks[i]) != NULL);
    }
    dlclose(h);
    printf("  [PASS] AAEntryIndex lookup & dynamic symbol verification\n");
}

int main(void) {
    printf("=== libAppleArchive_additions verification suite ===\n");
    test_in_memory_aar_roundtrip();
    test_compressed_directory_archive_and_extract();
    test_entry_index_and_symbol_count();
    printf("ALL libAppleArchive TESTS PASSED.\n");
    return 0;
}
