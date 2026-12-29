// Non-Apple builds never offer these models. Keep the cross-platform FFI surface linkable.
#include "metal_pack.h"

uint64_t hex_mac_pack_supported(void) { return 0; }
uint64_t hex_mac_pack_verify(const uint8_t *path, uint64_t path_len, const uint8_t *manifest, uint64_t manifest_len) {
    (void)path;
    (void)path_len;
    (void)manifest;
    (void)manifest_len;
    return 0;
}
uint64_t hex_mac_pack_start(uint64_t job, uint64_t slot,
                            const uint8_t *dest, uint64_t dest_len, const uint8_t *base, uint64_t base_len,
                            const uint8_t *manifest, uint64_t manifest_len, uint64_t total,
                            const uint8_t *agent, uint64_t agent_len) {
    (void)job;
    (void)slot;
    (void)dest;
    (void)dest_len;
    (void)base;
    (void)base_len;
    (void)manifest;
    (void)manifest_len;
    (void)total;
    (void)agent;
    (void)agent_len;
    return 0;
}
void hex_mac_pack_cancel(void) {}
uint64_t hex_mac_pack_poll(uint64_t *words, uint64_t count, uint8_t *err, uint64_t capacity) {
    (void)words;
    (void)count;
    (void)err;
    (void)capacity;
    return 0;
}
