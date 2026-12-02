/*
 * winpe_qs/winpe_sfx_stub.c
 * Bộ khởi chạy & tự giải nén 1 file (Single-EXE Launcher) thuần Win32 API (NT 5.1 / Subsystem 5.01):
 *   - KHÔNG liên kết C Runtime (/NODEFAULTLIB), KHÔNG gọi LoadLibraryExW(0x0F00) hay AddDllDirectory.
 *   - Chỉ sử dụng KERNEL32.dll & USER32.dll cơ bản có mặt từ Windows XP SP2 -> Win7 PE -> Win11 PE.
 *   - Đọc trực tiếp tài nguyên nén RT_RCDATA (ID=101), giải nén Deflate RFC 1951 + kiểm tra CRC32 trên RAM,
 *     ghi ra %TEMP%\EasyRemoteWinPE_102 và khởi chạy EasyRemoteWinPE_Core.exe.
 */

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

typedef unsigned char  u8;
typedef unsigned short u16;
typedef unsigned int   u32;

#pragma function(memset)
void * __cdecl memset(void *dst, int val, size_t count) {
    u8 *p = (u8 *)dst;
    while (count--) *p++ = (u8)val;
    return dst;
}

#pragma function(memcpy)
void * __cdecl memcpy(void *dst, const void *src, size_t count) {
    u8 *d = (u8 *)dst;
    const u8 *s = (const u8 *)src;
    while (count--) *d++ = *s++;
    return dst;
}

/* ======================== CRC32 Verification ======================== */
static u32 calc_crc32(const u8 *buf, u32 len) {
    u32 crc = 0xFFFFFFFFu;
    u32 i;
    int b;
    for (i = 0; i < len; ++i) {
        crc ^= buf[i];
        for (b = 0; b < 8; ++b) {
            crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
        }
    }
    return ~crc;
}

/* ======================== RFC 1951 Raw Deflate Decoder ======================== */
#define MAXBITS 15
#define MAXLCODES 286
#define MAXDCODES 30
#define MAXCODES (MAXLCODES + MAXDCODES)
#define FIXLCODES 288

typedef struct {
    u8 *out;
    u32 outlen;
    u32 outcnt;
    const u8 *in;
    u32 inlen;
    u32 incnt;
    u32 bitbuf;
    int bitcnt;
} inflate_state;

typedef struct {
    short *count;
    short *symbol;
} huffman_tbl;

static int get_bits(inflate_state *s, int need) {
    u32 val = s->bitbuf;
    while (s->bitcnt < need) {
        if (s->incnt >= s->inlen) return -1;
        val |= (u32)(s->in[s->incnt++]) << s->bitcnt;
        s->bitcnt += 8;
    }
    s->bitbuf = val >> need;
    s->bitcnt -= need;
    return (int)(val & ((1u << need) - 1u));
}

static int decode_sym(inflate_state *s, const huffman_tbl *h) {
    int len, code = 0, first = 0, index = 0;
    u32 bitbuf = s->bitbuf;
    int left = s->bitcnt;
    const short *next = h->count + 1;
    for (len = 1; len <= MAXBITS; ++len) {
        int cnt;
        if (left == 0) {
            if (s->incnt >= s->inlen) return -1;
            bitbuf = s->in[s->incnt++];
            left = 8;
        }
        code |= (int)(bitbuf & 1u);
        bitbuf >>= 1;
        --left;
        cnt = *next++;
        if (code - cnt < first) {
            s->bitbuf = bitbuf;
            s->bitcnt = left;
            return h->symbol[index + (code - first)];
        }
        index += cnt;
        first += cnt;
        first <<= 1;
        code <<= 1;
    }
    return -2;
}

static int construct_huff(huffman_tbl *h, const short *length, int n) {
    int symbol, len, left;
    short offs[MAXBITS + 1];
    for (len = 0; len <= MAXBITS; ++len) h->count[len] = 0;
    for (symbol = 0; symbol < n; ++symbol) (h->count[length[symbol]])++;
    if (h->count[0] == n) return 0;
    left = 1;
    for (len = 1; len <= MAXBITS; ++len) {
        left <<= 1;
        left -= h->count[len];
        if (left < 0) return left;
    }
    offs[1] = 0;
    for (len = 1; len < MAXBITS; ++len) offs[len + 1] = (short)(offs[len] + h->count[len]);
    for (symbol = 0; symbol < n; ++symbol) {
        if (length[symbol] != 0) h->symbol[offs[length[symbol]]++] = (short)symbol;
    }
    return left;
}

