/*
 * wmic.exe stand-in for the Boom Beach launcher under Wine / Proton.
 *
 * The launcher (Electron, "check-disk-space" npm package) runs
 *     wmic logicaldisk get size,freespace,caption
 * and parses the output. Windows' wmic writes plain text into a pipe, but
 * Wine's writes UTF-16 with a byte-order mark, so the parser never finds
 * "C:" and the launcher refuses to install the game ("NoMatchError").
 *
 * This tiny program answers "logicaldisk get ..." itself, in plain ASCII and
 * in the same layout as Windows (columns sorted by name), and hands every
 * other command to Wine's real wmic.exe unchanged.
 *
 * Build: x86_64-w64-mingw32-gcc -Os -s -o wmic.exe wmic_fix.c
 * Part of Playrax (GPL-3.0-or-later).
 */
#include <windows.h>
#include <stdio.h>
#include <string.h>

#define MAX_COLS 8

static const char *KNOWN[] = {"Caption", "DeviceID", "DriveType", "FileSystem", "FreeSpace", "Name", "Size",
                              "VolumeName"};

static int known_index(const char *name)
{
    for (int i = 0; i < (int)(sizeof(KNOWN) / sizeof(KNOWN[0])); i++)
        if (lstrcmpiA(KNOWN[i], name) == 0)
            return i;
    return -1;
}

static int cmp_names(const void *a, const void *b)
{
    return lstrcmpiA(KNOWN[*(const int *)a], KNOWN[*(const int *)b]);
}

static void value_of(int prop, const char *root, char *out, size_t n)
{
    ULARGE_INTEGER free_bytes, total_bytes, total_free;
    char volume[MAX_PATH] = "", fs[MAX_PATH] = "";
    out[0] = 0;
    switch (prop) {
    case 0: case 1: case 5:            /* Caption, DeviceID, Name: "C:" */
        snprintf(out, n, "%c:", root[0]);
        break;
    case 2:
        snprintf(out, n, "%u", GetDriveTypeA(root));
        break;
    case 3:
        if (GetVolumeInformationA(root, NULL, 0, NULL, NULL, NULL, fs, sizeof fs))
            snprintf(out, n, "%s", fs);
        break;
    case 4: case 6:
        if (GetDiskFreeSpaceExA(root, &free_bytes, &total_bytes, &total_free))
            snprintf(out, n, "%llu", (unsigned long long)(prop == 4 ? total_free.QuadPart : total_bytes.QuadPart));
        break;
    case 7:
        if (GetVolumeInformationA(root, volume, sizeof volume, NULL, NULL, NULL, NULL, 0))
            snprintf(out, n, "%s", volume);
        break;
    }
}

static int logicaldisk_get(int argc, char **argv)
{
    int cols[MAX_COLS], ncols = 0;
    char list[1024] = "";
    for (int i = 3; i < argc; i++) {
        strncat(list, argv[i], sizeof list - strlen(list) - 2);
        strcat(list, ",");
    }
    for (char *tok = strtok(list, ", "); tok && ncols < MAX_COLS; tok = strtok(NULL, ", ")) {
        int k = known_index(tok);
        if (k < 0)
            return -1;                         /* something we don't know: let real wmic answer */
        int dup = 0;
        for (int j = 0; j < ncols; j++)
            dup |= cols[j] == k;
        if (!dup)
            cols[ncols++] = k;
    }
    if (ncols == 0)
        return -1;
    qsort(cols, ncols, sizeof cols[0], cmp_names);

    char values[26][MAX_COLS][MAX_PATH];
    int width[MAX_COLS], ndrives = 0;
    char drives[26];
    DWORD mask = GetLogicalDrives();
    for (int c = 0; c < ncols; c++)
        width[c] = (int)strlen(KNOWN[cols[c]]);
    for (int d = 0; d < 26; d++) {
        if (!(mask & (1u << d)))
            continue;
        char root[4] = {(char)('A' + d), ':', '\\', 0};
        UINT type = GetDriveTypeA(root);
        if (type == DRIVE_NO_ROOT_DIR || type == DRIVE_UNKNOWN)
            continue;
        drives[ndrives] = (char)('A' + d);
        for (int c = 0; c < ncols; c++) {
            value_of(cols[c], root, values[ndrives][c], MAX_PATH);
            int w = (int)strlen(values[ndrives][c]);
            if (w > width[c])
                width[c] = w;
        }
        ndrives++;
    }
    (void)drives;
    for (int c = 0; c < ncols; c++)
        printf("%-*s  ", width[c], KNOWN[cols[c]]);
    printf("\n");            /* text mode already turns this into \r\n */
    for (int r = 0; r < ndrives; r++) {
        for (int c = 0; c < ncols; c++)
            printf("%-*s  ", width[c], values[r][c]);
        printf("\n");            /* text mode already turns this into \r\n */
    }
    printf("\n");            /* text mode already turns this into \r\n */
    return 0;
}

static int forward_to_real_wmic(void)
{
    char system_dir[MAX_PATH];
    GetSystemDirectoryA(system_dir, MAX_PATH);
    const char *args = GetCommandLineA();
    /* skip our own program name (quoted or not) */
    if (*args == '"') {
        args = strchr(args + 1, '"');
        args = args ? args + 1 : "";
    } else {
        while (*args && *args != ' ' && *args != '\t')
            args++;
    }
    char cmd[32768];
    snprintf(cmd, sizeof cmd, "\"%s\\wbem\\wmic.exe\"%s", system_dir, args);
    STARTUPINFOA si = {sizeof si};
    PROCESS_INFORMATION pi;
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    si.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    if (!CreateProcessA(NULL, cmd, NULL, NULL, TRUE, 0, NULL, NULL, &si, &pi))
        return 1;
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return (int)code;
}

int main(int argc, char **argv)
{
    if (argc >= 4 && lstrcmpiA(argv[1], "logicaldisk") == 0 && lstrcmpiA(argv[2], "get") == 0
        && logicaldisk_get(argc, argv) == 0)
        return 0;
    return forward_to_real_wmic();
}
