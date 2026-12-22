| slots | num_ctx | extra | nvidia-smi | /api/ps VRAM / total GB | load | at once × batches | batch wall s (med) | one request med / p90 s | requests/s | sum gen tok/s | quality |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 16 | 8192 | - | 11270 MiB | 10.6 / 10.6 | plans (schema) | 16 × 2 | 13.0 | 11.03 / 12.5 | 1.23 | 115 | 100% valid |
| 16 | 8192 | - | 11270 MiB | 10.6 / 10.6 | chat | 16 × 2 | 4.9 | 4.21 / 4.81 | 3.25 | 88 | 97% ≤100, 91% Cyrillic |
| 32 | 8192 | - | 14756 MiB | 14.2 / 18.6 | plans (schema) | 32 × 2 | 103.5 | 89.49 / 100.31 | 0.31 | 29 | 97% valid |
| 32 | 8192 | - | 14756 MiB | 14.2 / 18.6 | chat | 32 × 2 | 42.7 | 36.75 / 43.75 | 0.75 | 21 | 98% ≤100, 80% Cyrillic |
| 16 | 4096 | - | 9218 MiB | 8.4 / 8.4 | plans (schema) | 16 × 2 | 12.5 | 11.27 / 12.65 | 1.28 | 119 | 88% valid |
| 16 | 4096 | - | 9218 MiB | 8.4 / 8.4 | chat | 16 × 2 | 4.7 | 4.35 / 4.67 | 3.39 | 97 | 100% ≤100, 91% Cyrillic |
| 16 | 8192 | flash attention + KV q8_0 | 9818 MiB | 9.0 / 9.0 | plans (schema) | 16 × 2 | 12.3 | 10.28 / 12.09 | 1.30 | 121 | 88% valid |
| 16 | 8192 | flash attention + KV q8_0 | 9818 MiB | 9.0 / 9.0 | chat | 16 × 2 | 4.7 | 4.22 / 4.61 | 3.42 | 96 | 97% ≤100, 91% Cyrillic |
