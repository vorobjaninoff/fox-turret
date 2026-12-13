// Fox Turret — прошивка ESP32.
//
// Комп шлёт команды по Wi-Fi (обычные HTTP-запросы):
//   /status                        — что сейчас происходит (углы, температура, блокировки)
//   /aim?pan=90&tilt=80            — навестись со скоростью по умолчанию
//   /aim?pan=90&tilt=80&speed=400  — то же, но с другой скоростью (°/с) только для этого движения
//   /fire?ms=1200                  — открыть клапан на N миллисекунд
//   /park                          — вернуться в парковочное положение
//   /config?speed=40               — сменить скорость по умолчанию (запоминается и после выключения)
//   /                              — страница управления для телефона (firmware/include/web_ui.h)
//
// Правила безопасности живут ЗДЕСЬ и не зависят от компа:
//   1. Клапан открыт не дольше VALVE_MAX_MS, что бы ни попросили.
//   2. Между выстрелами пауза COOLDOWN_MS.
//   3. Нет запросов от компа дольше WATCHDOG_MS -> клапан закрыт, парковка.
//   4. Температура <= FROST_LIMIT_C -> стрелять отказываемся.
//   5. При включении клапан закрыт первым же действием.
//   6. (этап 3, ещё не сделано) Сектор стрельбы: вправо — соседский участок, там бывают дети.
//      Граница поворота и потолок наклона — константы здесь, НЕ через /config. См. CLAUDE.md.
//
// Обновление по воздуху (OTA): pio run -d firmware -e ota -t upload (пароль — OTA_PASS в secrets.h,
// на компе — переменная TURRET_OTA_PASS). На время заливки клапан закрыт, сервы отпущены.
//
// Сервы: после выстрела турель паркуется, постояв в парковке — сервы «отпускаются»
// (без сигнала они не гудят и не греются). Последняя позиция хранится в памяти платы,
// и при следующем движении (даже после перезагрузки) сервам сначала подаётся именно она —
// поэтому нет рывка. Рывок будет, только если вал провернули руками, пока серва была отпущена.

#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include <ESPmDNS.h>
#include <Ticker.h>
#include <Preferences.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <ArduinoOTA.h>
#include "secrets.h"
#ifndef OTA_PASS
#error "Добавь в firmware/include/secrets.h строку #define OTA_PASS \"...\" (см. secrets.example.h)"
#endif
#include "web_ui.h"
#include "soc/gpio_periph.h"
#include "soc/io_mux_reg.h"

// ---------- Ножки (GPIO) ----------
const int PIN_PAN = 18;    // сигнал сервы «влево-вправо»
const int PIN_TILT = 19;   // сигнал сервы «вверх-вниз»
const int PIN_VALVE = 23;  // MOSFET клапана (на столе — светодиод)
const int PIN_TEMP = 4;    // данные DS18B20 (нужен резистор 4.7 кОм к 3.3V)

// ---------- Настройки безопасности ----------
const uint32_t VALVE_MAX_MS = 2000;  // потолок одного выстрела
const uint32_t VALVE_MIN_MS = 50;
const uint32_t COOLDOWN_MS = 5000;   // пауза между выстрелами
const uint32_t WATCHDOG_MS = 5000;   // сколько терпим тишину от компа
const float FROST_LIMIT_C = 2.0;
// Нет датчика (отвалился провод, сгорел) — мороз не проверить, поэтому не стреляем (13.12.2026: сборка полная).
const bool TEMP_SENSOR_REQUIRED = true;

// ---------- Настройки серв ----------
// Поворот: упоров нет, весь ход сервы.
// Парковка — «нейтраль»: ствол прямо и горизонтально.
// За пределами 0–180° (импульс короче 500 / длиннее 2500 мкс) DS3218 срывается в непрерывное
// вращение и накручивает провода — проверено 30.11.2026. Поэтому запас 2° с каждой стороны.
// 03.12.2026 турель пересобрана: качалки надеты так, что 90° = ствол прямо и горизонтально.
// Наклон: низ 40° — задан вручную; верх 130° — механика, упор ещё не найден (дальше всё равно режет потолок).
const float TILT_MIN = 40, TILT_MAX = 130, TILT_PARK = 90;

