// Local Silero v6.2 adapter. Blood supplies the windows, gains and thresholds.
// All public calls come from the live thread. A single serial CPU task owns
// the VAD session while state == RUNNING. Inference never holds a caller lock.
#include "vad_probe.h"
#include <stddef.h>

#ifdef __APPLE__
#include "transcribe.h"
#include "transcribe/vad.h"
#include <CommonCrypto/CommonDigest.h>
#include <dispatch/dispatch.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdlib.h>
#include <math.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>

extern void hex_mac_wake_ui(void) __attribute__((weak_import));

enum { EMPTY, RUNNING, COMPLETE, FAILED };
enum { PROBE_SAMPLES = 65536, PROBE_RUNS = 4, PROBE_SCORES = PROBE_SAMPLES / 512 + PROBE_RUNS };

static struct {
    struct transcribe_model *model;
    struct transcribe_vad_session *session;
    dispatch_queue_t queue;
    atomic_bool cancelled;
    atomic_uint state;
    uint64_t ticket;
    size_t runs;
    size_t total;
    size_t sizes[PROBE_RUNS];
    int minimum[PROBE_RUNS];
    double threshold;
    float input[PROBE_SAMPLES];
    float scores[PROBE_SCORES];
    uint64_t segments[PROBE_RUNS];
    size_t count;
} vad;

static bool probe_aborted(void *unused) {
    (void)unused;
    return atomic_load_explicit(&vad.cancelled, memory_order_acquire);
}

static bool probe_pinned(const char *path) {
    static const uint8_t expected[CC_SHA256_DIGEST_LENGTH] = {
        0x0d,0x87,0x1a,0x80,0x0c,0x42,0x0f,0xdd,0x5d,0x1b,0x17,0xa3,0xae,0xa4,0x29,0x6d,
        0x1c,0x39,0x60,0x8f,0x0f,0xf4,0xa9,0x29,0x5e,0xb7,0x64,0x57,0xeb,0x1c,0x88,0xe6
    };
    struct stat st;
    if (stat(path, &st) || !S_ISREG(st.st_mode) || st.st_size != 1241056) return false;
    FILE *fp = fopen(path, "rb");
    if (!fp) return false;
    CC_SHA256_CTX ctx;
    CC_SHA256_Init(&ctx);
    uint8_t buf[16384], hash[CC_SHA256_DIGEST_LENGTH];
    size_t read_bytes = 0, n;
    while (read_bytes < 1241056 && (n = fread(buf, 1, sizeof buf, fp)) != 0) {
        CC_SHA256_Update(&ctx, buf, (CC_LONG)n);
        read_bytes += n;
    }
    bool ok = read_bytes == 1241056 && fgetc(fp) == EOF && !ferror(fp);
    fclose(fp);
    CC_SHA256_Final(hash, &ctx);
    return ok && !memcmp(hash, expected, sizeof hash);
}

static bool probe_batch(void);

static void probe_drain(void *unused) { (void)unused; }

void hex_asr_probe_close(void) {
    atomic_store_explicit(&vad.cancelled, true, memory_order_release);
    if (vad.queue) {
        dispatch_sync_f(vad.queue, NULL, probe_drain);
        dispatch_release(vad.queue);
        vad.queue = NULL;
    }
    transcribe_vad_session_free(vad.session);
    transcribe_model_free(vad.model);
    vad.session = NULL;
    vad.model = NULL;
    atomic_store_explicit(&vad.state, EMPTY, memory_order_release);
}

uint64_t hex_asr_probe_open(const uint8_t *bytes, uint64_t len) {
    if (vad.model) return 0;
    char path[PATH_MAX];
    if (len) {
        if (!bytes || len >= PATH_MAX || bytes[0] != '/' || memchr(bytes, 0, len)) return 0;
        memcpy(path, bytes, len);
        path[len] = 0;
    } else {
        char exe[PATH_MAX];
        uint32_t cap = sizeof(exe);
        if (_NSGetExecutablePath(exe, &cap) || !realpath(exe, path)) return 0;
        char *slash = strrchr(path, '/');
        if (!slash) return 0;
        *slash = 0;
        slash = strrchr(path, '/');
        if (!slash || strcmp(slash, "/MacOS")) return 0;
        *slash = 0;
        if (strlcat(path, "/Resources/silero-vad-v6.2-F32.gguf", sizeof(path)) >= sizeof(path)) return 0;
    }
    if (!probe_pinned(path)) return 0;
    struct transcribe_model_load_params load;
    transcribe_model_load_params_init(&load);
    load.backend = TRANSCRIBE_BACKEND_CPU;
    load.no_mmap = true;
    if (transcribe_model_load_file(path, &load, &vad.model) != TRANSCRIBE_OK) goto error;
    struct transcribe_vad_info info;
    transcribe_vad_info_init(&info);
    if (transcribe_vad_get_info(vad.model, &info) != TRANSCRIBE_OK ||
        info.sample_rate != 16000 || info.frame_samples != 512) goto error;
    struct transcribe_vad_session_params options;
    transcribe_vad_session_params_init(&options);
    options.n_threads = 1;
    if (transcribe_vad_session_init(vad.model, &options, &vad.session) != TRANSCRIBE_OK) goto error;
    transcribe_vad_set_abort_callback(vad.session, probe_aborted, NULL);
    // Exercise the actual CPU graph once, before capture or ASR loading.
    // Success is a positive witness that the pinned detector can run.
    atomic_store_explicit(&vad.cancelled, false, memory_order_release);
    vad.runs = 1;
    vad.sizes[0] = 3840;
    vad.minimum[0] = 32;
    vad.threshold = 0.4;
    memset(vad.input, 0, 3840 * sizeof(float));
    if (!probe_batch() || vad.count != 8 || vad.segments[0] != 0) goto error;
    for (size_t i = 0; i < vad.count; i++) if (vad.scores[i] >= 0.2) goto error;
    dispatch_queue_attr_t attr = dispatch_queue_attr_make_with_qos_class(
        DISPATCH_QUEUE_SERIAL, QOS_CLASS_USER_INTERACTIVE, 0);
    vad.queue = dispatch_queue_create("anomaly.hex.cohere.vad", attr);
    if (!vad.queue) goto error;
    return 1;
error:
    hex_asr_probe_close();
    return 0;
}

