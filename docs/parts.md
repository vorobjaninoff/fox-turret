# Parts list

> DRAFT. Assembled from the project notes. Fill in `Qty` where it's guessed, plus prices and links.
> `?` = not sure it's right or what exactly was bought.

## Vision and compute

| Part | Qty | Notes | Price | Link |
|---|---|---|---|---|
| Tapo 2K **wired** camera (aiming camera) | 1 | mounted high, sees the whole yard; must give a continuous RTSP stream, so not a battery camera | | |
| Tapo C320WS | 1 | low camera, used only for the first training footage; optional | | |
| PC with an NVIDIA GPU | 1 | any recent GPU runs YOLO11m at ~11 ms/frame; ours is an RTX 5070 Ti | — | |

## Turret

| Part | Qty | Notes | Price | Link |
|---|---|---|---|---|
| DS3218 servo, 20 kg·cm, 180°, metal gears, waterproof | 2 (+2 spare) | pan and tilt | | |
| Pan-tilt U-bracket for DS3218 | 1 set | | | |
| Lazy-susan bearing | 1 | carries the turret's weight, so the pan servo only turns it | | |
| Plywood (base, uprights, plates), outdoor paint | — | `?` thickness | | |
| Angle bracket (tilt servo → platform) | 1 | | | |
| Hose clamp (nozzle → U-bracket) | 1 | | | |
| Brass adjustable hose nozzle | 1 | | | |
| Garden hose | `?` m | big loop up to the nozzle | | |

## Water

| Part | Qty | Notes | Price | Link |
|---|---|---|---|---|
| Solenoid valve 12 V DC, normally closed, ½", brass | 1 | at the outdoor tap | | |
| Tap / hose fittings for the valve | `?` | | | |
| Insulated cover for the valve | 1 | winter | | |

## Electronics

| Part | Qty | Notes | Price | Link |
|---|---|---|---|---|
| ESP32 DevKit (ESP32-D, USB-C, CP2102) | 1 (+1 spare) | | | |
| ESP32 screw-terminal breakout board | 1 | | | |
| D4184 MOSFET module with optocoupler | 1 | switches the valve | | |
| 1N4007 diode | 1 | flyback, on the valve coil | | |
| XL4015 buck converter | 2 | 6.0 V servos, 5.0 V ESP32; set with a multimeter before connecting | | |
| Capacitor 1000 µF | 1 | on the servo supply | | |
| DS18B20 temperature sensor + breakout with pull-up | 1 | frost lockout | | |
| Wago lever connectors | `?` | | | |
| Solder Sn63/Pb37 | — | not pure lead (lesson learned) | | |

## Power

| Part | Qty | Notes | Price | Link |
|---|---|---|---|---|
| PSU 12 V 5 A | 1 | indoors | | |
| Outdoor cable H07RN-F 2×1.5 mm² | ~3 m | | | |
| Inline fuse holder + 5 A fuse | 1 | indoors, on + between PSU and cable | | |

## Enclosure

| Part | Qty | Notes | Price | Link |
|---|---|---|---|---|
| IP67 ABS box 150×150×90 | 1 | | | |
| M12 breather vent | 1 | | | |
| Silica gel with colour indicator | 1 pack | | | |
| Conformal coating | 1 | on the boards | | |
| GX12 connectors, 2-pin | 2 | power, valve | | |
| GX12 connectors, 3-pin | `?` | servos (sensor probe goes through the wall) | | |
| Sealant | — | probe hole, connectors | | |

## Prototyping (optional)

| Part | Qty | Notes |
|---|---|---|
| Breadboard 830 + jumper wires | 1 | bench stage |
| LEDs with resistors | a few | stand in for the valve during calibration |