// ---------- Сектор стрельбы: соседи слева и справа, там дети ----------
// Потолок наклона по направлениям: «поворот → макс. наклон», при котором струя ещё падает на НАШУ сторону.
// Снят calibrate.py на установленной турели 13.12.2026 (calibration.json → sector.ceiling).
// Между записями — прямая линия. Крайние записи = края поворота: дальше турель не поедет вовсе.
// НЕ меняется по Wi-Fi (/config) — только перепрошивкой. Перенесли турель/форсунку — снять заново.
struct CeilPoint { float pan, tilt; };
const CeilPoint TILT_CEILING[] = {
  {33, 78}, {51, 84}, {60, 90}, {66, 105}, {90, 105}, {93, 99}, {111, 93},
  {118, 90},  // 13.12: ближний левый угол у забора — по словам хозяина, до 90° струя остаётся у нас
};
const int N_CEIL = sizeof(TILT_CEILING) / sizeof(TILT_CEILING[0]);
const float PAN_MIN = TILT_CEILING[0].pan, PAN_MAX = TILT_CEILING[N_CEIL - 1].pan, PAN_PARK = 90;
// Запас для клапана: веер качает ствол на пару градусов, плюс ветер. Клапан открывается/держится открытым,
// только если даже в худшей точке окна ±FIRE_SWAY_DEG по повороту ствол ниже потолка на FIRE_MARGIN_DEG.
const float FIRE_SWAY_DEG = 3, FIRE_MARGIN_DEG = 2;

float tiltCeiling(float pan) {
  if (pan <= TILT_CEILING[0].pan) return TILT_CEILING[0].tilt;
  for (int i = 1; i < N_CEIL; i++) {
    const CeilPoint &a = TILT_CEILING[i - 1], &b = TILT_CEILING[i];
    if (pan <= b.pan) return a.tilt + (b.tilt - a.tilt) * (pan - a.pan) / (b.pan - a.pan);
  }
  return TILT_CEILING[N_CEIL - 1].tilt;
}

// Можно ли держать клапан открытым в этом положении.
bool inFireSector(float pan, float tilt) {
  float lowest = 999;
  for (float p = pan - FIRE_SWAY_DEG; p <= pan + FIRE_SWAY_DEG + 0.01f; p += 0.5f) lowest = min(lowest, tiltCeiling(p));
  return tilt <= lowest - FIRE_MARGIN_DEG;
}
const int SERVO_US_MIN = 500, SERVO_US_MAX = 2500;  // DS3218: импульс на 0° и 180°

// Скорость наведения, °/с. По умолчанию — медленно и тихо; меняется командой без перепрошивки.
// 600 — практически «рывок»: DS3218 физически быстрее не умеет.
const float DEFAULT_SPEED_DEG_S = 60;
const float SPEED_MIN = 5, SPEED_MAX = 600;

const uint32_t PARK_AFTER_SHOT_MS = 1000;  // через сколько после выстрела уезжать в парковку
const uint32_t DETACH_AFTER_MS = 2000;     // сколько стоять в парковке перед тем, как отпустить сервы
const uint32_t SERVO_SETTLE_MS = 500;      // после захвата серв: ствол рывком возвращается из провиса — не стрелять

// ---------- Состояние ----------
WebServer server(80);
OneWire oneWire(PIN_TEMP);
DallasTemperature tempSensor(&oneWire);
Ticker valveFailsafe;  // отдельный таймер: закроет клапан, даже если основной цикл завис
Preferences prefs;     // маленькая память платы, переживает выключение

float curPan = PAN_PARK, curTilt = TILT_PARK;  // куда серва смотрит сейчас (по нашим командам)
float tgtPan = PAN_PARK, tgtTilt = TILT_PARK;  // куда едем
float savedPan = NAN, savedTilt = NAN;         // что записано в памяти
float defaultSpeed = DEFAULT_SPEED_DEG_S;      // скорость по умолчанию
float moveSpeed = DEFAULT_SPEED_DEG_S;         // скорость текущего движения
bool servosOn = false;                         // подаём ли сигнал на сервы
uint32_t servosOnAt = 0;                       // когда взяли сервы (для SERVO_SETTLE_MS)
bool holdOn = false;                           // режим калибровки: держать сервы, не отпускать
uint32_t lastMoveAt = 0;

