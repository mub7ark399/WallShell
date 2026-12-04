/*
 * WallShellPlayer.exe - native video wallpaper player for WallShell.
 *
 * Plays a looping video BEHIND the desktop icons. FFmpeg decodes the video and
 * sends raw frames through a pipe; this program shows them in a "layered" window
 * placed inside the desktop (works with the classic layout and the Windows 11
 * 24H2+ "raised desktop", where Progman holds the icons and the wallpaper layer).
 *
 * Usage:
 *   WallShellPlayer.exe --ffmpeg <ffmpeg.exe> --video <file> [--method 1..4]
 *                       [--status <status.json>] [--log <log.txt>]
 * Methods: 1 = draw + under icons      2 = draw + inside wallpaper layer
 *          3 = hand-off + under icons  4 = hand-off + inside wallpaper layer
 */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

static int W, H;
static HWND g_host, g_progman, g_defview, g_worker;
static HDC g_memdc;
static void *g_bits;
static CRITICAL_SECTION g_cs;
static volatile LONG g_running = 1, g_frames = 0;
static HANDLE g_pipe_read, g_ffproc;
static DWORD g_ffpid;
static int g_method = 1, g_raised = 0;
static WCHAR g_log[MAX_PATH * 2], g_status[MAX_PATH * 2];
#define WM_FRAME (WM_APP + 1)

