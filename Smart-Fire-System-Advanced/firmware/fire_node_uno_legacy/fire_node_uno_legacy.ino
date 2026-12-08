/*
  Smart Fire System - ORIGINAL flame-only firmware for Arduino Uno (v1 protocol, still supported).

  8 x KY-026 flame sensors on D2..D9. Prints  S1:0 ... S8:1   (1 = fire, 0 = normal).
  The dashboard trusts this 0/1 verdict immediately (no fusion).
  For smoke + temperature fusion use firmware/fire_node_mega instead.
*/
const int flamePins[8] = {2, 3, 4, 5, 6, 7, 8, 9};

void setup() {
  Serial.begin(9600);
  for (int i = 0; i < 8; i++) pinMode(flamePins[i], INPUT);
}

void loop() {
  for (int i = 0; i < 8; i++) {
    int fire = (digitalRead(flamePins[i]) == LOW) ? 1 : 0;   // flip if your module is inverted
    Serial.print("S"); Serial.print(i + 1); Serial.print(":"); Serial.println(fire);
  }
  delay(500);
}