volatile bool valveOpen = false;
volatile uint32_t valveClosedAt = 0;
uint32_t valveOpenedAt = 0, valveDuration = 0;
bool hasFired = false;
bool parkAfterShot = false;

uint32_t lastContact = 0;
bool linkLost = true;  // до первого запроса считаем, что связи нет

float tempC = NAN;
bool tempValid = false;

// ---------- Клапан ----------
void closeValve() {
  digitalWrite(PIN_VALVE, LOW);
  if (valveOpen) {
    valveOpen = false;
    valveClosedAt = millis();
  }
}

bool frostBlocked() {
  if (tempValid) return tempC <= FROST_LIMIT_C;
  return TEMP_SENSOR_REQUIRED;
}

uint32_t cooldownLeft() {
  if (!hasFired || valveOpen) return 0;
  uint32_t passed = millis() - valveClosedAt;
  return passed >= COOLDOWN_MS ? 0 : COOLDOWN_MS - passed;
}

// ---------- Сервы ----------
// Сигнал серв формируем сами (аппаратный ШИМ ESP32, 50 Гц): угол -> длина импульса.
// Без библиотеки: она не выпускает импульс длиннее 2500 мкс.
const int SERVO_PWM_BITS = 16;  // 65536 шагов на период 20 мс (~0.3 мкс на шаг)
int panUs = 0, tiltUs = 0;      // что сейчас выдаём (для diag)

int angleToUs(float angle) {
  int us = SERVO_US_MIN + (int)(angle / 180.0f * (SERVO_US_MAX - SERVO_US_MIN));
  // Последний рубеж: импульс за пределами спеки = серва срывается в полный оборот.
  return constrain(us, SERVO_US_MIN, SERVO_US_MAX);
}

void writeServo(int pin, float angle) {
  int us = angleToUs(angle);
  ledcWrite(pin, (uint32_t)((uint64_t)us * ((1 << SERVO_PWM_BITS) - 1) / 20000));
  (pin == PIN_PAN ? panUs : tiltUs) = us;
}

void savePosition() {
  if (fabsf(curPan - savedPan) < 0.5f && fabsf(curTilt - savedTilt) < 0.5f) return;  // не трём память зря
  prefs.putFloat("pan", curPan);
  prefs.putFloat("tilt", curTilt);
  savedPan = curPan;
  savedTilt = curTilt;
}

void servosAttach() {
  if (servosOn) return;
  // ledcAttach стартует с нулевым импульсом (серва его игнорирует), и сразу же
  // подаём последнюю известную позицию — иначе серва прыгнула бы в неё рывком.
  ledcAttach(PIN_PAN, 50, SERVO_PWM_BITS);
  ledcAttach(PIN_TILT, 50, SERVO_PWM_BITS);
  writeServo(PIN_PAN, curPan);
  writeServo(PIN_TILT, curTilt);
  servosOn = true;
  servosOnAt = lastMoveAt = millis();
}

void servosDetach() {
  if (!servosOn) return;
  closeValve();  // отпущенный ствол провисает и гуляет от ветра — вода ушла бы куда попало
  // Сначала нулевой импульс и ждём период (20 мс): новое значение ШИМ включается с начала периода, так что
  // текущий импульс досылается целиком. Если отключить ШИМ посреди импульса, серва получит обрубок
  // и уедет в крайнее положение — а DS3218 без сигнала держит последнее положение (13.12.2026: ствол
  // стоял в углу вправо-вниз, а плата считала, что он на 90/90).
  ledcWrite(PIN_PAN, 0);
  ledcWrite(PIN_TILT, 0);
  delay(25);
  ledcDetach(PIN_PAN);
  ledcDetach(PIN_TILT);
  panUs = tiltUs = 0;
  // Сигнальный провод держим в нуле, а не «в воздухе»: иначе помехи дёргают серву.
  pinMode(PIN_PAN, OUTPUT);
  digitalWrite(PIN_PAN, LOW);
  pinMode(PIN_TILT, OUTPUT);
  digitalWrite(PIN_TILT, LOW);
  servosOn = false;
  savePosition();
  Serial.println("сервы отпущены");
}

