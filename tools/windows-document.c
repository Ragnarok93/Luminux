// SPDX-License-Identifier: GPL-3.0-or-later
// CI-only Windows utility. Exercise Win32 file I/O through an installed PE
// application with no C runtime, SDK, external application or user input.
typedef void *Handle;
typedef unsigned long DWord;

__declspec(dllimport) Handle CreateFileW(const unsigned short *, DWord, DWord,
                                        void *, DWord, DWord, Handle);
__declspec(dllimport) int ReadFile(Handle, void *, DWord, DWord *, void *);
__declspec(dllimport) int WriteFile(Handle, const void *, DWord, DWord *, void *);
__declspec(dllimport) int FlushFileBuffers(Handle);
__declspec(dllimport) int CloseHandle(Handle);
__declspec(dllimport) void ExitProcess(unsigned);

static int edit_document(void) {
    unsigned char text[512];
    DWord size, written;
    Handle input = CreateFileW(L"C:\\Project notes.txt", 0x80000000, 0, 0, 3, 0, 0);
    if (input == (Handle)-1) return 41;
    if (!ReadFile(input, text, sizeof(text), &size, 0) || !size || !CloseHandle(input))
        return 42;
    for (DWord i = 0; i < size; ++i) {
        if (text[i] >= 'a' && text[i] <= 'z') text[i] -= 'a' - 'A';
    }
    Handle output = CreateFileW(L"C:\\Reviewed notes.txt", 0x40000000, 0, 0, 2, 0, 0);
    if (output == (Handle)-1) return 43;
    if (!WriteFile(output, text, size, &written, 0) || written != size ||
        !FlushFileBuffers(output) || !CloseHandle(output)) return 44;
    return 0;
}

void entry(void) {
    ExitProcess(edit_document());
}
