/* PersonAI Agents.exe: starts the bundled Python with the desktop launcher, without a console window.
   Layout next to this exe:  runtime\pythonw.exe  (Python + libraries)   app\  (web app, samples). */
#define WIN32_LEAN_AND_MEAN
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <wchar.h>

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR args, int show) {
    (void)inst; (void)prev; (void)args; (void)show;
    wchar_t dir[MAX_PATH], python[MAX_PATH], cmd[MAX_PATH * 2 + 64];
    DWORD n = GetModuleFileNameW(NULL, dir, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) return 1;
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = L'\0';

    _snwprintf(python, MAX_PATH, L"%ls\\runtime\\pythonw.exe", dir);
    python[MAX_PATH - 1] = L'\0';
    if (GetFileAttributesW(python) == INVALID_FILE_ATTRIBUTES) {
        MessageBoxW(NULL, L"Some app files are missing. Please reinstall PersonAI Agents.",
                    L"PersonAI Agents", MB_ICONERROR);
        return 1;
    }
    /* -I: ignore any Python settings on this computer (PYTHONPATH etc.); -X utf8: UTF-8 everywhere. */
    _snwprintf(cmd, sizeof(cmd) / sizeof(cmd[0]), L"\"%ls\" -I -X utf8 -m research_agent.desktop", python);
    cmd[sizeof(cmd) / sizeof(cmd[0]) - 1] = L'\0';

    STARTUPINFOW si = { sizeof(si) };
    PROCESS_INFORMATION pi;
    if (!CreateProcessW(python, cmd, NULL, NULL, FALSE, 0, NULL, dir, &si, &pi)) {
        MessageBoxW(NULL, L"PersonAI Agents couldn't start.", L"PersonAI Agents", MB_ICONERROR);
        return 1;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
