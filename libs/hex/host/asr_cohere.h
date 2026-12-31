// Cohere model loading included once by asr_shim.c on all platforms.
static int64_t stash_text(HexAsrShim *, const char *, uint64_t, uint8_t *, size_t);
#ifdef __APPLE__
#include "mac/cohere_metal/adapter.h"
#endif

uint64_t hex_asr_shim_load_cohere(const uint8_t *path, size_t len, uint64_t use_gpu,
                                  uint64_t *caps, size_t n_caps, uint8_t *out, size_t cap) {
    const char *reason = "Cohere Metal requires macOS";
#ifdef __APPLE__
    char *error = NULL;
    if (!use_gpu) reason = "Cohere Metal requires GPU acceleration";
    else if (!path || !len || len > 4095u || memchr(path, 0, len) || !caps || n_caps < 7u)
        reason = "invalid Cohere Metal arguments";
    else {
        char folder[4096];
        memcpy(folder, path, len);
        folder[len] = 0;
        HexAsrShim *s = calloc(1, sizeof(*s));
        if (!s) reason = "out of memory";
        else {
            atomic_init(&s->abort_flag, false);
            reason = open_cohere(s, folder, &error);
            if (!reason) {
                memset(caps, 0, 7 * sizeof(*caps));
                caps[2] = 35000;
                caps[6] = 3; // hex.asr.AsrBackend.CohereMetal
                hex_asr_shim_set_error(NULL, 0);
                return (uint64_t)(uintptr_t)s;
            }
            free(s);
        }
    }
#else
    (void)path;
    (void)len;
    (void)use_gpu;
#endif
    uint64_t n = fmt_err(out, cap, NULL, 0, reason, true);
    if (caps && n_caps) caps[0] = n;
#ifdef __APPLE__
    if (error) cohere.free_string(error);
#endif
    return 0;
}