// speed <= 0 — скорость по умолчанию.
void setTarget(float pan, float tilt, float speed) {
  tgtPan = constrain(pan, PAN_MIN, PAN_MAX);
  tgtTilt = constrain(tilt, TILT_MIN, min(TILT_MAX, tiltCeiling(tgtPan)));
  moveSpeed = speed > 0 ? constrain(speed, SPEED_MIN, SPEED_MAX) : defaultSpeed;
  if (!valveOpen) parkAfterShot = false;  // новая команда после выстрела отменяет автопарковку
  bool needMove = tgtPan != curPan || tgtTilt != curTilt;
  if (needMove) servosAttach();  // стоим где просили и сервы отпущены — не будим их
}

void goPark() { setTarget(PAN_PARK, TILT_PARK, 0); }

void setDefaultSpeed(float s) {
  defaultSpeed = constrain(s, SPEED_MIN, SPEED_MAX);
  prefs.putFloat("speed", defaultSpeed);
}

float stepToward(float cur, float tgt, float maxStep) {
  float d = tgt - cur;
  if (fabsf(d) <= maxStep) return tgt;
  return cur + (d > 0 ? maxStep : -maxStep);
}

void updateServos() {
  static uint32_t last = 0;
  uint32_t now = millis();
  if (now - last < 20) return;
  float maxStep = moveSpeed * (now - last) / 1000.0f;
  last = now;
  if (!servosOn) return;

  bool moving = curPan != tgtPan || curTilt != tgtTilt;
  curPan = stepToward(curPan, tgtPan, maxStep);
  curTilt = stepToward(curTilt, tgtTilt, maxStep);
  writeServo(PIN_PAN, curPan);
  writeServo(PIN_TILT, curTilt);
  if (moving) lastMoveAt = now;

  bool parked = curPan == PAN_PARK && curTilt == TILT_PARK;
  if (parked && !moving && !valveOpen && !holdOn && now - lastMoveAt > DETACH_AFTER_MS) servosDetach();
}

// ---------- Температура ----------
void updateTemperature() {
  static uint32_t last = 0;
  static bool requested = false;
  if (millis() - last < 2000) return;
  last = millis();
  if (requested) {
    float t = tempSensor.getTempCByIndex(0);
    tempValid = (t != DEVICE_DISCONNECTED_C);
    tempC = tempValid ? t : NAN;
  }
  tempSensor.requestTemperatures();  // ответ заберём на следующем круге
  requested = true;
}

// ---------- Ответы компу ----------
void sendStatus(int code, const char *result) {
  char buf[768];
  char tempStr[16];
  if (tempValid) snprintf(tempStr, sizeof(tempStr), "%.1f", tempC);
  else strcpy(tempStr, "null");
  snprintf(buf, sizeof(buf),
           "{\"result\":\"%s\",\"pan\":%.1f,\"tilt\":%.1f,\"target_pan\":%.1f,\"target_tilt\":%.1f,"
           "\"speed\":%.0f,\"servos_on\":%s,"
           "\"valve_open\":%s,\"cooldown_ms\":%u,\"temp_c\":%s,\"frost_block\":%s,\"in_sector\":%s,\"rssi\":%d,\"uptime_s\":%u,"
           "\"pan_min\":%.0f,\"pan_max\":%.0f,\"tilt_min\":%.0f,\"tilt_max\":%.0f,"
           "\"park_pan\":%.0f,\"park_tilt\":%.0f,\"fire_max_ms\":%u,\"speed_min\":%.0f,\"speed_max\":%.0f}\n",
           result, curPan, curTilt, tgtPan, tgtTilt,
           defaultSpeed, servosOn ? "true" : "false",
           valveOpen ? "true" : "false", (unsigned)cooldownLeft(), tempStr,
           frostBlocked() ? "true" : "false", inFireSector(curPan, curTilt) ? "true" : "false", (int)WiFi.RSSI(), (unsigned)(millis() / 1000),
           PAN_MIN, PAN_MAX, TILT_MIN, TILT_MAX, PAN_PARK, TILT_PARK, (unsigned)VALVE_MAX_MS,
           SPEED_MIN, SPEED_MAX);
  server.send(code, "application/json", buf);
}

