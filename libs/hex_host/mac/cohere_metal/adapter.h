// Internal to asr_shim.c. The normal binary has no Swift link dependency.
// The sibling dylib remains loaded for process lifetime. The Blood worker
// owns its one engine and calls release after its last synchronous user.
#pragma once
#include "hex_cohere_metal.h"
#include <dlfcn.h>
#include <time.h>

typedef struct {
    __typeof__(&hex_cohere_metal_supported) supported;
    __typeof__(&hex_cohere_metal_load) load;
    __typeof__(&hex_cohere_metal_transcribe) transcribe;
    __typeof__(&hex_cohere_metal_transcribe_cancellable) draft;
    __typeof__(&hex_cohere_metal_keep_warm_async) warm;
    __typeof__(&hex_cohere_metal_release) release;
    __typeof__(&hex_cohere_metal_free_string) free_string;
} CohereApi;

static CohereApi cohere;
static pthread_once_t cohere_once = PTHREAD_ONCE_INIT;
static atomic_bool cohere_owned = false;
static atomic_bool cohere_ready = false;

static void bind_cohere(void) {
    void *lib = dlopen("@executable_path/libHexCohereMetal.dylib", RTLD_NOW | RTLD_LOCAL);
    if (!lib) return;
    CohereApi api = {
        .supported = dlsym(lib, "hex_cohere_metal_supported"),
        .load = dlsym(lib, "hex_cohere_metal_load"),
        .transcribe = dlsym(lib, "hex_cohere_metal_transcribe"),
        .draft = dlsym(lib, "hex_cohere_metal_transcribe_cancellable"),
        .warm = dlsym(lib, "hex_cohere_metal_keep_warm_async"),
        .release = dlsym(lib, "hex_cohere_metal_release"),
        .free_string = dlsym(lib, "hex_cohere_metal_free_string"),
    };
    if (api.supported && api.load && api.transcribe && api.draft &&
        api.warm && api.release && api.free_string) cohere = api;
}

static const char *open_cohere(HexAsrShim *s, const char *path, char **error) {
    pthread_once(&cohere_once, bind_cohere);
    if (!cohere.load) return "Missing or incompatible libHexCohereMetal.dylib next to blood-hex";
    if (!cohere.supported(error)) return *error ? *error : "Cohere Metal unsupported";
    // A hotkey can arrive just after idle unload queued the old worker for
    // retirement. Give it time to drain on this loader thread. Never run
    // two engines or wait indefinitely for a genuinely active owner.
    for (unsigned attempt = 0; atomic_exchange(&cohere_owned, true); ++attempt) {
        if (attempt >= 200) return "Cohere Metal already has an owner";
        const struct timespec wait = { .tv_nsec = 5000000 };
        nanosleep(&wait, NULL);
    }
    s->cohere_engine = cohere.load(path, error);
    if (!s->cohere_engine) {
        atomic_store(&cohere_owned, false);
        return *error ? *error : "Cohere Metal load failed";
    }
    atomic_store(&cohere_ready, true);
    return NULL;
}

static void close_cohere(HexAsrShim *s) {
    atomic_store(&cohere_ready, false);
    cohere.release(s->cohere_engine);
    cohere.free_string(s->cohere_text);
    atomic_store(&cohere_owned, false);
}

static int32_t cohere_cancelled(const void *token) {
    const HexAsrShim *s = token;
    return atomic_load_explicit(&s->abort_flag, memory_order_acquire) ? 1 : 0;
}

static int64_t run_cohere(HexAsrShim *s, const float *pcm, size_t n,
                          const uint8_t *lang, size_t lang_len, bool draft,
                          uint64_t *meta, size_t mcap, uint8_t *out, size_t cap) {
    char code[16] = {0};
    if (lang_len >= sizeof(code) || (lang_len && (!lang || memchr(lang, 0, lang_len))))
        return fail_meta(meta, mcap, out, cap, 0, "invalid Cohere language");
    if (lang_len) memcpy(code, lang, lang_len);
    cohere.free_string(s->cohere_text);
    s->cohere_text = NULL;
    if (cohere_cancelled(s)) return -2;
    char *error = NULL;
    // Only speculative calls split the encoder into cancellable batches.
    s->cohere_text = draft
        ? cohere.draft(s->cohere_engine, pcm, n, code, s, cohere_cancelled, &error)
        : cohere.transcribe(s->cohere_engine, pcm, n, code, &error);
    int64_t rc;
    if (cohere_cancelled(s)) rc = -2;
    else if (!s->cohere_text) rc = fail_meta(meta, mcap, out, cap, 0, error ? error : "Cohere Metal decode failed");
    else rc = stash_text(s, s->cohere_text, strlen(s->cohere_text), out, cap);
    cohere.free_string(error);
    return rc;
}
