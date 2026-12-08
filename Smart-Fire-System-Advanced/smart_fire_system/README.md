# Smart Fire Detection, Localization and Evacuation System — v2 (Advanced)

> **College prototype.** Not a certified fire-safety or emergency-evacuation system. Routes are
> calculated on a simplified model and must not be used for real-world emergency decisions.

Each room has **three sensors** (flame, MQ-2 smoke, temperature). A Python dashboard fuses them,
decides *NORMAL / WARNING / FIRE*, predicts where the fire will spread, plans an evacuation route that
**stays ahead of the fire**, and sends alerts to phones. It runs entirely **without hardware** using a
built-in physical simulator; the Arduino is added later by switching one setting.

## What is new in v2

| # | Upgrade | Where |
|---|---------|-------|
| 1 | **Multi-sensor fusion** (flame + smoke + temperature + rate-of-rise) → NORMAL / WARNING / FIRE | `modules/fire_detection.py` |
| 2 | **False-alarm rejection**: flame debounce, hysteresis, sensor-fault filter | `fire_detection.py` |
| 3 | **Fire-spread prediction** (multi-source Dijkstra, seconds until each place burns) | `modules/fire_spread.py` |
| 4 | **Time-aware evacuation routing** (Dijkstra with walking times; route must arrive *before* the fire; risky-route fallback) | `modules/route_planner.py` |
| 5 | **Physical simulator** (fire grows, noise, false-alarm generators) + 8 demo scenarios | `modules/simulator.py` |
| 6 | **Real alert delivery**: Telegram, e-mail, SMS (Twilio), webhook, ESP32 siren; cool-down, reminder, all-clear | `modules/notifier.py` |
| 7 | **Persistent SQLite log** + CSV export | `modules/storage.py` |
| 8 | **Live analytics** (temperature / smoke / score charts with thresholds), audible alarm | `modules/analytics.py` |
| 9 | **Fail-safe sensor monitoring** (OFFLINE detection; a burning sensor never "clears" itself) | `fire_detection.py` |
| 10 | **Arduino Mega firmware** for 8 rooms × 3 sensors, backward-compatible with the v1 protocol | `../firmware/` |
| 11 | **53 automated tests** | `tests/` |

## Install and run

```bash
python -m venv venv
venv\Scripts\activate            # Windows   (macOS/Linux: source venv/bin/activate)
pip install -r requirements.txt
streamlit run app.py             # opens http://localhost:8501
python -m unittest discover tests -v
```

## Try it (30 seconds)

1. Pick a sensor in the sidebar → **Trigger Fire**. Watch ⚠️ WARNING → 🔥 FIRE as the simulated fire grows,
   then see the forecast (`RISK ~30s`) and the route with its walking time.
2. Pick another sensor → **Cooking smoke** or **Sun glare**. The system warns but refuses to call it a fire.
3. Open **Sensor analytics** to see temperature, smoke and the fusion score with the thresholds.
4. Run the 8 **Demo scenarios**, e.g. *Blocked exit* and *No available route*.

## How sensor fusion works

```
score = 0.40·flame + 0.30·smoke_norm + 0.30·temp_norm  (+0.15 if temperature rises > 8.3 °C/min)
score ≥ 0.20 → WARNING      score ≥ 0.55 → FIRE
FIRE also if: flame persists 3 samples, or temperature ≥ 80 °C
```

`smoke_norm` and `temp_norm` rise linearly from 0 (300 ADC / 40 °C) to 1 (600 ADC / 65 °C).
Going up is immediate; going down needs 3 calm samples (hysteresis). All numbers are in `config.py`.

## Serial protocol

```
S3:F=1,G=640,T=71.5     raw readings (flame, smoke ADC, °C) - any field may be omitted
S3:1                    legacy verdict from the v1 sketch (1 = fire) - still supported
```

Hardware: flash `firmware/fire_node_mega/fire_node_mega.ino` to an Arduino Mega, close the Serial Monitor,
then sidebar → **Arduino Serial Mode** → port → **Connect**. (The original Uno flame-only sketch is kept in
`firmware/fire_node_uno_legacy/`.)

## Alerts to your phone

Set environment variables **before** starting the app (never put secrets in the code):

```bash
# Telegram:  create a bot with @BotFather, send it a message, get your chat id
set FIRE_TELEGRAM_TOKEN=123456:ABC...
set FIRE_TELEGRAM_CHAT_ID=987654321
# optional: FIRE_SMTP_HOST/PORT/USER/PASSWORD, FIRE_EMAIL_FROM/TO, FIRE_TWILIO_SID/TOKEN/FROM, FIRE_SMS_TO,
#           FIRE_WEBHOOK_URL, FIRE_ESP32_URL
```

Sidebar → **Alert delivery** shows which channels are configured and has a **Send test alert** button.
Alerts are sent on a *new fire*, as a *reminder* every 2 min while active, and *all clear* afterwards.

## Project structure

```
Smart-Fire-System/
├── smart_fire_system/
│   ├── app.py                 Streamlit page (tabs: live / analytics / history / how it works)
│   ├── config.py              every threshold and setting
│   ├── data/building.json     the building graph (edit to change the floor plan)
│   ├── modules/               building · fire_detection · fire_spread · route_planner · simulator
│   │                          serial_reader · alerts · notifier · storage · analytics · map_view · ui_components
│   └── tests/                 test_scenarios.py (v1 behaviour) · test_advanced.py (v2 features)
├── firmware/                  fire_node_mega (advanced) · fire_node_uno_legacy (original)
└── docs/                      project report (PDF) and its generator
```

## Limitations and future work

Single floor; a simple spread model (not CFD); walking time uses room-centre distances; the sensors are hobby
grade. Next steps: multiple floors and stairs, occupancy-aware routing, ESP32/MQTT wireless nodes, a camera +
CNN flame detector as a fourth fusion input, and an automatic sprinkler / door-closing actuator.
