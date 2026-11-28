SAMPLE = {
    "renders": [
        {"transaction": "ZH-MASTER", "started_ms": 120, "protected_priority": 5, "rendered_frames": 280},
        {"transaction": "EN-TRAILER", "started_ms": 140, "protected_priority": 1, "rendered_frames": 35},
        {"transaction": "QC-READ", "started_ms": 165, "protected_priority": 4, "rendered_frames": 0},
        {"transaction": "FR-PATCH", "started_ms": 180, "protected_priority": 3, "rendered_frames": 5},
    ],
    "holdings": [
        {"transaction": "ZH-MASTER", "resource": "FONT-CJK", "mode": "S"},
        {"transaction": "ZH-MASTER", "resource": "TITLE-SAFE", "mode": "S"},
        {"transaction": "EN-TRAILER", "resource": "FONT-CJK", "mode": "S"},
        {"transaction": "EN-TRAILER", "resource": "TRACK-51", "mode": "X"},
        {"transaction": "QC-READ", "resource": "TITLE-SAFE", "mode": "S"},
    ],
    "requests": [
        {"transaction": "ZH-MASTER", "resource": "FONT-CJK", "mode": "X", "waiting_since_ms": 245},
        {"transaction": "EN-TRAILER", "resource": "TITLE-SAFE", "mode": "X", "waiting_since_ms": 250},
        {"transaction": "QC-READ", "resource": "TRACK-51", "mode": "S", "waiting_since_ms": 260},
        {"transaction": "FR-PATCH", "resource": "FONT-CJK", "mode": "S", "waiting_since_ms": 275},
    ],
}
