#include "hex_cohere_metal.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static double now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec * 1000.0 + (double)ts.tv_nsec / 1e6;
}

static uint16_t read_u16_le(const uint8_t *p) {
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static uint32_t read_u32_le(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

typedef struct {
    float *samples;
    size_t count;
} WavAudio;

static int load_wav_16k_mono_f32(const char *path, WavAudio *out) {
    memset(out, 0, sizeof(*out));
    FILE *f = fopen(path, "rb");
    if (!f) {
        fprintf(stderr, "ERROR: cannot open WAV %s\n", path);
        return -1;
    }
    if (fseek(f, 0, SEEK_END) != 0) {
        fclose(f);
        return -1;
    }
    long file_len = ftell(f);
    if (file_len < 12) {
        fprintf(stderr, "ERROR: WAV too small: %s\n", path);
        fclose(f);
        return -1;
    }
    if (fseek(f, 0, SEEK_SET) != 0) {
        fclose(f);
        return -1;
    }

    uint8_t *buf = (uint8_t *)malloc((size_t)file_len);
    if (!buf) {
        fclose(f);
        return -1;
    }
    if (fread(buf, 1, (size_t)file_len, f) != (size_t)file_len) {
        fprintf(stderr, "ERROR: short read on WAV %s\n", path);
        free(buf);
        fclose(f);
        return -1;
    }
    fclose(f);

    if (memcmp(buf, "RIFF", 4) != 0 || memcmp(buf + 8, "WAVE", 4) != 0) {
        fprintf(stderr, "ERROR: not a RIFF/WAVE file: %s\n", path);
        free(buf);
        return -1;
    }

    int have_fmt = 0;
    int have_data = 0;
    uint16_t format_tag = 0;
    uint16_t channels = 0;
    uint32_t sample_rate = 0;
    uint16_t bits_per_sample = 0;
    const uint8_t *data_ptr = NULL;
    uint32_t data_len = 0;

    size_t off = 12;
    size_t total = (size_t)file_len;
    while (off + 8 <= total) {
        const uint8_t *cid = buf + off;
        uint32_t csize = read_u32_le(buf + off + 4);
        off += 8;
        if (csize > total - off) {
            fprintf(stderr, "ERROR: truncated WAV chunk in %s\n", path);
            free(buf);
            return -1;
        }
        if (memcmp(cid, "fmt ", 4) == 0 && csize >= 16) {
            format_tag = read_u16_le(buf + off);
            channels = read_u16_le(buf + off + 2);
            sample_rate = read_u32_le(buf + off + 4);
            bits_per_sample = read_u16_le(buf + off + 14);
            have_fmt = 1;
        } else if (memcmp(cid, "data", 4) == 0) {
            data_ptr = buf + off;
            data_len = csize;
            have_data = 1;
        }
        off += csize + (csize & 1u);
    }

    if (!have_fmt || !have_data) {
        fprintf(stderr, "ERROR: missing fmt or data chunk in %s\n", path);
        free(buf);
        return -1;
    }
    if (format_tag != 3 || channels != 1 || sample_rate != 16000 ||
        bits_per_sample != 32) {
        fprintf(stderr,
                "ERROR: expected 16kHz mono float32 WAV in %s (got fmt=%u "
                "ch=%u sr=%u bps=%u)\n",
                path, format_tag, channels, sample_rate, bits_per_sample);
        free(buf);
        return -1;
    }
    if ((data_len % 4u) != 0u) {
        fprintf(stderr, "ERROR: data chunk not 4-byte aligned in %s\n", path);
        free(buf);
        return -1;
    }

    size_t count = data_len / 4u;
    float *samples = (float *)malloc(count * sizeof(float));
    if (!samples) {
        free(buf);
        return -1;
    }
    memcpy(samples, data_ptr, data_len);
    free(buf);

    out->samples = samples;
    out->count = count;
    return 0;
}

static int run_check_unsupported(const char *expected_reason) {
    char *reason = NULL;
    int32_t supported = hex_cohere_metal_supported(&reason);
    printf("unsupported check: supported=%d reason=%s\n", supported,
           reason ? reason : "(null)");
    int ok = (supported == 0 && reason != NULL && strcmp(reason, expected_reason) == 0);
    hex_cohere_metal_free_string(reason);
    if (!ok) {
        fprintf(stderr, "FAIL: expected unsupported reason '%s'\n", expected_reason);
        return 1;
    }
    return 0;
}

static int run_check_missing_kernels(const char *model_dir) {
    char *reason = NULL;
    int32_t supported = hex_cohere_metal_supported(&reason);
    printf("missing-kernels supported check: supported=%d reason=%s\n",
           supported, reason ? reason : "(null)");
    int supported_ok = (supported == 0 && reason != NULL &&
                        strcmp(reason, "Metal kernels are missing from the app") == 0);
    hex_cohere_metal_free_string(reason);

    char *err = NULL;
    void *engine = hex_cohere_metal_load(model_dir, &err);
    printf("missing-kernels load check: engine=%p error=%s\n", engine,
           err ? err : "(null)");
    int load_ok = (engine == NULL && err != NULL &&
                   strstr(err, "Kernels.metal") != NULL);
    hex_cohere_metal_free_string(err);
    if (engine != NULL) {
        hex_cohere_metal_release(engine);
    }

    if (!supported_ok || !load_ok) {
        fprintf(stderr, "FAIL: missing-kernels check did not return clean error\n");
        return 1;
    }
    return 0;
}

typedef struct {
    int polls;
    int cancel_at;
} DraftProbe;

static int32_t poll_draft(const void *token) {
    DraftProbe *probe = (DraftProbe *)token;
    return ++probe->polls >= probe->cancel_at && probe->cancel_at != 0;
}

// Exercise the bridge with a real encoder. Interrupt after the first batch,
// then verify that both a completed draft and the next final decode are safe.
static int check_draft(void *engine, const WavAudio *wav) {
    DraftProbe probe = {.cancel_at = 2};
    char *err = NULL;
    char *cancelled = hex_cohere_metal_transcribe_cancellable(
        engine, wav->samples, wav->count, "en", &probe, poll_draft, &err);
    int interrupted = !cancelled && err && probe.polls == probe.cancel_at;
    hex_cohere_metal_free_string(cancelled);
    hex_cohere_metal_free_string(err);
    if (!interrupted) {
        fprintf(stderr, "FAIL: draft did not stop between encoder batches\n");
        return -1;
    }

    probe = (DraftProbe){0};
    char *draft = hex_cohere_metal_transcribe_cancellable(
        engine, wav->samples, wav->count, "en", &probe, poll_draft, NULL);
    char *final = hex_cohere_metal_transcribe(
        engine, wav->samples, wav->count, "en", NULL);
    int matched = draft && final && *final && probe.polls > 2 && strcmp(draft, final) == 0;
    hex_cohere_metal_free_string(draft);
    hex_cohere_metal_free_string(final);
    if (!matched) {
        fprintf(stderr, "FAIL: draft and final disagree after cancellation\n");
        return -1;
    }
    printf("Draft cancellation, recovery and greedy parity passed\n");
    return 0;
}

static int benchmark_clip(void *engine, const char *label, const WavAudio *wav,
                          int runs) {
    printf("--- %s (%.2f s, %zu samples) ---\n", label,
           (double)wav->count / 16000.0, wav->count);
    for (int i = 0; i < runs; i++) {
        char *err = NULL;
        double t0 = now_ms();
        char *text = hex_cohere_metal_transcribe(engine, wav->samples,
                                                 wav->count, "en", &err);
        double dt = now_ms() - t0;
        if (!text) {
            fprintf(stderr, "FAIL: %s run %d failed: %s\n", label, i + 1,
                    err ? err : "(unknown)");
            hex_cohere_metal_free_string(err);
            return -1;
        }
        printf("  %s run %d: %.1f ms\n", label, i + 1, dt);
        if (i == 0) {
            printf("  %s text: %s\n", label, text);
        }
        if (text[0] == '\0') {
            fprintf(stderr, "FAIL: %s run %d returned empty transcript\n",
                    label, i + 1);
            hex_cohere_metal_free_string(text);
            return -1;
        }
        hex_cohere_metal_free_string(text);
    }
    return 0;
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IOLBF, 0);

    if (argc == 2 && strcmp(argv[1], "--check-unsupported") == 0) {
        return run_check_unsupported("Turned off by HEX_COHERE_METAL_UNSUPPORTED");
    }
    if (argc == 2 && strcmp(argv[1], "--check-unsupported-gpu") == 0) {
        return run_check_unsupported("Needs an Apple M3 or newer GPU");
    }
    if (argc == 3 && strcmp(argv[1], "--check-missing-kernels") == 0) {
        return run_check_missing_kernels(argv[2]);
    }
    if (argc != 4) {
        fprintf(stderr,
                "Usage:\n"
                "  %s <model_dir> <short.wav> <long.wav>\n"
                "  %s --check-unsupported\n"
                "  %s --check-unsupported-gpu\n"
                "  %s --check-missing-kernels <model_dir>\n",
                argv[0], argv[0], argv[0], argv[0]);
        return 2;
    }

    const char *model_dir = argv[1];
    const char *short_path = argv[2];
    const char *long_path = argv[3];

    char *reason = NULL;
    int32_t supported = hex_cohere_metal_supported(&reason);
    printf("supported=%d reason=%s\n", supported, reason ? reason : "(none)");
    hex_cohere_metal_free_string(reason);
    if (supported != 1) {
        fprintf(stderr, "FAIL: expected supported=1\n");
        return 1;
    }

    WavAudio short_wav, long_wav;
    if (load_wav_16k_mono_f32(short_path, &short_wav) != 0) {
        return 1;
    }
    if (load_wav_16k_mono_f32(long_path, &long_wav) != 0) {
        free(short_wav.samples);
        return 1;
    }

    char *err = NULL;
    double load_t0 = now_ms();
    void *engine = hex_cohere_metal_load(model_dir, &err);
    double load_ms = now_ms() - load_t0;
    if (!engine) {
        fprintf(stderr, "FAIL: hex_cohere_metal_load failed: %s\n",
                err ? err : "(unknown)");
        hex_cohere_metal_free_string(err);
        free(short_wav.samples);
        free(long_wav.samples);
        return 1;
    }
    printf("load (%s): %.1f ms\n", model_dir, load_ms);

    int rc = 0;
    if (benchmark_clip(engine, "short", &short_wav, 5) != 0) {
        rc = 1;
    }
    if (rc == 0 && benchmark_clip(engine, "long", &long_wav, 5) != 0) {
        rc = 1;
    }

    if (rc == 0 && check_draft(engine, &long_wav) != 0) {
        rc = 1;
    }

    if (rc == 0) {
        int32_t kw1 = hex_cohere_metal_keep_warm_async();
        int32_t kw2 = hex_cohere_metal_keep_warm_async();
        printf("keep_warm_async back-to-back: first=%d second=%d\n", kw1, kw2);
        if (kw1 != 1 || kw2 != 0) {
            fprintf(stderr,
                    "FAIL: expected keep_warm_async to return 1 then 0\n");
            rc = 1;
        }
    }

    if (rc == 0) {
        printf("waiting 20 s idle...\n");
        sleep(20);
        int32_t kw_idle = hex_cohere_metal_keep_warm_async();
        printf("post-idle keep_warm_async: %d\n", kw_idle);
        if (kw_idle != 1) {
            fprintf(stderr,
                    "FAIL: expected post-idle keep_warm_async to return 1\n");
            rc = 1;
        } else {
            /* Give the asynchronous keepWarm pass time to finish raising GPU
               clocks before timing the transcription pass. */
            usleep(250000);
            double t0 = now_ms();
            char *text = hex_cohere_metal_transcribe(
                engine, short_wav.samples, short_wav.count, NULL, &err);
            double dt = now_ms() - t0;
            if (!text) {
                fprintf(stderr, "FAIL: post-idle short transcribe failed: %s\n",
                        err ? err : "(unknown)");
                hex_cohere_metal_free_string(err);
                rc = 1;
            } else {
                printf("post-idle short (after keep-warm): %.1f ms\n", dt);
                printf("post-idle short text: %s\n", text);
                hex_cohere_metal_free_string(text);
            }
        }
    }

    hex_cohere_metal_release(engine);
    int32_t kw_after_release = hex_cohere_metal_keep_warm_async();
    printf("keep_warm_async after release: %d\n", kw_after_release);
    if (kw_after_release != 0) {
        fprintf(stderr, "FAIL: expected keep_warm_async to return 0 after release\n");
        rc = 1;
    }

    free(short_wav.samples);
    free(long_wav.samples);
    return rc;
}
