#pragma once

#include <stddef.h>
#include <stdint.h>

uint64_t hex_mac_pack_supported(void);
uint64_t hex_mac_pack_verify(const uint8_t *path, uint64_t path_len, const uint8_t *manifest, uint64_t manifest_len);
uint64_t hex_mac_pack_start(uint64_t job, uint64_t slot,
                            const uint8_t *dest, uint64_t dest_len, const uint8_t *base, uint64_t base_len,
                            const uint8_t *manifest, uint64_t manifest_len, uint64_t total,
                            const uint8_t *agent, uint64_t agent_len);
void hex_mac_pack_cancel(void);
uint64_t hex_mac_pack_poll(uint64_t *words, uint64_t count, uint8_t *err, uint64_t capacity);
