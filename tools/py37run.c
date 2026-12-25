/* Runs a Python script on the game's own Python 3.7 library, so the mod is
 * compiled and tested by exactly the interpreter that will load it.
 * Usage: py37run <python path> <script.py> [args...]
 */
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

extern void Py_SetPath(const wchar_t *);
extern void Py_InitializeEx(int);
extern int PyRun_SimpleStringFlags(const char *, void *);
extern int Py_FinalizeEx(void);
extern wchar_t *Py_DecodeLocale(const char *, size_t *);
extern void PySys_SetArgvEx(int, wchar_t **, int);
extern int Py_IgnoreEnvironmentFlag;
extern int Py_DontWriteBytecodeFlag;

int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr, "usage: %s <python path> <script.py> [args...]\n", argv[0]);
        return 2;
    }
    FILE *f = fopen(argv[2], "rb");
    if (!f) { perror(argv[2]); return 2; }
    fseek(f, 0, SEEK_END);
    long size = ftell(f);
    fseek(f, 0, SEEK_SET);
    char *source = malloc(size + 1);
    if (fread(source, 1, size, f) != (size_t)size) { perror("read"); return 2; }
    source[size] = 0;
    fclose(f);

    Py_IgnoreEnvironmentFlag = 1;
    Py_DontWriteBytecodeFlag = 1;
    Py_SetPath(Py_DecodeLocale(argv[1], NULL));
    Py_InitializeEx(0);
    wchar_t **wargv = malloc(sizeof(wchar_t *) * (argc - 2));
    for (int i = 2; i < argc; i++) wargv[i - 2] = Py_DecodeLocale(argv[i], NULL);
    PySys_SetArgvEx(argc - 2, wargv, 0);
    int rc = PyRun_SimpleStringFlags(source, NULL);
    if (Py_FinalizeEx() < 0) rc = 1;
    return rc != 0;
}
