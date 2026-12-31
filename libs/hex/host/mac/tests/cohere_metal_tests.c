// Standalone native smoke. Compiled only by scripts/test-cohere.sh.
// Include the production adapter to test its actual bindings and ownership.
#include "../../asr_shim.c"
#include <assert.h>

static int32_t cancel_after_two_batches(const void *token) {
    unsigned *calls = (unsigned *)token;
    *calls += 1;
    return *calls >= 3;
}

static void *finish_idle_unload(void *old) {
    const struct timespec delay = { .tv_nsec = 50000000 };
    nanosleep(&delay, NULL);
    hex_asr_shim_free((uint64_t)(uintptr_t)old);
    return NULL;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    const uint8_t *path = (const uint8_t *)argv[1];
    size_t len = strlen(argv[1]);
    uint64_t caps[7] = {0};
    uint8_t error[512] = {0};
    assert(!hex_asr_cohere_warm());
    assert(!hex_asr_shim_load_cohere(path, len, 0, caps, 7, error, sizeof(error)));
    uint64_t h = hex_asr_shim_load_cohere(path, len, 1, caps, 7, error, sizeof(error));
    assert(h && !caps[0] && caps[2] == 35000 && caps[6] == 3);
    assert(!hex_asr_shim_load_cohere(path, len, 1, caps, 7, error, sizeof(error)));
    HexAsrShim *s = (HexAsrShim *)(uintptr_t)h;
    float pcm[16000];
    for (unsigned i = 0; i < 16000; i++) pcm[i] = (i & 1) ? 0.015f : -0.015f;
    char *err = NULL;
    unsigned calls = 0;
    char *text = cohere.draft(s->cohere_engine, pcm, 16000, "en", &calls, cancel_after_two_batches, &err);
    assert(!text && err && calls == 3);
    cohere.free_string(err);
    err = NULL;
    // Cancellation must not leak to the next job. No transcript is printed.
    uint64_t meta = 0;
    uint8_t out[16384];
    hex_asr_shim_set_abort(h, 1);
    assert(run_cohere(s, pcm, 16000, NULL, 0, true, &meta, 1, out, sizeof(out)) == -2);
    hex_asr_shim_set_abort(h, 0);
    int64_t n = run_cohere(s, pcm, 16000, NULL, 0, true, &meta, 1, out, sizeof(out));
    assert(n >= 0 && (uint64_t)n < sizeof(out));
    text = cohere.transcribe(s->cohere_engine, pcm, 16000, "en", &err);
    assert(!err && text && strlen(text) == (size_t)n && !memcmp(text, out, (size_t)n));
    cohere.free_string(text);
    assert(hex_asr_cohere_warm());
    pthread_t retiring;
    assert(pthread_create(&retiring, NULL, finish_idle_unload, (void *)(uintptr_t)h) == 0);
    h = hex_asr_shim_load_cohere(path, len, 1, caps, 7, error, sizeof(error));
    assert(pthread_join(retiring, NULL) == 0);
    assert(h);
    hex_asr_shim_free(h);
    assert(!hex_asr_cohere_warm());
    puts("Passed Cohere ownership, batch cancellation, clean retry, draft parity and reload during retirement");
    return 0;
}
