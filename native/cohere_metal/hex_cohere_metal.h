// Hex fork: C interface to cohere-metal (github.com/BradleyFarquharson/cohere-metal
// @ 03ee5b8c0597c8bd414875944ddacbac96985d58), implemented in Swift with
// @_cdecl in native/cohere_metal/bridge.swift and called from src/cohere_metal/.
//
// FROZEN: workstreams A (Swift) and B (Rust) both code against this file.
// Change it only through the orchestrator.
//
// Threading: every call is safe from any thread. Inside, every cohere-metal
// call runs on ONE serial dispatch queue (the engine is not thread-safe), so
// a transcribe that arrives while a keep-warm pass runs waits for it.
//
// Errors: a function that can fail takes `char **error`. On failure it
// returns NULL / 0 and, when `error` is non-NULL, sets *error to a malloc'd
// UTF-8 message the caller frees with hex_cohere_metal_free_string.
// Nothing here ever aborts the process (no fatalError, no force unwraps).

#ifndef HEX_COHERE_METAL_H
#define HEX_COHERE_METAL_H

#include <stddef.h>
#include <stdint.h>

// 1 when cohere-metal can run here: macOS 26 or later AND a Metal device in
// the Apple9 GPU family or newer AND the kernel sources are found in the
// resource bundle. Otherwise 0, with *reason (if non-NULL) set to one short
// user-facing line, e.g. "Needs macOS 26 or later".
// Setting HEX_COHERE_METAL_UNSUPPORTED=1 in the environment forces 0 with
// reason "Turned off by HEX_COHERE_METAL_UNSUPPORTED" (testing the fallback).
// Cheap after the first call (the answer is cached for the process).
int32_t hex_cohere_metal_supported(char **reason);

// Loads weights.bin, index.json, vocab.json and optional alignment data.
// The packed decoder can use both q4 and q8 projections. A best-effort
// clean-mode decode primes the pipelines once.
// Transcription and release wait for that pass on the same serial queue.
// Returns an opaque engine handle, or NULL with *error set. Also becomes the
// "current" engine used by hex_cohere_metal_keep_warm_async.
void *hex_cohere_metal_load(const char *folder_utf8, char **error);

// Transcribes `count` mono 16 kHz float samples (cohere-metal mode .clean).
// `language` is an ISO 639-1 code; NULL or "" means "en".
// Blocks until done. Returns a malloc'd, whitespace-trimmed UTF-8 string
// (empty when the audio is silent: cohere-metal skips audio whose peak is
// below 1e-3), or NULL with *error set.
char *hex_cohere_metal_transcribe(void *engine, const float *samples, size_t count,
                                  const char *language, char **error);

// Same clean decode, with an optional cancellation check for a disposable
// draft. The callback must be thread-safe. Both token and callback are
// borrowed only until return. Cancelled jobs return NULL and set *error.
char *hex_cohere_metal_transcribe_cancellable(
    void *engine, const float *samples, size_t count, const char *language,
    const void *token, int32_t (*cancelled)(const void *), char **error);

// Queues maintenance on the current engine and returns immediately.
// The full model reads a weight asynchronously. Nano decodes silence.
// At most one pass is queued or running at a time: returns 1 when it queued
// one, 0 when it skipped (no engine loaded, or a pass is already in flight).
// Errors inside the pass are swallowed (logged to stderr once).
int32_t hex_cohere_metal_keep_warm_async(void);

// Releases the engine. Safe while a keep-warm pass is queued (the pass
// either finishes first or is skipped). NULL is a no-op. After this the
// handle must not be used; if it was current, there is no current engine.
void hex_cohere_metal_release(void *engine);

void hex_cohere_metal_free_string(char *string);

#endif
