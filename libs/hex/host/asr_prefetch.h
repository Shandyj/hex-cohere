#ifndef HEX_ASR_PREFETCH_H
#define HEX_ASR_PREFETCH_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>

#ifdef __APPLE__
#include <fcntl.h>
#include <pthread.h>
#include <pthread/qos.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

typedef struct {
    char       *path;
    off_t       size;
    atomic_bool cancel;
    pthread_t   thread;
    bool        running;
} HexAsrPrefetch;

static void *hex_asr_prefetch_worker(void *arg) {
    HexAsrPrefetch *p = (HexAsrPrefetch *)arg;
    (void)pthread_set_qos_class_self_np(QOS_CLASS_UTILITY, 0);
    int fd = open(p->path, O_RDONLY | O_CLOEXEC);
    if (fd >= 0) {
        const off_t chunk = (off_t)(16 * 1024 * 1024);
        for (off_t off = 0; off < p->size; off += chunk) {
            if (atomic_load_explicit(&p->cancel, memory_order_acquire)) break;
            off_t rem = p->size - off;
            struct radvisory rad;
            rad.ra_offset = off;
            rad.ra_count = (int)(rem < chunk ? rem : chunk);
            (void)fcntl(fd, F_RDADVISE, &rad);
        }
        close(fd);
    }
    return NULL;
}

static inline HexAsrPrefetch *hex_asr_prefetch_start(const char *path) {
    if (!path) return NULL;
    const char *env = getenv("HEX_GGUF_PREFETCH");
    if (env && env[0] == '0' && env[1] == '\0') return NULL;
    struct stat st;
    if (stat(path, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < (off_t)(4 * 1024 * 1024)) {
        return NULL;
    }
    HexAsrPrefetch *p = (HexAsrPrefetch *)calloc(1, sizeof(*p));
    if (!p) return NULL;
    p->path = strdup(path);
    if (!p->path) {
        free(p);
        return NULL;
    }
    p->size = st.st_size;
    atomic_init(&p->cancel, false);
    if (pthread_create(&p->thread, NULL, hex_asr_prefetch_worker, p) != 0) {
        free(p->path);
        free(p);
        return NULL;
    }
    p->running = true;
    return p;
}

static inline void hex_asr_prefetch_stop(HexAsrPrefetch *p) {
    if (!p || !p->running) return;
    atomic_store_explicit(&p->cancel, true, memory_order_release);
    (void)pthread_join(p->thread, NULL);
    p->running = false;
}

static inline void hex_asr_prefetch_free(HexAsrPrefetch *p) {
    if (!p) return;
    hex_asr_prefetch_stop(p);
    free(p->path);
    free(p);
}
#else
typedef struct HexAsrPrefetch HexAsrPrefetch;
static inline HexAsrPrefetch *hex_asr_prefetch_start(const char *path) { (void)path; return NULL; }
static inline void hex_asr_prefetch_stop(HexAsrPrefetch *p) { (void)p; }
static inline void hex_asr_prefetch_free(HexAsrPrefetch *p) { (void)p; }
#endif

#endif