void touch() {  // любой запрос от компа = «связь есть»
  lastContact = millis();
  linkLost = false;
}

void handleStatus() { touch(); sendStatus(200, "ok"); }

void handleAim() {
  touch();
  if (!server.hasArg("pan") || !server.hasArg("tilt")) return sendStatus(400, "need_pan_and_tilt");
  float speed = server.hasArg("speed") ? server.arg("speed").toFloat() : 0;
  setTarget(server.arg("pan").toFloat(), server.arg("tilt").toFloat(), speed);
  servosAttach();  // «наведись» = держи, даже если уже стоим там (иначе выстрел сюда получит refused_servos_off)
  sendStatus(200, "ok");
}

void handlePark() {
  touch();
  goPark();
  sendStatus(200, "ok");
}

void handleConfig() {
  touch();
  if (server.hasArg("speed")) setDefaultSpeed(server.arg("speed").toFloat());
  sendStatus(200, "ok");
}

// Сервы не держат ствол — куда он смотрит, неизвестно (провис, ветер, рукой повернули).
const char *servoRefusal() {
  if (!servosOn) return "refused_servos_off";
  if (millis() - servosOnAt < SERVO_SETTLE_MS) return "refused_servos_settling";
  return nullptr;
}

// Выстрел со всеми проверками. Возвращает "fired" или причину отказа.
const char *tryFire(long requestedMs) {
  if (valveOpen) return "refused_already_firing";
  if (const char *r = servoRefusal()) return r;
  if (frostBlocked()) return "refused_frost";
  if (cooldownLeft() > 0) return "refused_cooldown";
  if (!inFireSector(curPan, curTilt) || !inFireSector(tgtPan, tgtTilt)) return "refused_sector";
  uint32_t ms = constrain(requestedMs, (long)VALVE_MIN_MS, (long)VALVE_MAX_MS);
  valveDuration = ms;
  valveOpenedAt = millis();
  hasFired = true;
  parkAfterShot = true;
  valveOpen = true;
  valveFailsafe.once_ms(ms, closeValve);
  digitalWrite(PIN_VALVE, HIGH);
  Serial.printf("ВЫСТРЕЛ %u мс\n", (unsigned)ms);
  return "fired";
}

// ВРЕМЕННО (12.12.2026, отладка MOSFET): клапан тогглом — /valve?open=1 / /valve?open=0.
// Страховки остаются: мороз, потолок VALVE_TEST_MAX_MS, сторож связи. Убрать после отладки.
const uint32_t VALVE_TEST_MAX_MS = 30000;
void handleValveTest() {
  touch();
  if (server.arg("open") != "1") {
    closeValve();
    return sendStatus(200, "valve_closed");
  }
  if (valveOpen) return sendStatus(409, "refused_already_firing");
  if (const char *r = servoRefusal()) return sendStatus(409, r);
  if (frostBlocked()) return sendStatus(409, "refused_frost");
  if (!inFireSector(curPan, curTilt) || !inFireSector(tgtPan, tgtTilt)) return sendStatus(409, "refused_sector");
  valveDuration = VALVE_TEST_MAX_MS;
  valveOpenedAt = millis();
  valveOpen = true;
  valveFailsafe.once_ms(VALVE_TEST_MAX_MS, closeValve);
  digitalWrite(PIN_VALVE, HIGH);
  Serial.println("ТЕСТ: клапан открыт (тоггл)");
  sendStatus(200, "valve_open");
}