static int decode_codes(inflate_state *s, const huffman_tbl *lencode, const huffman_tbl *distcode) {
    static const short lens[29] = {
        3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
        35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258
    };
    static const short lext[29] = {
        0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2,
        3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0
    };
    static const short dists[30] = {
        1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
        257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145,
        8193, 12289, 16385, 24577
    };
    static const short dext[30] = {
        0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6,
        7, 7, 8, 8, 9, 9, 10, 10, 11, 11,
        12, 12, 13, 13
    };
    int symbol;
    do {
        symbol = decode_sym(s, lencode);
        if (symbol < 0) return symbol;
        if (symbol < 256) {
            if (s->outcnt >= s->outlen) return -3;
            s->out[s->outcnt++] = (u8)symbol;
        } else if (symbol > 256) {
            int len, dist, ext;
            symbol -= 257;
            if (symbol >= 29) return -4;
            ext = get_bits(s, lext[symbol]);
            if (ext < 0) return -1;
            len = lens[symbol] + ext;

            symbol = decode_sym(s, distcode);
            if (symbol < 0 || symbol >= 30) return -5;
            ext = get_bits(s, dext[symbol]);
            if (ext < 0) return -1;
            dist = dists[symbol] + ext;
            if ((u32)dist > s->outcnt) return -6;
            if (s->outcnt + (u32)len > s->outlen) return -7;
            while (len--) {
                s->out[s->outcnt] = s->out[s->outcnt - (u32)dist];
                s->outcnt++;
            }
        }
    } while (symbol != 256);
    return 0;
}

static int inflate_raw(u8 *dest, u32 destlen, const u8 *source, u32 sourcelen) {
    static const short order[19] = { 16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15 };
    inflate_state s;
    int last, type, err;
    short lencnt[MAXBITS + 1], lensym[FIXLCODES];
    short distcnt[MAXBITS + 1], distsym[MAXDCODES];
    short lengths[MAXCODES];
    huffman_tbl lencode, distcode;

    s.out = dest; s.outlen = destlen; s.outcnt = 0;
    s.in = source; s.inlen = sourcelen; s.incnt = 0;
    s.bitbuf = 0; s.bitcnt = 0;
    lencode.count = lencnt; lencode.symbol = lensym;
    distcode.count = distcnt; distcode.symbol = distsym;

    do {
        last = get_bits(&s, 1);
        type = get_bits(&s, 2);
        if (last < 0 || type < 0) return -1;
        if (type == 0) {
            u32 len, nlen;
            s.bitbuf = 0; s.bitcnt = 0;
            if (s.incnt + 4 > s.inlen) return -1;
            len = (u32)s.in[s.incnt] | ((u32)s.in[s.incnt + 1] << 8);
            nlen = (u32)s.in[s.incnt + 2] | ((u32)s.in[s.incnt + 3] << 8);
            s.incnt += 4;
            if ((len ^ 0xFFFFu) != nlen) return -2;
            if (s.incnt + len > s.inlen || s.outcnt + len > s.outlen) return -3;
            memcpy(s.out + s.outcnt, s.in + s.incnt, len);
            s.incnt += len; s.outcnt += len;
            err = 0;
        } else if (type == 1) {
            int sym;
            for (sym = 0; sym < 144; ++sym) lengths[sym] = 8;
            for (; sym < 256; ++sym) lengths[sym] = 9;
            for (; sym < 280; ++sym) lengths[sym] = 7;
            for (; sym < FIXLCODES; ++sym) lengths[sym] = 8;
            construct_huff(&lencode, lengths, FIXLCODES);
            for (sym = 0; sym < MAXDCODES; ++sym) lengths[sym] = 5;
            construct_huff(&distcode, lengths, MAXDCODES);
            err = decode_codes(&s, &lencode, &distcode);
        } else if (type == 2) {
            int nlen, ndist, ncode, idx;
            nlen = get_bits(&s, 5) + 257;
            ndist = get_bits(&s, 5) + 1;
            ncode = get_bits(&s, 4) + 4;
            if (nlen < 257 || ndist < 1 || ncode < 4 || nlen > MAXLCODES || ndist > MAXDCODES) return -4;
            for (idx = 0; idx < ncode; ++idx) {
                int v = get_bits(&s, 3);
                if (v < 0) return -1;
                lengths[order[idx]] = (short)v;
            }
            for (; idx < 19; ++idx) lengths[order[idx]] = 0;
            if (construct_huff(&lencode, lengths, 19) != 0) return -5;
            idx = 0;
            while (idx < nlen + ndist) {
                int sym = decode_sym(&s, &lencode);
                if (sym < 0) return sym;
                if (sym < 16) {
                    lengths[idx++] = (short)sym;
                } else {
                    int rep = 0, val = 0;
                    if (sym == 16) {
                        if (idx == 0) return -6;
                        val = lengths[idx - 1];
                        rep = 3 + get_bits(&s, 2);
                    } else if (sym == 17) {
                        rep = 3 + get_bits(&s, 3);
                    } else {
                        rep = 11 + get_bits(&s, 7);
                    }
                    if (rep < 3 || idx + rep > nlen + ndist) return -7;
                    while (rep--) lengths[idx++] = (short)val;
                }
            }
            if (lengths[256] == 0) return -8;
            if (construct_huff(&lencode, lengths, nlen) < 0) return -9;
            if (construct_huff(&distcode, lengths + nlen, ndist) < 0) return -10;
            err = decode_codes(&s, &lencode, &distcode);
        } else {
            return -11;
        }
        if (err != 0) return err;
    } while (!last);

    return (s.outcnt == destlen) ? 0 : -12;
}

