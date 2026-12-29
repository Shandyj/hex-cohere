#pragma once
#include <stdint.h>

uint64_t hex_asr_probe_open(const uint8_t *path, uint64_t n);
void hex_asr_probe_close(void);
uint64_t hex_asr_probe_submit(const float *pcm, uint64_t n, const uint64_t *lengths, uint64_t nr,
                              const uint64_t *minimum, uint64_t nm, uint64_t milli);
uint64_t hex_asr_probe_poll(uint64_t ticket, float *scores, uint64_t ns, uint64_t *segments, uint64_t nr);
void hex_asr_probe_cancel(uint64_t ticket);