void handleFire() {
  touch();
  const char *r = tryFire(server.arg("ms").toInt());
  sendStatus(strcmp(r, "fired") == 0 ? 200 : 409, r);
}

// ---------- Wi-Fi: почему не подключились ----------
const char *wifiReasonText(uint8_t r) {
  switch (r) {
    case WIFI_REASON_NO_AP_FOUND: return "сеть не найдена (имя не то, или она только 5 ГГц)";
    case WIFI_REASON_AUTH_FAIL:
    case WIFI_REASON_AUTH_EXPIRE: return "роутер отклонил вход";
    case WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT:
    case WIFI_REASON_HANDSHAKE_TIMEOUT: return "неверный пароль (или WPA3-only)";
    case WIFI_REASON_ASSOC_FAIL: return "роутер не принял подключение";
    case WIFI_REASON_BEACON_TIMEOUT: return "потерян сигнал";
    default: return "другое";
  }
}

void onWifiDisconnected(arduino_event_id_t, arduino_event_info_t info) {
  static uint32_t lastPrint = 0;
  if (millis() - lastPrint < 5000) return;  // не заваливать лог при переподключениях
  lastPrint = millis();
  uint8_t r = info.wifi_sta_disconnected.reason;
  Serial.printf("Wi-Fi: не подключились, код %u — %s\n", r, wifiReasonText(r));
}

// Видит ли плата нашу сеть: канал, сила сигнала, тип защиты.
void wifiScan() {
  Serial.println("wifi: ищу сети...");
  int n = WiFi.scanNetworks();
  bool found = false;
  for (int i = 0; i < n; i++) {
    if (WiFi.SSID(i) != WIFI_SSID) continue;
    found = true;
    Serial.printf("wifi: наша сеть видна: канал %d, сигнал %d дБм, защита %d\n",
                  WiFi.channel(i), WiFi.RSSI(i), (int)WiFi.encryptionType(i));
  }
  if (!found) Serial.printf("wifi: нашей сети среди %d найденных НЕТ (только 5 ГГц? опечатка в имени?)\n", n);
  Serial.printf("wifi: статус %d (3 = подключено)\n", (int)WiFi.status());
  WiFi.scanDelete();
}

// ---------- Команды по USB (для отладки на столе, без Wi-Fi) ----------
//   aim 60 90       — навестись (поворот, наклон) со скоростью по умолчанию
//   aim 60 90 400   — то же со скоростью 400 °/с
//   speed 40        — скорость по умолчанию (запоминается)
//   park            — в парковку
//   status          — ответ: pos <pan> <tilt> speed <°/с> servos <on|off>
//   hold 1 / hold 0 — держать сервы включёнными (калибровка) / снова отпускать в парковке
//   fire 300        — выстрел на 300 мс (все проверки те же, что по Wi-Fi)
// Считаются «связью с компом», поэтому через WATCHDOG_MS тишины турель паркуется.
void handleSerial() {
  static String line;
  while (Serial.available()) {
    char c = Serial.read();
    if (c != '\n' && c != '\r') { if (line.length() < 40) line += c; continue; }
    float p, t, s = 0;
    if (sscanf(line.c_str(), "aim %f %f %f", &p, &t, &s) >= 2) {
      touch();
      setTarget(p, t, s);
      Serial.printf("ok: еду на pan=%.0f tilt=%.0f\n", tgtPan, tgtTilt);
    } else if (sscanf(line.c_str(), "speed %f", &s) == 1) {
      touch();
      setDefaultSpeed(s);
      Serial.printf("ok: скорость %.0f °/с\n", defaultSpeed);
    } else if (line == "park") {
      touch();
      goPark();
      Serial.println("ok: паркуюсь");
    } else if (line == "status") {
      touch();
      Serial.printf("pos %.1f %.1f speed %.0f servos %s up %lu\n", curPan, curTilt, defaultSpeed,
                    servosOn ? "on" : "off", (unsigned long)millis());
    } else if (sscanf(line.c_str(), "fire %f", &s) == 1) {
      touch();
      const char *r = tryFire((long)s);
      if (strcmp(r, "fired") != 0) Serial.printf("отказ: %s (пауза ещё %u мс)\n", r, (unsigned)cooldownLeft());
    } else if (sscanf(line.c_str(), "hold %f", &s) == 1) {
      touch();
      holdOn = s != 0;
      if (holdOn) servosAttach();  // сразу взять сервы в руки — в текущей позиции
      Serial.printf("ok: hold %s\n", holdOn ? "on" : "off");
    } else if (line == "wifi") {
      wifiScan();
    } else if (line == "diag") {
      // Что реально подключено к ножкам серв: 256 = обычный выход (сигнала нет), иначе — генератор ШИМ.
      touch();
      const int pins[] = {PIN_PAN, PIN_TILT};
      for (int pin : pins) {
        uint32_t sel = REG_READ(GPIO_FUNC0_OUT_SEL_CFG_REG + 4 * pin) & 0x1FF;
        Serial.printf("diag GPIO%d: %s (%u)\n", pin, sel == 256 ? "обычный выход, сигнала НЕТ" : "ШИМ, сигнал идёт", (unsigned)sel);
      }
      // Меряем импульс прямо на ножке: включаем у неё «вход» параллельно с выходом.
      for (int pin : pins) {
        PIN_INPUT_ENABLE(GPIO_PIN_MUX_REG[pin]);
        unsigned long w = pulseIn(pin, HIGH, 60000);
        Serial.printf("diag GPIO%d: импульс на ножке %lu мкс%s\n", pin, w, w == 0 ? " (импульсов нет)" : "");
      }
      Serial.printf("diag задано: pan %d мкс, tilt %d мкс, сервы %s\n", panUs, tiltUs, servosOn ? "on" : "off");
    } else if (line.length() > 0) {
      Serial.println("не понял. Команды: aim <pan> <tilt> [скорость] | speed <°/с> | park | status | hold 1|0 | fire <мс> | diag | wifi");
    }
    line = "";
  }
}

