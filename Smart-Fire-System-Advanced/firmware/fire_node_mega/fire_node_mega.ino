/*
  Smart Fire System v2 - multi-sensor node firmware  (Arduino Mega 2560)

  One MQ-2 smoke sensor + one LM35 temperature sensor + one KY-026 flame sensor per room.
  8 rooms x (1 flame digital + 2 analog) = 8 digital + 16 analog pins -> fits a Mega exactly.

  Sends one line per room every SEND_INTERVAL_MS over USB serial (9600 baud):

      S3:F=1,G=640,T=71.5
        F = flame   (1 = flame seen, 0 = no flame)
        G = smoke   (MQ-2 analog value 0-1023)
        T = temperature in deg C (LM35, 10 mV per deg C)

  The Python dashboard fuses the three values (flame + smoke + heat) - the Arduino does NOT
  decide "fire / no fire" itself. That keeps all tuning in one place (config.py).

  Wiring (per room i = 0..7):
    KY-026 D0  -> FLAME_PIN[i]      (digital, many modules pull LOW on flame - see FLAME_ACTIVE_LOW)
    MQ-2   AO  -> SMOKE_PIN[i]      (analog)
    LM35   OUT -> TEMP_PIN[i]       (analog)
    All sensors: VCC -> 5 V, GND -> GND.  MQ-2 needs ~24-48 h burn-in and a 2 min warm-up.
  Safety: this is a prototype - it does NOT replace a certified fire alarm.
*/

const uint8_t ROOM_COUNT = 8;
const uint8_t FLAME_PIN[ROOM_COUNT] = {22, 23, 24, 25, 26, 27, 28, 29};
const uint8_t SMOKE_PIN[ROOM_COUNT] = {A0, A1, A2, A3, A4, A5, A6, A7};
const uint8_t TEMP_PIN[ROOM_COUNT]  = {A8, A9, A10, A11, A12, A13, A14, A15};

const bool FLAME_ACTIVE_LOW = true;          // flip if your module outputs HIGH on flame
const unsigned long SEND_INTERVAL_MS = 500;
const uint8_t SAMPLES = 8;                   // average 8 ADC samples to reduce noise

// optional local buzzer: sounds when ANY room has a flame AND (smoke high OR hot)
const uint8_t BUZZER_PIN = 30;
const int LOCAL_SMOKE_LIMIT = 600;
const float LOCAL_TEMP_LIMIT_C = 65.0;

unsigned long lastSend = 0;

float readAverage(uint8_t pin) {
  long sum = 0;
  for (uint8_t i = 0; i < SAMPLES; i++) {
    sum += analogRead(pin);
    delayMicroseconds(200);
  }
  return sum / (float)SAMPLES;
}

void setup() {
  Serial.begin(9600);                        // must match the baud rate in the dashboard
  for (uint8_t i = 0; i < ROOM_COUNT; i++) pinMode(FLAME_PIN[i], INPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);
}

void loop() {
  if (millis() - lastSend < SEND_INTERVAL_MS) return;
  lastSend = millis();

  bool localAlarm = false;
  for (uint8_t i = 0; i < ROOM_COUNT; i++) {
    int flame = (digitalRead(FLAME_PIN[i]) == (FLAME_ACTIVE_LOW ? LOW : HIGH)) ? 1 : 0;
    int smoke = (int)readAverage(SMOKE_PIN[i]);
    // LM35: 10 mV per deg C; Mega ADC = 5.0 V / 1023
    float tempC = readAverage(TEMP_PIN[i]) * (5.0 * 100.0 / 1023.0);

    Serial.print('S'); Serial.print(i + 1);
    Serial.print(":F="); Serial.print(flame);
    Serial.print(",G="); Serial.print(smoke);
    Serial.print(",T="); Serial.println(tempC, 1);

    if (flame && (smoke > LOCAL_SMOKE_LIMIT || tempC > LOCAL_TEMP_LIMIT_C)) localAlarm = true;
  }
  digitalWrite(BUZZER_PIN, localAlarm ? HIGH : LOW);   // works even if the PC is off
}
