/*
 * Beyond Software launcher: the program the app icon (macOS) and the Start menu entry (Windows) start.
 *
 * It picks the hub version to run and starts that version's own Python with `-I -B -m beyond_software`, passing its
 * arguments on (-B: never write bytecode into the signed app; the build ships it precompiled). The hub updates itself by unpacking a new version into <hub folder>/hub/<version>/ and naming it in
 * hub/current.txt, so this launcher, and on macOS the signed app around it, never change on an update.
 *
 *   macOS:   the newer of the version inside the app (Contents/Resources/hub, its VERSION file) and the one named in
 *            ~/Library/Application Support/Beyond Software/hub/current.txt; Python: python/bin/python3 (exec).
 *   Windows: the version named in <folder of this program>\hub\current.txt; Python: python\pythonw.exe (no console).
 *   BEYOND_SOFTWARE_HOME, when set, replaces the hub folder (as in the hub itself), for tests and trials.
 *
 * Build: clang -O2 -mmacosx-version-min=14.0 -o beyond-software launcher.c          (macOS)
 *        gcc -O2 -municode -mwindows -o "Beyond Software.exe" launcher.c             (Windows, MinGW-w64)
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PATH_MAX_LEN 4096

/* "1.2.3" -> comparable number; anything else -> -1 */
static long version_number(const char *text) {
    int major = 0, minor = 0, patch = 0;
    if (text == NULL || sscanf(text, "%d.%d.%d", &major, &minor, &patch) != 3) return -1;
    if (major < 0 || minor < 0 || patch < 0 || minor > 9999 || patch > 9999) return -1;
    return ((long)major * 10000L + minor) * 10000L + patch;
}

/* the first line of an open small text file, without spaces or line ends, as a plain version folder name;
   0 when it cannot be read or could leave the hub folder (closes the file) */
static int read_line(FILE *file, char *out, size_t size) {
    size_t length;
    if (file == NULL) return 0;
    if (fgets(out, (int)size, file) == NULL) { fclose(file); return 0; }
    fclose(file);
    length = strlen(out);
    while (length > 0 && (out[length - 1] == '\n' || out[length - 1] == '\r' || out[length - 1] == ' ')) out[--length] = '\0';
    return length > 0 && strchr(out, '/') == NULL && strchr(out, '\\') == NULL && strstr(out, "..") == NULL;
}

#ifdef _WIN32
#include <windows.h>

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR args, int show) {
    wchar_t exe[PATH_MAX_LEN], folder[PATH_MAX_LEN], python[PATH_MAX_LEN], current_w[64], command[32768];
    wchar_t current_path[PATH_MAX_LEN];
    char version[64];
    wchar_t *slash, *home;
    STARTUPINFOW startup;
    PROCESS_INFORMATION process;
    DWORD code = 0;
    (void)instance; (void)previous; (void)show;

    if (!GetModuleFileNameW(NULL, exe, PATH_MAX_LEN)) return 1;
    wcscpy(folder, exe);
    slash = wcsrchr(folder, L'\\');
    if (slash != NULL) *slash = L'\0';
    home = _wgetenv(L"BEYOND_SOFTWARE_HOME");
    if (home != NULL && *home) wcsncpy(folder, home, PATH_MAX_LEN - 1);

    _snwprintf(current_path, PATH_MAX_LEN, L"%ls\\hub\\current.txt", folder);  /* wide: user folders may not be ASCII */
    if (!read_line(_wfopen(current_path, L"r"), version, sizeof version) || version_number(version) < 0) {
        MessageBoxW(NULL, L"Beyond Software is not installed correctly. Please install it again.", L"Beyond Software", MB_ICONERROR);
        return 1;
    }
    MultiByteToWideChar(CP_UTF8, 0, version, -1, current_w, 64);
    _snwprintf(python, PATH_MAX_LEN, L"%ls\\hub\\%ls\\python\\pythonw.exe", folder, current_w);
    if (GetFileAttributesW(python) == INVALID_FILE_ATTRIBUTES) {
        MessageBoxW(NULL, L"Beyond Software is not installed correctly. Please install it again.", L"Beyond Software", MB_ICONERROR);
        return 1;
    }
    _snwprintf(command, 32768, L"\"%ls\" -I -B -m beyond_software %ls", python, args ? args : L"");
    ZeroMemory(&startup, sizeof startup);
    startup.cb = sizeof startup;
    if (!CreateProcessW(python, command, NULL, NULL, FALSE, 0, NULL, NULL, &startup, &process)) return 1;
    if (args != NULL && *args) {  /* a command (not the window): wait for it and pass its exit code on */
        WaitForSingleObject(process.hProcess, INFINITE);
        GetExitCodeProcess(process.hProcess, &code);
    }
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    return (int)code;
}

#else
#include <limits.h>
#include <unistd.h>
#include <mach-o/dyld.h>

int main(int argc, char **argv) {
    char exe[PATH_MAX_LEN], real[PATH_MAX], bundled[PATH_MAX_LEN], user_hub[PATH_MAX_LEN], path[PATH_MAX_LEN];
    char bundled_version[64] = "", user_version[64] = "", chosen[PATH_MAX_LEN], python[PATH_MAX_LEN];
    uint32_t size = sizeof exe;
    char *slash, *home = getenv("BEYOND_SOFTWARE_HOME");
    char **child;
    int i;

    if (_NSGetExecutablePath(exe, &size) != 0 || realpath(exe, real) == NULL) return 1;
    slash = strrchr(real, '/');
    if (slash != NULL) *slash = '\0';
    snprintf(bundled, sizeof bundled, "%s/../Resources/hub", real);
    if (home != NULL && *home) snprintf(user_hub, sizeof user_hub, "%s/hub", home);
    else snprintf(user_hub, sizeof user_hub, "%s/Library/Application Support/Beyond Software/hub", getenv("HOME") ? getenv("HOME") : "");

    snprintf(path, sizeof path, "%s/VERSION", bundled);
    read_line(fopen(path, "r"), bundled_version, sizeof bundled_version);
    snprintf(path, sizeof path, "%s/current.txt", user_hub);
    read_line(fopen(path, "r"), user_version, sizeof user_version);

    if (version_number(user_version) > version_number(bundled_version)) {
        snprintf(chosen, sizeof chosen, "%s/%s", user_hub, user_version);  /* a self-update newer than the app */
    } else {
        snprintf(chosen, sizeof chosen, "%s", bundled);
    }
    snprintf(python, sizeof python, "%s/python/bin/python3", chosen);
    if (access(python, X_OK) != 0) {
        fprintf(stderr, "Beyond Software is not installed correctly (no %s). Please install it again.\n", python);
        return 1;
    }
    child = calloc((size_t)argc + 5, sizeof *child);
    if (child == NULL) return 1;
    child[0] = python;
    child[1] = "-I";
    child[2] = "-B";  /* never write bytecode into the app: it would break the app's signature */
    child[3] = "-m";
    child[4] = "beyond_software";
    for (i = 1; i < argc; i++) child[i + 4] = argv[i];
    execv(python, child);
    perror("Beyond Software");
    return 1;
}
#endif