static bool probe_batch(void) {
    vad.count = 0;
    size_t start = 0;
    for (size_t i = 0; i < vad.runs; i++) {
        if (probe_aborted(NULL)) return false;
        struct transcribe_vad_params options;
        transcribe_vad_params_init(&options);
        options.threshold = vad.threshold;
        options.min_speech_ms = vad.minimum[i];
        if (transcribe_vad_run(vad.session, vad.input + start, (int)vad.sizes[i], &options) != TRANSCRIBE_OK) return false;
        struct transcribe_vad_result result;
        transcribe_vad_result_init(&result);
        if (transcribe_vad_get_result(vad.session, &result) != TRANSCRIBE_OK ||
            result.first_frame != 0 || result.n_segments < 0 ||
            result.n_probs != (int)((vad.sizes[i] + 511) / 512) ||
            vad.count + (size_t)result.n_probs > PROBE_SCORES) return false;
        const float *scores = transcribe_vad_probs(vad.session);
        if (!scores) return false;
        vad.segments[i] = (uint64_t)result.n_segments;
        for (int k = 0; k < result.n_probs; k++) {
            if (!isfinite(scores[k]) || scores[k] < 0 || scores[k] > 1) return false;
            vad.scores[vad.count++] = scores[k];
        }
        start += vad.sizes[i];
    }
    return !probe_aborted(NULL);
}

static void probe_run(void *unused) {
    (void)unused;
    bool ok = probe_batch();
    memset(vad.input, 0, vad.total * sizeof(float));
    atomic_store_explicit(&vad.state, ok ? COMPLETE : FAILED, memory_order_release);
    if (hex_mac_wake_ui) hex_mac_wake_ui();
}

// A zero ticket declines work. A cancelled task must drain before another
// batch can start. The caller never waits or enqueues behind it.
uint64_t hex_asr_probe_submit(const float *pcm, uint64_t n, const uint64_t *lengths, uint64_t nr,
                              const uint64_t *minimum, uint64_t nm, uint64_t milli) {
    if (!vad.queue || !pcm || !n || n > PROBE_SAMPLES || !lengths || !minimum ||
        !nr || nr > PROBE_RUNS || nr != nm || milli > 1000 || vad.ticket == UINT64_MAX ||
        atomic_load_explicit(&vad.state, memory_order_acquire) == RUNNING) return 0;
    size_t used = 0;
    for (size_t i = 0; i < nr; i++) {
        if (!lengths[i] || lengths[i] > n - used || minimum[i] > INT_MAX) return 0;
        used += lengths[i];
        vad.sizes[i] = lengths[i];
        vad.minimum[i] = (int)minimum[i];
    }
    if (used != n) return 0;
    vad.ticket++;
    vad.threshold = (double)milli / 1000.0;
    vad.total = n;
    vad.runs = nr;
    memcpy(vad.input, pcm, n * sizeof(float));
    atomic_store_explicit(&vad.cancelled, false, memory_order_release);
    atomic_store_explicit(&vad.state, RUNNING, memory_order_release);
    dispatch_async_f(vad.queue, NULL, probe_run);
    return vad.ticket;
}

void hex_asr_probe_cancel(uint64_t ticket) {
    if (ticket && ticket == vad.ticket) atomic_store_explicit(&vad.cancelled, true, memory_order_release);
}

// 0 = failure, 1 = running, 2 = complete. Exact buffer sizes are part of
// the receipt, so a stale or partial probability vector cannot be accepted.
uint64_t hex_asr_probe_poll(uint64_t ticket, float *scores, uint64_t ns, uint64_t *segments, uint64_t nr) {
    if (!ticket || ticket != vad.ticket || !scores || !segments || probe_aborted(NULL)) return 0;
    unsigned state = atomic_load_explicit(&vad.state, memory_order_acquire);
    if (state == RUNNING) return 1;
    if (state != COMPLETE || ns != vad.count || nr != vad.runs) return 0;
    memcpy(scores, vad.scores, ns * sizeof(float));
    memcpy(segments, vad.segments, nr * sizeof(uint64_t));
    atomic_store_explicit(&vad.state, EMPTY, memory_order_release);
    return 2;
}
#else
uint64_t hex_asr_probe_open(const uint8_t *p, uint64_t n) { (void)p; (void)n; return 0; }
void hex_asr_probe_close(void) {}
void hex_asr_probe_cancel(uint64_t t) { (void)t; }
uint64_t hex_asr_probe_submit(const float *p, uint64_t n, const uint64_t *l, uint64_t r,
                              const uint64_t *m, uint64_t z, uint64_t t) {
    (void)p; (void)n; (void)l; (void)r; (void)m; (void)z; (void)t; return 0;
}
uint64_t hex_asr_probe_poll(uint64_t t, float *s, uint64_t n, uint64_t *g, uint64_t r) {
    (void)t; (void)s; (void)n; (void)g; (void)r; return 0;
}
#endif
