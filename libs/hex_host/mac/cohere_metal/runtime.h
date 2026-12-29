#pragma once
#include <dlfcn.h>

// Release builds resolve both C ABIs in the hardened main executable.
// Standalone tests and ordinary Blood builds still use the sibling library.
static inline void *hex_cohere_runtime(void) {
    if (dlsym(RTLD_MAIN_ONLY, "hex_cohere_metal_supported")) return RTLD_MAIN_ONLY;
    return dlopen("@executable_path/libHexCohereMetal.dylib", RTLD_NOW | RTLD_LOCAL);
}
