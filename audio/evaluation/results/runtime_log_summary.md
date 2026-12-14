# Demo runtime log summary (generated, read-only aggregation)

## Safe Path (`safe_path_log.csv`)

* rows: 144  ·  status counts: {'ok': 114, 'translation_blocked': 27, 'stt_dropped': 3}
* first / last: 2026-11-05T16:00:02.950 / 2026-12-11T14:05:11.266
* fallback_used=True among ok rows: 1  ·  all_safe=True among ok rows: 51

| metric (status=ok rows) | n | mean | p50 | p95 | min | max |
|---|---:|---:|---:|---:|---:|---:|
| stt_sec (s) | 114 | 0.636 | 0.633 | 0.726 | 0.392 | 2.182 |
| translation_sec (s) | 114 | 0.182 | 0.163 | 0.48 | 0.0 | 1.233 |
| tts_wall_sec (s) | 114 | 1.471 | 1.615 | 1.988 | 0.524 | 4.078 |
| post_utterance_total_sec (s) | 114 | 2.297 | 2.369 | 3.02 | 1.34 | 7.521 |

## Fast Path (`fast_path_timing.jsonl`)

* span: 2026-11-05T16:21:23.336+09:00 → 2026-12-11T14:41:38.780+09:00

| event / stage / metric | n | mean (ms) | p50 | p95 | min | max |
|---|---:|---:|---:|---:|---:|---:|
| -/BTD700_PCM_WRITE/queue_to_write_ms | 538 | 29.412 | 0.5 | 5.9 | 0.1 | 4698.6 |
| -/KO_FIRST_WRITE/queue_to_write_ms | 167 | 19.67 | 0.8 | 4.4 | 0.1 | 2889.3 |
| EXPLOSION_SUSPECTED/DEDUPLICATED/trigger_to_queued_ms | 7 | 0.986 | 1.1 | 1.3 | 0.6 | 1.3 |
| EXPLOSION_SUSPECTED/FOREIGN_FIRST_WRITE/queue_to_write_ms | 34 | 8.197 | 8.8 | 14.875 | 0.5 | 18.2 |
| EXPLOSION_SUSPECTED/QUEUED/trigger_to_queued_ms | 34 | 34.618 | 32.25 | 54.585 | 15.1 | 85.6 |
| EXPLOSION_SUSPECTED/RECEIVED/heartbeat_to_bridge_ms | 41 | -743.683 | 136.2 | 266.6 | -36563.4 | 641.0 |
| GAS_DANGER/FOREIGN_FIRST_WRITE/queue_to_write_ms | 38 | 10.384 | 11.95 | 16.575 | 0.6 | 17.5 |
| GAS_DANGER/QUEUED/trigger_to_queued_ms | 38 | 20.576 | 22.1 | 27.945 | 5.5 | 29.4 |
| GAS_DANGER/RECEIVED/sensor_to_bridge_ms | 38 | 418.724 | 406.65 | 621.57 | 75.4 | 782.3 |
| WORKER_IN_EQUIPMENT_ZONE/DEDUPLICATED/trigger_to_queued_ms | 4 | 0.875 | 0.9 | 1.1 | 0.6 | 1.1 |
| WORKER_IN_EQUIPMENT_ZONE/FOREIGN_FIRST_WRITE/queue_to_write_ms | 153 | 9.168 | 9.8 | 17.44 | 0.2 | 18.7 |
| WORKER_IN_EQUIPMENT_ZONE/QUEUED/trigger_to_queued_ms | 635 | 7.326 | 1.8 | 27.26 | 0.9 | 39.1 |

### Stage counts

* -/BTD700_IPC_ACCEPTED: 705
* -/BTD700_IPC_RECEIVED: 705
* -/BTD700_PCM_WRITE: 538
* -/BTD700_QUEUE_ACCEPTED: 705
* -/KO_FIRST_WRITE: 167
* EXPLOSION_SUSPECTED/DEDUPLICATED: 7
* EXPLOSION_SUSPECTED/FOREIGN_FIRST_WRITE: 34
* EXPLOSION_SUSPECTED/QUEUED: 34
* EXPLOSION_SUSPECTED/RECEIVED: 41
* EXPLOSION_SUSPECTED/TRIGGER_START: 41
* GAS_DANGER/FOREIGN_FIRST_WRITE: 38
* GAS_DANGER/QUEUED: 38
* GAS_DANGER/RECEIVED: 38
* GAS_DANGER/TRIGGER_START: 38
* WORKER_IN_EQUIPMENT_ZONE/DEDUPLICATED: 4
* WORKER_IN_EQUIPMENT_ZONE/FOREIGN_FIRST_WRITE: 153
* WORKER_IN_EQUIPMENT_ZONE/QUEUED: 635
* WORKER_IN_EQUIPMENT_ZONE/TRIGGER_START: 639

> The logs mix rehearsal / test events and live demo runs; they are *recorded* values, not a controlled benchmark.
