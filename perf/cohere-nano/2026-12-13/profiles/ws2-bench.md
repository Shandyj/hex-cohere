# Ws2 bench

## C interface

| Weights | Gap | Code | Load returns | First call | Load through result | Major faults |
|---|---:|---|---:|---:|---:|---:|
| Cached | 0 | before | 81.95 | 39.09 | 120.87 | 1.00 |
| Cached | 0 | after | 13.42 | 85.04 | 99.29 | 1.00 |
| Cached | 500 | before | 78.22 | 41.17 | 625.49 | 1.00 |
| Cached | 500 | after | 14.50 | 38.72 | 559.05 | 1.00 |
| Cold | 0 | before | 313.49 | 37.21 | 350.98 | 29596.00 |
| Cold | 0 | after | 21.34 | 319.55 | 341.04 | 29596.00 |
| Cold | 500 | before | 313.67 | 40.64 | 859.73 | 29596.00 |
| Cold | 500 | after | 21.40 | 39.62 | 567.60 | 29596.00 |

## Engine stages

| Stage | Cached before | Cached after | Cold before | Cold after |
|---|---:|---:|---:|---:|
| GPU init | 2.13 | 2.17 | 2.13 | 2.12 |
| Model init | 2.11 | 2.12 | 2.09 | 2.11 |
| Detokenizer | 12.09 | 2.74 | 12.11 | 2.73 |
| Blit encode and commit on CPU | — | 0.66 | — | 0.63 |
| Blit commit to GPU end, overlapped | — | 39.46 | — | 282.59 |
| Warm pipelines | 1.84 | 1.65 | 2.00 | 1.50 |
| Resolve encoder | 0.96 | 1.04 | 0.98 | 1.01 |
| Quantize decoder | 0.47 | 0.53 | 0.49 | 0.50 |
| Engine init total | 21.52 | 12.76 | 33.63 | 21.45 |
| First keepWarm including queueing on GPU | 52.76 | 43.90 | 279.68 | 278.61 |
| Engine init start to warm complete | 74.64 | 57.64 | 313.11 | 300.11 |

## Steady state

| Fixture | Calls per variant | Before | After | SHA-256 of UTF-8 output |
|---|---:|---:|---:|---|
| short.wav | 48 | 38.58 | 38.85 | 56b3431cf4fe67147ad470b9defab7984935d7d1192aad1d75cc0af04e8b502d |
| long.wav | 48 | 120.42 | 119.84 | 1260f528c349e995732700f1e4688168b358897923496faa7d51508b68ae70f2 |
| two-part.wav | 48 | 155.48 | 156.78 | cbebdfb8acbc8507406823386f7084cd725a5525fe688d0766fe94cf4ec34b5c |

## Controls

| Read hint | Cached load | Cold load |
|---|---:|---:|
| None | 70.92 | 317.17 |
| Blit | 67.70 | 324.75 |
| Async MADV_WILLNEED | 81.51 | 323.13 |
| Both | 89.93 | 329.12 |
