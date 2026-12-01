#include <dlfcn.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void join(char *out, const char *base, const char *suffix) {
    if (snprintf(out, PATH_MAX, "%s/%s", base, suffix) >= PATH_MAX) exit(2);
}

int main(int argc, char **argv) {
    char raw[PATH_MAX], base[PATH_MAX], resources[PATH_MAX], home[PATH_MAX];
    char lib[PATH_MAX], script[PATH_MAX], tcl[PATH_MAX], tk[PATH_MAX], python[PATH_MAX];
    uint32_t length = sizeof(raw);
    if (_NSGetExecutablePath(raw, &length) || !realpath(raw, base)) return 2;
    char *slash = strrchr(base, '/');
    if (!slash) return 2;
    *slash = 0;
    join(resources, base, "../Resources");
    join(home, resources, "runtime");
    join(lib, home, "lib/libpython3.13.dylib");
    join(tcl, home, "lib/tcl8.6");
    join(tk, home, "lib/tk8.6");
    join(python, home, "bin/python3.13");
    join(script, resources, "src/lan_drop.py");
    setenv("PYTHONHOME", home, 1);
    setenv("TCL_LIBRARY", tcl, 1);
    setenv("TK_LIBRARY", tk, 1);
    unsetenv("PYTHONPATH");
    void *runtime = dlopen(lib, RTLD_NOW | RTLD_GLOBAL);
    if (!runtime) { fprintf(stderr, "%s\\n", dlerror()); return 3; }
    int (*start)(int, char **) = dlsym(runtime, "Py_BytesMain");
    if (!start) return 3;
    char **args = calloc((size_t)argc + 5, sizeof(char *));
    if (!args) return 4;
    int n = 0;
    args[n++] = python;
    args[n++] = "-s";
    args[n++] = "-B";
    args[n++] = script;
    for (int i = 1; i < argc; i++) {
        if (strncmp(argv[i], "-psn_", 5) != 0) args[n++] = argv[i];
    }
    int code = start(n, args);
    free(args);
    return code;
}