// ---------- Прошивка по воздуху (OTA) ----------
// Пока пишется новая прошивка (~30 с), loop() не крутится — поэтому заранее закрываем клапан
// и отпускаем сервы. Прошивка пишется во второй слот памяти; оборвалась — остаёмся на старой.
bool otaReady = false;

void setupOta() {
  ArduinoOTA.setHostname("turret");
  ArduinoOTA.setPassword(OTA_PASS);   // без пароля любой в домашней сети снял бы все ограничения
  ArduinoOTA.setMdnsEnabled(false);   // имя turret.local объявляем сами (в loop)
  ArduinoOTA.onStart([]() {
    closeValve();
    if (servosOn) servosDetach();
    Serial.println("OTA: принимаю новую прошивку — клапан закрыт, сервы отпущены");
  });
  ArduinoOTA.onEnd([]() { Serial.println("OTA: готово, перезагружаюсь"); });
  ArduinoOTA.onError([](ota_error_t e) { Serial.printf("OTA: ошибка %u, остаюсь на старой прошивке\n", (unsigned)e); });
  ArduinoOTA.begin();
  otaReady = true;
  Serial.println("OTA: жду обновлений по Wi-Fi (порт 3232)");
}

// ---------- Запуск ----------
void setup() {
  // Правило 5: первым делом — клапан закрыт.
  pinMode(PIN_VALVE, OUTPUT);
  digitalWrite(PIN_VALVE, LOW);
  // Сервы молчат, пока не понадобятся (сигнал в нуле — без помех).
  pinMode(PIN_PAN, OUTPUT);
  digitalWrite(PIN_PAN, LOW);
  pinMode(PIN_TILT, OUTPUT);
  digitalWrite(PIN_TILT, LOW);

  Serial.begin(115200);
  Serial.println("\nFox Turret: запуск");
  const char *why = "другое";
  switch (esp_reset_reason()) {
    case ESP_RST_POWERON: why = "включение питания / USB"; break;
    case ESP_RST_SW: why = "программный (после заливки)"; break;
    case ESP_RST_PANIC: why = "СБОЙ ПРОШИВКИ"; break;
    case ESP_RST_BROWNOUT: why = "ПРОСАДКА ПИТАНИЯ (brownout)"; break;
    case ESP_RST_INT_WDT:
    case ESP_RST_TASK_WDT:
    case ESP_RST_WDT: why = "ЗАВИСАНИЕ (watchdog)"; break;
    case ESP_RST_EXT: why = "кнопка EN / сигнал сброса"; break;
    default: break;
  }
  Serial.printf("boot: причина перезагрузки — %s\n", why);

  // Где сервы стояли перед выключением, и какая была скорость.
  prefs.begin("turret", false);
  savedPan = prefs.getFloat("pan", PAN_PARK);
  savedTilt = prefs.getFloat("tilt", TILT_PARK);
  curPan = tgtPan = constrain(savedPan, PAN_MIN, PAN_MAX);
  curTilt = tgtTilt = constrain(savedTilt, TILT_MIN, TILT_MAX);
  defaultSpeed = moveSpeed = constrain(prefs.getFloat("speed", DEFAULT_SPEED_DEG_S), SPEED_MIN, SPEED_MAX);
  Serial.printf("Последняя позиция: pan=%.0f tilt=%.0f, скорость %.0f °/с\n", curPan, curTilt, defaultSpeed);


  tempSensor.begin();
  tempSensor.setWaitForConversion(false);  // не ждать датчик, чтобы цикл не замирал

  WiFi.setHostname("turret");  // так плата видна в роутере (до WiFi.mode)
  WiFi.mode(WIFI_STA);
  WiFi.onEvent(onWifiDisconnected, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.printf("Wi-Fi: подключаюсь к «%s»...\n", WIFI_SSID);

  server.on("/", []() { server.send_P(200, "text/html; charset=utf-8", WEB_UI_HTML); });
  server.on("/status", handleStatus);
  server.on("/aim", handleAim);
  server.on("/park", handlePark);
  server.on("/fire", handleFire);
  server.on("/valve", handleValveTest);  // ВРЕМЕННО, см. handleValveTest
  server.on("/config", handleConfig);
  server.onNotFound([]() { server.send(404, "text/plain", "unknown command\n"); });
  server.begin();
}

void loop() {
  // Правило 1 (дубль таймера): время вышло — закрыть.
  if (valveOpen && millis() - valveOpenedAt >= valveDuration) closeValve();
  // Сектор: ствол (в т.ч. во время движения с открытой водой) вышел за потолок — закрыть сразу.
  if (valveOpen && !inFireSector(curPan, curTilt)) {
    closeValve();
    Serial.printf("Сектор: pan=%.1f tilt=%.1f выше потолка — клапан закрыт\n", curPan, curTilt);
  }

  // Сервы отпустились при открытой воде (не должно случаться, но) — закрыть.
  if (valveOpen && !servosOn) closeValve();

  // После выстрела — в парковку.
  if (parkAfterShot && !valveOpen && millis() - valveClosedAt >= PARK_AFTER_SHOT_MS) {
    goPark();
    parkAfterShot = false;
  }

  // Правило 3: комп молчит — закрыть клапан и припарковаться.
  if (!linkLost && millis() - lastContact > WATCHDOG_MS) {
    linkLost = true;
    closeValve();
    goPark();
    Serial.println("Связь с компом потеряна: клапан закрыт, паркуюсь");
  }

  // Сообщить адрес, когда Wi-Fi подключился (и после каждого переподключения).
  static bool wasConnected = false;
  bool connected = WiFi.status() == WL_CONNECTED;
  if (connected && !wasConnected) {
    MDNS.end();
    MDNS.begin("turret");
    if (!otaReady) setupOta();
    Serial.printf("Wi-Fi: подключено, адрес http://%s/status (или http://turret.local/status)\n",
                  WiFi.localIP().toString().c_str());
  }
  if (!connected && wasConnected) Serial.println("Wi-Fi: связь пропала, переподключаюсь");
  wasConnected = connected;

  server.handleClient();
  if (otaReady) ArduinoOTA.handle();
  handleSerial();
  updateServos();
  updateTemperature();
}
