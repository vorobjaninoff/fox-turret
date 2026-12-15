# Fox Turret 🦊💦

A garden water turret that sprays foxes — and only foxes. A camera watches the yard, a YOLO model on a
desktop PC spots the fox, an ESP32 aims two servos and opens a solenoid valve.

![Second hit, step by step](docs/img/second_hit_sheet.jpg)

Hobby project; the write-up is in [docs/article.md](docs/article.md). Code comments and the working notes
([CLAUDE.md](CLAUDE.md)) are in Russian.

## Specs

### Hardware

Full parts list: [docs/parts.md](docs/parts.md).

| Part | What | Notes |
|---|---|---|
| Aiming camera | Tapo 2K, **wired** (not battery), mounted high | needs a continuous RTSP stream — battery cameras sleep between events; `stream1`, frames scaled to 1280×720, IR only at night |
| Compute | Linux desktop, RTX 5070 Ti | YOLO11m inference ~11 ms/frame |
| Controller | ESP32 DevKit (CP2102) on a screw-terminal breakout | Wi-Fi HTTP API, OTA with password |
| Pan / tilt | 2× DS3218 (20 kg·cm, 180°, metal, waterproof) on a plywood pan-tilt with a lazy-susan bearing | driven at 600 °/s — fast moves are quieter than slow ones |
| Valve | 12 V DC solenoid, normally closed, ½", brass | at the garden tap, under an insulated cover |
| Valve driver | D4184 MOSFET module (opto-isolated) + 1N4007 flyback diode | |
| Nozzle | brass adjustable hose nozzle | |
| Temperature | DS18B20 | no firing at ≤ +2 °C (frozen valve) |
| Power | 12 V 5 A PSU → ~3 m H07RN-F 2×1.5 mm² → 5 A fuse | XL4015 buck → 6.0 V servos (+1000 µF), second XL4015 → 5.0 V ESP32; common ground |
| Enclosure | IP67 ABS 150×150×90, M12 breather vent, silica gel, conformal coating | GX12 connectors: 2-pin power/valve, 3-pin servos/sensor |

### Performance (measured)

| Stage | Time |
|---|---|
| Camera → PC (RTSP over Wi-Fi), incl. valve request | 0.53–0.73 s, median 0.63 s (measured with the jet itself, `latency.py`) |
| Model | 0.011 s |
| Confirmation rule | 1.0 s of consistent "fox" on the track |
| Decision → water | 0.96 s before pre-aiming, ~0.1 s with pre-aiming (servos follow the fox while the rule is still confirming) |
| Burst | 1.2 s; the board hard-caps any opening at 2 s and enforces a 5 s cooldown |
| Aim | 31 calibration points (frame → pan/tilt, measured with water), local plane fit over the 6 nearest; pot test 5/5 first-shot hits |

Combat record so far: 4 engagements, 2 shots fired, 2 hits (14.12.2026 and 15.12.2026). The other two
didn't fire for safety reasons (servos still settling; fox lost from view).

### Model

- YOLO11m fine-tuned from COCO on our own footage, classes `fox`, `dog`, `person`, `cat`.
- 5 labelling rounds, a few thousand frames, two camera angles, day, IR night, lit night.
- Judged per **visit** on held-out nights, not by mAP: a model that's better on paper fired at a black cat.

## Safety

The PC can hang and Wi-Fi can drop mid-shot, so the rules live on the ESP32:

- the valve closes after at most 2 s, on a separate timer;
- 5 s cooldown between shots;
- no request from the PC for 5 s → valve closed, turret parks;
- ≤ +2 °C → refuses to fire; no temperature sensor → refuses too;
- firing sector: a "pan → max tilt" table measured with water, so the jet never reaches the neighbours'
  gardens (children play there). Leaving the sector with the valve open closes it. This table is
  compiled into the firmware and can't be changed over Wi-Fi;
- won't fire with the servos released, or in the first 0.5 s after they're engaged;
- the valve is closed on boot and during OTA.

On the PC side, before every shot:

- the fox must be the same tracked animal, ≥ 50 % fox votes (spitzes get 70 %+ dog votes);
- no person anywhere in the frame for 5 s;
- not born where a dog/cat was in the last 10 s;
- not inside a hand-drawn no-fire zone (tops of walls and beyond);
- standing nearly still for 0.5 s and visible right now.

## Layout

| File | Role |
|---|---|
| `recorder.py` | Main loop: RTSP → YOLO + tracker → `FireRule` → `autofire.py`; records event clips to `footage/live/` |
| `autofire.py` | Turret control: pre-aim, aim, fire, logging of every step |
| `aim.py`, `calibration.json` | Frame point → servo angles |
| `nofire.py`, `nofire.json`, `nofire.html` | No-fire zone (drawn on the phone) |
| `portal.py`, `portal.html` | Phone portal: events, clips, live view, labelling review |
| `calibrate.py`, `calibrate.html` | Manual "tap the frame → fire there" page |
| `latency.py` | Camera latency measured with the water jet |
| `firmware/` | ESP32 (PlatformIO): HTTP API, safety rules, sector table, OTA |
| `mine*.py`, `label.py`, `review_page.py`, `make_dataset.py`, `train.py`, `track_eval.py` | Dataset pipeline: pick frames → label → YOLO dataset → train → evaluate per visit |
| `detect.py`, `camera.py`, `jog.py` | Early tools: offline detection, stream check, USB jog |

## Setup

```bash
git clone https://github.com/vorobjaninoff/fox-turret.git
cd fox-turret
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Secrets stay out of git:

- `.env` holds `CAMERA_URL=rtsp://USER:PASS@IP:554/stream1`, `TURRET_URL=http://<esp32>`, and
  `TURRET_MODE=off|dry|wet`;
- `firmware/include/secrets.h` holds the Wi-Fi and OTA passwords; copy `secrets.example.h` to start.

Running it:

```bash
.venv/bin/python recorder.py      # detection + turret
.venv/bin/python portal.py        # phone portal, :8080
.venv/bin/python calibrate.py     # manual fire page, :8081
pio run -d firmware -e ota -t upload
```

Footage, datasets and model weights aren't in the repo.

Remote access is through Tailscale only. Don't port-forward these pages: they have no password.

## License

MIT — see [LICENSE](LICENSE).
