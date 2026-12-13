# Clip bench

## Clip inventory

| Source | Clips | Min s | Median s | p90 s | Max s | Total s | Exact |
|:---|---:|---:|---:|---:|---:|---:|---:|
| hex-dictation | 58 | 2.774 | 7.488 | 17.223 | 42.497 | 575.423 | 58/58 |
| hex-test-dictation | 81 | 2.833 | 7.957 | 16.379 | 23.283 | 760.909 | 81/81 |
| local-fixtures | 3 | 5.687 | 18.853 | 24.203 | 25.540 | 50.081 | 3/3 |
| vocabulary-fixtures | 66 | 1.520 | 2.240 | 2.680 | 2.960 | 149.280 | 66/66 |
| media-fixtures | 11 | 0.500 | 0.500 | 0.544 | 0.640 | 5.716 | 11/11 |
| Retained dictations | 139 | 2.774 | 7.742 | 17.169 | 42.497 | 1336.332 | 139/139 |
| All clips | 219 | 0.500 | 5.329 | 15.320 | 42.497 | 1541.408 | 219/219 |

## Warm results by source

| Source | Clips | Median | p90 | Mean | RTF | Mean change | Exact |
|:---|---:|---:|---:|---:|---:|---:|---:|
| hex-dictation | 58 | 40.03 → 39.84 | 85.01 → 85.16 | 52.87 → 52.98 | 0.005329 → 0.005340 | +0.21% | 58/58 |
| hex-test-dictation | 81 | 44.15 → 43.85 | 78.19 → 77.89 | 49.37 → 49.34 | 0.005256 → 0.005252 | -0.07% | 81/81 |
| local-fixtures | 3 | 112.91 → 113.35 | 139.21 → 139.93 | 98.31 → 98.87 | 0.005889 → 0.005922 | +0.57% | 3/3 |
| vocabulary-fixtures | 66 | 20.14 → 20.18 | 22.13 → 22.08 | 20.11 → 20.12 | 0.008890 → 0.008894 | +0.04% | 66/66 |
| media-fixtures | 11 | 10.56 → 10.56 | 11.16 → 11.02 | 10.60 → 10.62 | 0.020390 → 0.020433 | +0.21% | 11/11 |
| Two instances + local fixtures | 142 | 43.74 → 43.50 | 84.56 → 84.30 | 51.83 → 51.87 | 0.005309 → 0.005313 | +0.07% | 142/142 |

## Fresh process, first dictation

| Weights / gap ms | Pairs | Load return | Transcribe | Total wall | Δ wall | Wall change |
|:---|---:|---:|---:|---:|---:|---:|
| Cached / 0 | 18 | 103.81 → 42.61 | 57.70 → 102.27 | 162.19 → 146.10 | -16.09 | -9.92% |
| Cached / 500 | 18 | 107.17 → 45.53 | 66.61 → 59.99 | 676.68 → 609.12 | -67.56 | -9.98% |
| Cached / 2000 | 18 | 105.90 → 44.23 | 87.99 → 88.72 | 2199.42 → 2137.55 | -61.86 | -2.81% |
| Cold / 0 | 18 | 350.55 → 52.52 | 58.19 → 347.68 | 409.73 → 401.21 | -8.52 | -2.08% |
| Cold / 500 | 18 | 357.14 → 60.49 | 68.13 → 65.99 | 927.03 → 632.08 | -294.95 | -31.82% |

## Paired wall-time change

| Weights / gap ms | Median Δ | Mean Δ | p90 Δ | Faster pairs |
|:---|---:|---:|---:|---:|
| Cached / 0 | -15.59 | -17.19 | -12.61 | 18/18 |
| Cached / 500 | -64.04 | -64.91 | -57.30 | 18/18 |
| Cached / 2000 | -64.86 | -64.65 | -54.62 | 18/18 |
| Cold / 0 | -7.24 | -8.91 | +8.16 | 12/18 |
| Cold / 500 | -298.81 | -300.26 | -284.85 | 18/18 |

## Compiled Hex lifecycle

| Metric | Before | After |
|:---|---:|---:|
| Switches timed | 36 | 36 |
| Switch median (ms) | 80.34667 | 0.01225 |
| Switch p90 (ms) | 100.97808 | 0.03085 |
| Native loads per two switches | 2 | 0 |
| Parked / attempted | 0/18 | 18/18 |
| Loaded physical footprint (MiB) | 179.02 | 178.78 |
| After idle request (MiB) | 179.02 | 22.88 |
| Paired footprint drop (MiB) | 0.00 | 158.95 |
| Paired RSS drop (MiB) | -0.98 | 1.23 |
| Press to reload return (ms) | Already loaded | 28.39 |
| Press to warm queue drained (ms) | Already loaded | 86.65 |
| p90 / maximum ready (ms) | Already loaded | 95.13 / 110.80 |
| Ready within 500 ms | Already loaded | 18/18 |
| Post-hold transcription (ms) | 59.68 | 59.07 |
| Same result as before idle | 18/18 | 18/18 |