/* ======================== String & Path Helpers ======================== */
static int wstr_len(const wchar_t *s) {
    int n = 0;
    while (s && s[n]) ++n;
    return n;
}

static void wstr_copy(wchar_t *dst, const wchar_t *src) {
    while ((*dst++ = *src++) != 0) {}
}

static void wstr_cat(wchar_t *dst, const wchar_t *src) {
    wstr_copy(dst + wstr_len(dst), src);
}

static int wstr_contains_ci(const wchar_t *hay, const wchar_t *needle) {
    int i, j;
    if (!hay || !needle || !needle[0]) return 0;
    for (i = 0; hay[i]; ++i) {
        for (j = 0; needle[j]; ++j) {
            wchar_t c1 = hay[i + j];
            wchar_t c2 = needle[j];
            if (c1 >= L'A' && c1 <= L'Z') c1 += 32;
            if (c2 >= L'A' && c2 <= L'Z') c2 += 32;
            if (c1 != c2) break;
        }
        if (!needle[j]) return 1;
    }
    return 0;
}

static int file_exists_w(const wchar_t *p) {
    DWORD a = GetFileAttributesW(p);
    return (a != INVALID_FILE_ATTRIBUTES) && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

static const wchar_t *skip_argv0(const wchar_t *cmd) {
    if (!cmd) return L"";
    while (*cmd == L' ' || *cmd == L'\t') ++cmd;
    if (*cmd == L'"') {
        ++cmd;
        while (*cmd && *cmd != L'"') ++cmd;
        if (*cmd == L'"') ++cmd;
    } else {
        while (*cmd && *cmd != L' ' && *cmd != L'\t') ++cmd;
    }
    while (*cmd == L' ' || *cmd == L'\t') ++cmd;
    return cmd;
}

/* ======================== Archive Extraction ======================== */
static wchar_t g_relPath[512];
static wchar_t g_outPath[1024];
static wchar_t g_tmpDirBuf[1024];

static void ensure_parent_dirs_fast(const wchar_t *full_file_path) {
    int i;
    wstr_copy(g_tmpDirBuf, full_file_path);
    for (i = 3; g_tmpDirBuf[i]; ++i) {
        if (g_tmpDirBuf[i] == L'\\' || g_tmpDirBuf[i] == L'/') {
            wchar_t saved = g_tmpDirBuf[i];
            g_tmpDirBuf[i] = 0;
            CreateDirectoryW(g_tmpDirBuf, NULL);
            g_tmpDirBuf[i] = saved;
        }
    }
}

static int extract_payload_to_dir(const wchar_t *target_dir) {
    HRSRC hRes;
    HGLOBAL hGlob;
    const u8 *resPtr;
    DWORD resSize;
    u32 rawLen, expectedCrc, fileCount, pos, idx;
    u8 *rawBuf;

    hRes = FindResourceW(NULL, MAKEINTRESOURCEW(101), (LPCWSTR)RT_RCDATA);
    if (!hRes) return -101;
    resSize = SizeofResource(NULL, hRes);
    if (resSize < 16) return -102;
    hGlob = LoadResource(NULL, hRes);
    if (!hGlob) return -103;
    resPtr = (const u8 *)LockResource(hGlob);
    if (!resPtr) return -104;

    if (resPtr[0] != 'E' || resPtr[1] != 'W' || resPtr[2] != 'P' || resPtr[3] != 'E') {
        return -105;
    }
    rawLen = (u32)resPtr[4] | ((u32)resPtr[5] << 8) | ((u32)resPtr[6] << 16) | ((u32)resPtr[7] << 24);
    expectedCrc = (u32)resPtr[8] | ((u32)resPtr[9] << 8) | ((u32)resPtr[10] << 16) | ((u32)resPtr[11] << 24);
    if (rawLen < 4 || rawLen > (256u * 1024u * 1024u)) return -106;

    rawBuf = (u8 *)VirtualAlloc(NULL, rawLen, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (!rawBuf) return -107;

    if (inflate_raw(rawBuf, rawLen, resPtr + 12, resSize - 12) != 0) {
        VirtualFree(rawBuf, 0, MEM_RELEASE);
        return -108;
    }
    if (calc_crc32(rawBuf, rawLen) != expectedCrc) {
        VirtualFree(rawBuf, 0, MEM_RELEASE);
        return -109;
    }

    CreateDirectoryW(target_dir, NULL);
    fileCount = (u32)rawBuf[0] | ((u32)rawBuf[1] << 8) | ((u32)rawBuf[2] << 16) | ((u32)rawBuf[3] << 24);
    pos = 4;

    for (idx = 0; idx < fileCount; ++idx) {
        u16 pathChars;
        u32 dataLen;
        HANDLE hFile;
        DWORD written = 0;

        if (pos + 2 > rawLen) { VirtualFree(rawBuf, 0, MEM_RELEASE); return -110; }
        pathChars = (u16)rawBuf[pos] | ((u16)rawBuf[pos + 1] << 8);
        pos += 2;
        if (pathChars == 0 || pathChars >= 500 || pos + (u32)pathChars * 2 + 4 > rawLen) {
            VirtualFree(rawBuf, 0, MEM_RELEASE);
            return -111;
        }
        memcpy(g_relPath, rawBuf + pos, (size_t)pathChars * 2);
        g_relPath[pathChars] = 0;
        pos += (u32)pathChars * 2;

        dataLen = (u32)rawBuf[pos] | ((u32)rawBuf[pos + 1] << 8) | ((u32)rawBuf[pos + 2] << 16) | ((u32)rawBuf[pos + 3] << 24);
        pos += 4;
        if (pos + dataLen > rawLen) { VirtualFree(rawBuf, 0, MEM_RELEASE); return -112; }

        wstr_copy(g_outPath, target_dir);
        wstr_cat(g_outPath, L"\\");
        wstr_cat(g_outPath, g_relPath);
        ensure_parent_dirs_fast(g_outPath);

        SetFileAttributesW(g_outPath, FILE_ATTRIBUTE_NORMAL);
        hFile = CreateFileW(g_outPath, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
        if (hFile == INVALID_HANDLE_VALUE) {
            VirtualFree(rawBuf, 0, MEM_RELEASE);
            return -113;
        }
        if (dataLen > 0) {
            if (!WriteFile(hFile, rawBuf + pos, dataLen, &written, NULL) || written != dataLen) {
                CloseHandle(hFile);
                VirtualFree(rawBuf, 0, MEM_RELEASE);
                return -114;
            }
        }
        CloseHandle(hFile);
        pos += dataLen;
    }

    VirtualFree(rawBuf, 0, MEM_RELEASE);

    /* Ghi file đánh dấu đã giải nén trọn vẹn */
    {
        HANDLE hMark;
        DWORD wr = 0;
        wstr_copy(g_outPath, target_dir);
        wstr_cat(g_outPath, L"\\.ready_102");
        hMark = CreateFileW(g_outPath, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
        if (hMark != INVALID_HANDLE_VALUE) {
            WriteFile(hMark, "OK", 2, &wr, NULL);
            CloseHandle(hMark);
        }
    }
    return 0;
}

/* ======================== Entry Point (No CRT) ======================== */
static wchar_t g_tempBase[512];
static wchar_t g_targetDir[1024];
static wchar_t g_coreExe[1024];
static wchar_t g_markerFile[1024];
static wchar_t g_selfExe[1024];
static wchar_t g_cmdBuf[2048];

void __stdcall WinMainCRTStartup(void) {
    const wchar_t *extraArgs;
    HANDLE hMutex;
    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    BOOL isSelftest;

    if (!GetTempPathW(500, g_tempBase) || !g_tempBase[0]) {
        wstr_copy(g_tempBase, L"X:\\Windows\\Temp\\");
    }
    wstr_copy(g_targetDir, g_tempBase);
    if (g_targetDir[wstr_len(g_targetDir) - 1] != L'\\') {
        wstr_cat(g_targetDir, L"\\");
    }
    wstr_cat(g_targetDir, L"EasyRemoteWinPE_102");

    wstr_copy(g_coreExe, g_targetDir);
    wstr_cat(g_coreExe, L"\\EasyRemoteWinPE_Core.exe");

    wstr_copy(g_markerFile, g_targetDir);
    wstr_cat(g_markerFile, L"\\.ready_102");

    hMutex = CreateMutexW(NULL, FALSE, L"Local\\EasyRemoteWinPEExtractMutex_102");
    if (hMutex) {
        WaitForSingleObject(hMutex, 30000);
    }

    if (!file_exists_w(g_markerFile) || !file_exists_w(g_coreExe)) {
        int rc = extract_payload_to_dir(g_targetDir);
        if (rc != 0) {
            if (hMutex) {
                ReleaseMutex(hMutex);
                CloseHandle(hMutex);
            }
            MessageBoxW(
                NULL,
                L"Không thể giải nén bộ chạy tạm (vui lòng kiểm tra dung lượng trống của %TEMP%).",
                L"Easy QuickSupport (WinPE)",
                MB_ICONERROR | MB_OK
            );
            ExitProcess((UINT)(2000 + (-rc)));
        }
    }

    if (hMutex) {
        ReleaseMutex(hMutex);
        CloseHandle(hMutex);
    }

    if (GetModuleFileNameW(NULL, g_selfExe, 1000) > 0) {
        SetEnvironmentVariableW(L"EASY_WINPE_OUTER_EXE", g_selfExe);
    }

    extraArgs = skip_argv0(GetCommandLineW());
    isSelftest = wstr_contains_ci(extraArgs, L"--selftest") ? TRUE : FALSE;

    wstr_copy(g_cmdBuf, L"\"");
    wstr_cat(g_cmdBuf, g_coreExe);
    wstr_cat(g_cmdBuf, L"\"");
    if (extraArgs && extraArgs[0]) {
        wstr_cat(g_cmdBuf, L" ");
        wstr_cat(g_cmdBuf, extraArgs);
    }

    memset(&si, 0, sizeof(si));
    si.cb = sizeof(si);
    memset(&pi, 0, sizeof(pi));

    if (!CreateProcessW(
            g_coreExe,
            g_cmdBuf,
            NULL,
            NULL,
            isSelftest,
            0,
            NULL,
            g_targetDir,
            &si,
            &pi)) {
        MessageBoxW(
            NULL,
            L"Không thể khởi chạy tiến trình EasyRemoteWinPE_Core.exe.",
            L"Easy QuickSupport (WinPE)",
            MB_ICONERROR | MB_OK
        );
        ExitProcess(3001);
    }

    if (isSelftest) {
        DWORD exitCode = 0;
        WaitForSingleObject(pi.hProcess, 30000);
        GetExitCodeProcess(pi.hProcess, &exitCode);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        ExitProcess((UINT)exitCode);
    }

    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    ExitProcess(0);
}
