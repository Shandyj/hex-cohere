# Live preview

## Seeing words sooner

| Display policy | Median first text | Text visible ≥1 s before release | Clips with a revision | Model time vs one pass |
|---|---:|---:|---:|---:|
| 300 ms, show all | 1.21 s | 160/162 | 160/162 | 25.0× |
| 300 ms, require agreement | 2.12 s | 152/162 | 88/162 | 25.0× |
| 900 ms, show all | 1.51 s | 158/162 | 150/162 | 9.1× |
| 900 ms, hold back one word | 2.42 s | 156/162 | 78/162 | 9.1× |
| 900 ms, require agreement | 3.32 s | 134/162 | 31/162 | 9.1× |

## Keeping quiet words

| Segmenter on original saved audio | Blank results | Same words as full Nano | Word edits vs full Nano |
|---|---:|---:|---:|
| Web thresholds | 50 | 48/162 | 1,776 |
| 8× sensitivity for detection only | 0 | 119/162 | 96 |
| 16× sensitivity for detection only | 0 | 121/162 | 95 |

## Doing less after release

| Method | Median recognition left at release | Median total recognition | Same words as full Nano | Word edits over 648 words |
|---|---:|---:|---:|---:|
| One full request | 151 ms | 151 ms | 11/11 | 0 |
| Split by word time | 44 ms | 169 ms | 6/11 | 10 |
| Also require a pause | 55 ms | 175 ms | 7/11 | 9 |

## Follow-up with different public excerpts

| Method | Median recognition left | Median total recognition | Word errors | Word error rate |
|---|---:|---:|---:|---:|
| One full request | 157 ms | 157 ms | 139 | 1.56% |
| Split by word time | 55 ms | 180 ms | 145 | 1.63% |
| Also require a pause | 68 ms | 193 ms | 134 | 1.50% |