/* ------------------------------------------------------------------ logging */
static void write_utf8(const WCHAR *path, const WCHAR *text, BOOL append) {
    if (!path[0]) return;
    HANDLE f = CreateFileW(path, append ? FILE_APPEND_DATA : GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           NULL, append ? OPEN_ALWAYS : CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return;
    int n = WideCharToMultiByte(CP_UTF8, 0, text, -1, NULL, 0, NULL, NULL);
    char *buf = (char *)malloc(n);
    WideCharToMultiByte(CP_UTF8, 0, text, -1, buf, n, NULL, NULL);
    DWORD wr;
    WriteFile(f, buf, (DWORD)(n - 1), &wr, NULL);
    free(buf);
    CloseHandle(f);
}

static void plog(const WCHAR *fmt, ...) {
    WCHAR msg[2048], line[2300];
    va_list ap;
    va_start(ap, fmt);
    _vsnwprintf(msg, 2047, fmt, ap);
    va_end(ap);
    msg[2047] = 0;
    SYSTEMTIME t;
    GetLocalTime(&t);
    _snwprintf(line, 2299, L"%04d-%02d-%02d %02d:%02d:%02d  [native player] %ls\r\n",
               t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond, msg);
    line[2299] = 0;
    write_utf8(g_log, line, TRUE);
}

static void status_error(const WCHAR *msg) {
    WCHAR j[1024];
    _snwprintf(j, 1023, L"{\"state\": \"error\", \"msg\": \"%ls\"}", msg);
    j[1023] = 0;
    write_utf8(g_status, j, FALSE);
    plog(L"ERROR: %ls", msg);
}

static void status_playing(const WCHAR *layout) {
    WCHAR j[1024];
    _snwprintf(j, 1023, L"{\"state\": \"playing\", \"host\": %lu, \"decoder\": %lu, \"layout\": \"%ls\", "
                        L"\"size\": \"%dx%d\", \"native\": true}",
               GetCurrentProcessId(), g_ffpid, layout, W, H);
    j[1023] = 0;
    write_utf8(g_status, j, FALSE);
}

/* ------------------------------------------------------------ desktop layers */
static void dump_tree(void) {
    WCHAR out[4096] = L"", cls[64], part[256];
    HWND c = GetWindow(g_progman, GW_CHILD);
    while (c) {
        RECT r;
        GetClassNameW(c, cls, 64);
        GetWindowRect(c, &r);
        _snwprintf(part, 255, L"%ls%ls#%p vis=%d ex=0x%08lX %ldx%ld", out[0] ? L" | " : L"", cls, (void *)c,
                   IsWindowVisible(c) ? 1 : 0, (unsigned long)GetWindowLongPtrW(c, GWL_EXSTYLE),
                   r.right - r.left, r.bottom - r.top);
        wcsncat(out, part, 4095 - wcslen(out));
        c = GetWindow(c, GW_HWNDNEXT);
    }
    plog(L"Progman children, top to bottom: %ls", out);
}

typedef struct { HWND found; } EnumCtx;
static BOOL CALLBACK enum_classic(HWND h, LPARAM lp) {
    if (FindWindowExW(h, NULL, L"SHELLDLL_DefView", NULL)) {
        HWND w = FindWindowExW(NULL, h, L"WorkerW", NULL);
        if (w) { ((EnumCtx *)lp)->found = w; return FALSE; }
    }
    return TRUE;
}

static void find_layers(void) {
    DWORD_PTR res;
    g_progman = FindWindowW(L"Progman", NULL);
    SendMessageTimeoutW(g_progman, 0x052C, 0xD, 0x1, SMTO_NORMAL, 1000, &res);
    SendMessageTimeoutW(g_progman, 0x052C, 0, 0, SMTO_NORMAL, 1000, &res);
    Sleep(200);
    g_defview = FindWindowExW(g_progman, NULL, L"SHELLDLL_DefView", NULL);
    LONG_PTR ex = GetWindowLongPtrW(g_progman, GWL_EXSTYLE);
    g_raised = (g_defview != NULL) || (ex & WS_EX_NOREDIRECTIONBITMAP);
    g_worker = NULL;
    if (g_raised) {
        long best = -1;
        HWND c = NULL;
        while ((c = FindWindowExW(g_progman, c, L"WorkerW", NULL)) != NULL) {
            RECT r;
            GetWindowRect(c, &r);
            long a = (r.right - r.left) * (r.bottom - r.top);
            if (a > best) { best = a; g_worker = c; }
        }
    } else {
        EnumCtx ctx = {0};
        EnumWindows(enum_classic, (LPARAM)&ctx);
        g_worker = ctx.found ? ctx.found : g_progman;
    }
    plog(L"layout=%ls progman=%p exstyle=0x%08lX icons=%p wallpaperWorker=%p screen=%dx%d",
         g_raised ? L"raised" : L"classic", (void *)g_progman, (unsigned long)ex, (void *)g_defview,
         (void *)g_worker, W, H);
}

static void make_child(HWND h, BOOL layered) {
    LONG_PTR st = GetWindowLongPtrW(h, GWL_STYLE);
    st &= ~(WS_POPUP | WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX);
    SetWindowLongPtrW(h, GWL_STYLE, st | WS_CHILD | WS_VISIBLE);
    LONG_PTR ex = GetWindowLongPtrW(h, GWL_EXSTYLE);
    ex = (ex & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE;
    if (layered) ex |= WS_EX_LAYERED;
    SetWindowLongPtrW(h, GWL_EXSTYLE, ex);
}

static const WCHAR *place_host(void) {
    int x = -GetSystemMetrics(SM_XVIRTUALSCREEN), y = -GetSystemMetrics(SM_YVIRTUALSCREEN);
    BOOL inside = (g_method == 2 || g_method == 4);
    if (g_raised && inside && g_worker) {
        make_child(g_host, TRUE);
        SetParent(g_host, g_worker);
        SetWindowPos(g_host, HWND_TOP, 0, 0, W, H, SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_SHOWWINDOW);
        return L"raised/inside-wallpaper";
    }
    if (g_raised) {
        make_child(g_host, TRUE);
        SetParent(g_host, g_progman);
        SetWindowPos(g_host, g_defview, x, y, W, H, SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_SHOWWINDOW);
        if (g_worker)
            SetWindowPos(g_worker, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
        return L"raised/under-icons";
    }
    make_child(g_host, TRUE);
    SetParent(g_host, g_worker);
    SetWindowPos(g_host, HWND_TOP, x, y, W, H, SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_SHOWWINDOW);
    return L"classic";
}

/* -------------------------------------------------------------- drawing */
static BOOL push_frame(void) {
    if (g_method == 3 || g_method == 4) {
        SIZE sz = {W, H};
        POINT src = {0, 0};
        BLENDFUNCTION bf = {AC_SRC_OVER, 0, 255, 0};
        return UpdateLayeredWindow(g_host, NULL, NULL, &sz, g_memdc, &src, 0, &bf, ULW_OPAQUE);
    }
    HDC dc = GetDC(g_host);
    BOOL ok = BitBlt(dc, 0, 0, W, H, g_memdc, 0, 0, SRCCOPY);
    GdiFlush();
    ReleaseDC(g_host, dc);
    return ok;
}

static LRESULT CALLBACK wndproc(HWND h, UINT m, WPARAM wp, LPARAM lp) {
    switch (m) {
    case WM_ERASEBKGND: return 1;
    case WM_MOUSEACTIVATE: return MA_NOACTIVATE;
    case WM_PAINT: {
        PAINTSTRUCT ps;
        HDC dc = BeginPaint(h, &ps);
        if (g_method == 1 || g_method == 2) {
            EnterCriticalSection(&g_cs);
            BitBlt(dc, 0, 0, W, H, g_memdc, 0, 0, SRCCOPY);
            LeaveCriticalSection(&g_cs);
        }
        EndPaint(h, &ps);
        return 0;
    }
    case WM_DESTROY: PostQuitMessage(0); return 0;
    }
    return DefWindowProcW(h, m, wp, lp);
}

/* -------------------------------------------------------------- decoder */
static DWORD WINAPI reader(LPVOID unused) {
    (void)unused;
    size_t fb = (size_t)W * H * 4;
    unsigned char *buf = (unsigned char *)malloc(fb);
    while (g_running) {
        size_t n = 0;
        while (n < fb) {
            DWORD got = 0;
            DWORD want = (DWORD)((fb - n) > (1u << 20) ? (1u << 20) : (fb - n));
            if (!ReadFile(g_pipe_read, buf + n, want, &got, NULL) || got == 0) {
                g_running = 0;
                break;
            }
            n += got;
        }
        if (n < fb) break;
        EnterCriticalSection(&g_cs);
        memcpy(g_bits, buf, fb);
        LeaveCriticalSection(&g_cs);
        PostMessageW(g_host, WM_FRAME, 0, 0);
    }
    free(buf);
    PostMessageW(g_host, WM_CLOSE, 0, 0);
    return 0;
}

static BOOL start_ffmpeg(const WCHAR *ffmpeg, const WCHAR *video) {
    SECURITY_ATTRIBUTES sa = {sizeof(sa), NULL, TRUE};
    HANDLE wr;
    if (!CreatePipe(&g_pipe_read, &wr, &sa, 1 << 22)) return FALSE;
    SetHandleInformation(g_pipe_read, HANDLE_FLAG_INHERIT, 0);
    WCHAR cmd[4096];
    _snwprintf(cmd, 4095,
               L"\"%ls\" -loglevel quiet -nostdin -stream_loop -1 -re -i \"%ls\" -an -vf "
               L"\"scale=%d:%d:force_original_aspect_ratio=increase:flags=bicubic,crop=%d:%d,fps=30,format=bgra\" "
               L"-f rawvideo pipe:1",
               ffmpeg, video, W, H, W, H);
    cmd[4095] = 0;
    STARTUPINFOW si = {0};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdOutput = wr;
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    PROCESS_INFORMATION pi;
    /* a job object makes sure FFmpeg stops when this player stops (even if killed) */
    HANDLE job = CreateJobObjectW(NULL, NULL);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION li = {0};
    li.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    SetInformationJobObject(job, JobObjectExtendedLimitInformation, &li, sizeof(li));
    if (!CreateProcessW(NULL, cmd, NULL, NULL, TRUE, CREATE_NO_WINDOW | CREATE_SUSPENDED, NULL, NULL, &si, &pi)) {
        CloseHandle(wr);
        return FALSE;
    }
    AssignProcessToJobObject(job, pi.hProcess);
    ResumeThread(pi.hThread);
    CloseHandle(pi.hThread);
    CloseHandle(wr);
    g_ffproc = pi.hProcess;
    g_ffpid = pi.dwProcessId;
    return TRUE;
}

/* -------------------------------------------------------------- main */
int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, LPWSTR cmdline, int show) {
    (void)prev; (void)cmdline; (void)show;
    int argc;
    LPWSTR *argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    const WCHAR *ffmpeg = L"ffmpeg.exe", *video = NULL;
    g_log[0] = g_status[0] = 0;
    for (int i = 1; i + 1 < argc; i += 2) {
        if (!wcscmp(argv[i], L"--ffmpeg")) ffmpeg = argv[i + 1];
        else if (!wcscmp(argv[i], L"--video")) video = argv[i + 1];
        else if (!wcscmp(argv[i], L"--method")) g_method = _wtoi(argv[i + 1]);
        else if (!wcscmp(argv[i], L"--status")) wcsncpy(g_status, argv[i + 1], MAX_PATH * 2 - 1);
        else if (!wcscmp(argv[i], L"--log")) wcsncpy(g_log, argv[i + 1], MAX_PATH * 2 - 1);
    }
    if (g_method < 1 || g_method > 4) g_method = 1;
    if (!video) { status_error(L"no video given"); return 1; }

    W = GetSystemMetrics(SM_CXSCREEN);
    H = GetSystemMetrics(SM_CYSCREEN);
    InitializeCriticalSection(&g_cs);

    WNDCLASSEXW wc = {sizeof(wc)};
    wc.lpfnWndProc = wndproc;
    wc.hInstance = inst;
    wc.lpszClassName = L"WallShellNativeVideo";
    RegisterClassExW(&wc);
    g_host = CreateWindowExW(WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, wc.lpszClassName,
                             L"WallShell native video", WS_POPUP, 0, 0, W, H, NULL, NULL, inst, NULL);
    if (!g_host) { status_error(L"could not create the video window"); return 1; }

    BITMAPINFO bi = {0};
    bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    bi.bmiHeader.biWidth = W;
    bi.bmiHeader.biHeight = -H;  /* top-down */
    bi.bmiHeader.biPlanes = 1;
    bi.bmiHeader.biBitCount = 32;
    bi.bmiHeader.biCompression = BI_RGB;
    g_memdc = CreateCompatibleDC(NULL);
    HBITMAP dib = CreateDIBSection(g_memdc, &bi, DIB_RGB_COLORS, &g_bits, NULL, 0);
    SelectObject(g_memdc, dib);
    memset(g_bits, 0, (size_t)W * H * 4);

    if (g_method == 3 || g_method == 4) push_frame();
    else SetLayeredWindowAttributes(g_host, 0, 255, LWA_ALPHA);   /* opaque, BEFORE SetParent */

    find_layers();
    const WCHAR *layout = place_host();
    WCHAR layout_m[96];
    _snwprintf(layout_m, 95, L"%ls (native, method %d)", layout, g_method);
    layout_m[95] = 0;
    plog(L"host=%p parentNow=%p visible=%d hostExstyle=0x%08lX", (void *)g_host, (void *)GetParent(g_host),
         IsWindowVisible(g_host) ? 1 : 0, (unsigned long)GetWindowLongPtrW(g_host, GWL_EXSTYLE));
    dump_tree();

    if (!start_ffmpeg(ffmpeg, video)) { status_error(L"could not start FFmpeg"); return 1; }
    CreateThread(NULL, 0, reader, NULL, 0, NULL);

    DWORD t0 = GetTickCount();
    MSG msg;
    BOOL reported = FALSE;
    SetTimer(g_host, 1, 500, NULL);
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        if (msg.message == WM_FRAME) {
            EnterCriticalSection(&g_cs);
            BOOL ok = push_frame();
            LeaveCriticalSection(&g_cs);
            InterlockedIncrement(&g_frames);
            if (!reported) {
                plog(L"first frame: %ls=%ls (error %lu)", (g_method >= 3) ? L"UpdateLayeredWindow" : L"BitBlt",
                     ok ? L"OK" : L"FAILED", GetLastError());
                if (!ok) { status_error(L"Windows refused the video frames"); break; }
                status_playing(layout_m);
                plog(L"Video playing (%ls)", layout_m);
                reported = TRUE;
            }
            continue;
        }
        if (msg.message == WM_TIMER && !reported && GetTickCount() - t0 > 12000) {
            status_error(L"FFmpeg couldn't read this video");
            break;
        }
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    g_running = 0;
    if (g_ffproc) TerminateProcess(g_ffproc, 0);
    DestroyWindow(g_host);
    return 0;
}
