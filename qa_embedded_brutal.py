#!/usr/bin/env python3
"""
ARACHNID - BRUTAL EMBEDDED TEST (Arduino, ESP32, STM32)
=======================================================
    python qa_embedded_brutal.py

Three small firmware projects with 32 bugs hidden the way they hide on real boards:

  - a parking barrier on an Arduino Uno (gate.ino): an interrupt flag that is not volatile, Serial.println and delay()
    inside interrupts (one of them through a helper function), `5 * 60 * 1000` worked out as a 16-bit int, a pin number
    given to attachInterrupt(), `int bootTime = millis()`, `millis() > start + time`, a 4-byte counter read while the
    interrupt can change it, a wait for a pin that never ends, and a String built on every turn of loop();
  - a weather station on an ESP32 (weather.ino): an interrupt function without IRAM_ATTR, a String inside a timer
    interrupt, the Wi-Fi and MQTT passwords written in the sketch, `while (WiFi.status() != WL_CONNECTED)` with no time
    limit, an MQTT client whose loop() is never called, a 64-bit counter read in two halves, and micros() rolling over;
  - a water-tank controller on an STM32, made with CubeMX (main.c, stm32f4xx_it.c, link.c): code written outside the
    USER CODE markers (deleted by Generate Code), HAL_Delay() and a blocking UART send inside interrupts, a UART receive
    never started again in its callback, a buffer inside a function sent with _IT, port B used with its clock off,
    a watchdog that is never refreshed, a flag set in a callback but not volatile, and HAL_GetTick() rolling over.

Every bug must be found on its exact line. The clean twin has every bug fixed AND correct code that looks like the bugs
(5UL * 60 * 1000, `attachInterrupt(1, ...)` written the old way, a password read from arduino_secrets.h, a Wi-Fi wait
with a time limit, a static buffer sent with _IT, a local buffer sent with the blocking call, ...): Arachnid must report
nothing at all there.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEDGER = HERE / "reports" / "ledger.jsonl"

FIRMWARE = {
 "firmware/gate/gate.ino": "// Parking barrier on an Uno: a sensor on pin 2 sees a car, the barrier stays open for 5 minutes.\n#include <Arduino.h>\n\nconst int SENSOR_PIN = 2;\nconst int EXIT_PIN = 3;\nconst int LED_PIN = 13;\nconst unsigned long OPEN_MS = 5 * 60 * 1000;\n\nbool carWaiting = false;\nvolatile unsigned long carsCounted = 0;\nvolatile byte lastEdge = 0;\nvolatile int ticks = 0;\nunsigned long gateOpenedAt = 0;\n\nvoid logEvent(const char *what)\n{\n    Serial.print(\"event: \");\n    Serial.println(what);\n}\n\nvoid carArrived()\n{\n    carWaiting = true;\n    carsCounted++;\n    lastEdge = 1;\n    Serial.println(\"car!\");\n}\n\nvoid carLeft()\n{\n    lastEdge = 0;\n}\n\nISR(TIMER1_COMPA_vect)\n{\n    ticks++;\n    if (ticks % 1000 == 0)\n        logEvent(\"second\");\n    delay(1);\n}\n\nvoid setup()\n{\n    Serial.begin(9600);\n    pinMode(SENSOR_PIN, INPUT_PULLUP);\n    pinMode(EXIT_PIN, INPUT_PULLUP);\n    pinMode(LED_PIN, OUTPUT);\n    carsCounted = 0;\n    attachInterrupt(digitalPinToInterrupt(SENSOR_PIN), carArrived, FALLING);\n    attachInterrupt(EXIT_PIN, carLeft, RISING);\n    int bootTime = millis();\n    Serial.println(bootTime);\n}\n\nvoid openGate()\n{\n    digitalWrite(LED_PIN, HIGH);\n    gateOpenedAt = millis();\n}\n\nvoid waitForCarToLeave()\n{\n    while (digitalRead(SENSOR_PIN) == LOW);\n}\n\nvoid loop()\n{\n    if (carWaiting) {\n        carWaiting = false;\n        openGate();\n        waitForCarToLeave();\n    }\n    if (millis() > gateOpenedAt + OPEN_MS) {\n        digitalWrite(LED_PIN, LOW);\n    }\n    if (carsCounted % 10 == 0 && lastEdge) {\n        Serial.println(\"ten more cars\");\n    }\n    String status = \"cars: \";\n    status += \"counted\";\n    Serial.println(status);\n}\n",
 "firmware/weather/weather.ino": "// Weather station on an ESP32: a rain gauge on pin 27, readings sent to an MQTT broker every minute.\n#include <WiFi.h>\n#include <PubSubClient.h>\n\nconst char *ssid = \"HomeNet\";\nconst char *password = \"sunflower2024\";\nconst int RAIN_PIN = 27;\nvolatile uint64_t rainTicks = 0;\nvolatile bool rainFlag = false;\nvolatile uint32_t secondsUp = 0;\nhw_timer_t *timer = NULL;\nunsigned long lastSend = 0;\nWiFiClient net;\nPubSubClient mqtt(net);\n\nvoid onRain()\n{\n    rainTicks++;\n    rainFlag = true;\n}\n\nvoid IRAM_ATTR onTimer()\n{\n    secondsUp++;\n    String msg = \"tick\";\n}\n\nvoid setup()\n{\n    Serial.begin(115200);\n    pinMode(RAIN_PIN, INPUT);\n    attachInterrupt(RAIN_PIN, onRain, RISING);\n    timer = timerBegin(0, 80, true);\n    timerAttachInterrupt(timer, &onTimer, true);\n    timerAlarmWrite(timer, 1000000, true);\n    timerAlarmEnable(timer);\n    WiFi.begin(ssid, password);\n    while (WiFi.status() != WL_CONNECTED) {\n        delay(500);\n        Serial.print(\".\");\n    }\n    mqtt.setServer(\"broker.example.org\", 1883);\n    mqtt.connect(\"weather\", \"meet\", \"rain-gauge-77\");\n}\n\nvoid loop()\n{\n    while (!rainFlag);\n    rainFlag = false;\n    uint64_t total = rainTicks;\n    if (micros() >= lastSend + 60000000) {\n        lastSend = micros();\n        char line[24];\n        snprintf(line, sizeof(line), \"%lu\", (unsigned long)total);\n        mqtt.publish(\"weather/rain\", line);\n    }\n}\n",
 "tank/Core/Inc/main.h": "/* USER CODE BEGIN Header */\n/* Water tank controller - pins and shared prototypes. */\n/* USER CODE END Header */\n#ifndef __MAIN_H\n#define __MAIN_H\n\n#include \"stm32f4xx_hal.h\"\n\nvoid Error_Handler(void);\n\n#define LED_Pin GPIO_PIN_5\n#define LED_GPIO_Port GPIOA\n#define PUMP_Pin GPIO_PIN_0\n#define PUMP_GPIO_Port GPIOB\n#define FLOAT_Pin GPIO_PIN_13\n#define FLOAT_GPIO_Port GPIOC\n\n#endif /* __MAIN_H */\n",
 "tank/Core/Src/link.c": "/* Status packets to the display board over UART2. */\n#include \"main.h\"\n\nextern UART_HandleTypeDef huart2;\n\nvoid link_send_status(uint8_t level, uint8_t pump)\n{\n  uint8_t packet[4];\n  packet[0] = 0xA5;\n  packet[1] = level;\n  packet[2] = pump;\n  packet[3] = (uint8_t)(packet[0] ^ level ^ pump);\n  HAL_UART_Transmit_IT(&huart2, packet, sizeof(packet));\n}\n\nvoid link_wait_float(void)\n{\n  while (HAL_GPIO_ReadPin(FLOAT_GPIO_Port, FLOAT_Pin) == GPIO_PIN_SET);\n}\n",
 "tank/Core/Src/main.c": "/* USER CODE BEGIN Header */\n/* Water tank: a float switch on PC13 stops the pump on PB0; \"r\" on UART2 restarts it. */\n/* USER CODE END Header */\n#include \"main.h\"\n\n/* USER CODE BEGIN Includes */\n#include <string.h>\n/* USER CODE END Includes */\n\nIWDG_HandleTypeDef hiwdg;\nUART_HandleTypeDef huart2;\n\n/* USER CODE BEGIN PV */\nuint8_t rxByte;\nuint8_t tankFull = 0;\nuint32_t pumpStartedAt = 0;\n/* USER CODE END PV */\n\nvoid SystemClock_Config(void);\nstatic void MX_GPIO_Init(void);\nstatic void MX_USART2_UART_Init(void);\nstatic void MX_IWDG_Init(void);\n/* USER CODE BEGIN PFP */\nvoid link_send_status(uint8_t level, uint8_t pump);\nvoid link_wait_float(void);\n/* USER CODE END PFP */\n\nint main(void)\n{\n  HAL_Init();\n  SystemClock_Config();\n  MX_GPIO_Init();\n  MX_USART2_UART_Init();\n  MX_IWDG_Init();\n  /* USER CODE BEGIN 2 */\n  HAL_UART_Receive_IT(&huart2, &rxByte, 1);\n  pumpStartedAt = HAL_GetTick();\n  link_wait_float();\n  link_send_status(0, 1);\n  /* USER CODE END 2 */\n\n  /* USER CODE BEGIN WHILE */\n  while (1)\n  {\n    /* USER CODE END WHILE */\n\n    /* USER CODE BEGIN 3 */\n    if (tankFull) {\n      HAL_GPIO_WritePin(PUMP_GPIO_Port, PUMP_Pin, GPIO_PIN_RESET);\n    }\n    if (HAL_GetTick() > pumpStartedAt + 600000) {\n      HAL_GPIO_WritePin(PUMP_GPIO_Port, PUMP_Pin, GPIO_PIN_RESET);\n    }\n    /* USER CODE END 3 */\n    HAL_GPIO_TogglePin(LED_GPIO_Port, LED_Pin);\n    HAL_Delay(500);\n  }\n}\n\nvoid SystemClock_Config(void)\n{\n  RCC_OscInitTypeDef RCC_OscInitStruct = {0};\n  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSI;\n  RCC_OscInitStruct.HSIState = RCC_HSI_ON;\n  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)\n  {\n    Error_Handler();\n  }\n}\n\nstatic void MX_IWDG_Init(void)\n{\n  hiwdg.Instance = IWDG;\n  hiwdg.Init.Prescaler = IWDG_PRESCALER_32;\n  hiwdg.Init.Reload = 4095;\n  if (HAL_IWDG_Init(&hiwdg) != HAL_OK)\n  {\n    Error_Handler();\n  }\n}\n\nstatic void MX_USART2_UART_Init(void)\n{\n  huart2.Instance = USART2;\n  huart2.Init.BaudRate = 115200;\n  huart2.Init.WordLength = UART_WORDLENGTH_8B;\n  if (HAL_UART_Init(&huart2) != HAL_OK)\n  {\n    Error_Handler();\n  }\n}\n\nstatic void MX_GPIO_Init(void)\n{\n  GPIO_InitTypeDef GPIO_InitStruct = {0};\n\n  __HAL_RCC_GPIOA_CLK_ENABLE();\n  __HAL_RCC_GPIOC_CLK_ENABLE();\n\n  GPIO_InitStruct.Pin = LED_Pin;\n  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;\n  HAL_GPIO_Init(LED_GPIO_Port, &GPIO_InitStruct);\n\n  GPIO_InitStruct.Pin = PUMP_Pin;\n  HAL_GPIO_Init(PUMP_GPIO_Port, &GPIO_InitStruct);\n\n  GPIO_InitStruct.Pin = FLOAT_Pin;\n  GPIO_InitStruct.Mode = GPIO_MODE_IT_FALLING;\n  HAL_GPIO_Init(FLOAT_GPIO_Port, &GPIO_InitStruct);\n}\n\nvoid pump_restart(void)\n{\n  tankFull = 0;\n  pumpStartedAt = HAL_GetTick();\n}\n\n/* USER CODE BEGIN 4 */\nvoid HAL_GPIO_EXTI_Callback(uint16_t GPIO_Pin)\n{\n  if (GPIO_Pin == FLOAT_Pin) {\n    tankFull = 1;\n    HAL_Delay(20);\n  }\n}\n\nvoid HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)\n{\n  if (rxByte == 'r') {\n    pump_restart();\n  }\n}\n/* USER CODE END 4 */\n\nvoid Error_Handler(void)\n{\n  /* USER CODE BEGIN Error_Handler_Debug */\n  __disable_irq();\n  while (1)\n  {\n  }\n  /* USER CODE END Error_Handler_Debug */\n}\n",
 "tank/Core/Src/stm32f4xx_it.c": "/* USER CODE BEGIN Header */\n/* Interrupt handlers. */\n/* USER CODE END Header */\n#include \"main.h\"\n\nextern UART_HandleTypeDef huart2;\nstatic const uint8_t floatMsg[] = \"float\\r\\n\";\n\nvoid SysTick_Handler(void)\n{\n  /* USER CODE BEGIN SysTick_IRQn 0 */\n\n  /* USER CODE END SysTick_IRQn 0 */\n  HAL_IncTick();\n  /* USER CODE BEGIN SysTick_IRQn 1 */\n\n  /* USER CODE END SysTick_IRQn 1 */\n}\n\nvoid USART2_IRQHandler(void)\n{\n  /* USER CODE BEGIN USART2_IRQn 0 */\n\n  /* USER CODE END USART2_IRQn 0 */\n  HAL_UART_IRQHandler(&huart2);\n  huart2.ErrorCode = HAL_UART_ERROR_NONE;\n  /* USER CODE BEGIN USART2_IRQn 1 */\n\n  /* USER CODE END USART2_IRQn 1 */\n}\n\nvoid EXTI15_10_IRQHandler(void)\n{\n  /* USER CODE BEGIN EXTI15_10_IRQn 0 */\n\n  /* USER CODE END EXTI15_10_IRQn 0 */\n  HAL_GPIO_EXTI_IRQHandler(FLOAT_Pin);\n  /* USER CODE BEGIN EXTI15_10_IRQn 1 */\n  HAL_UART_Transmit(&huart2, (uint8_t *)floatMsg, sizeof(floatMsg) - 1, 100);\n  /* USER CODE END EXTI15_10_IRQn 1 */\n}\n",
 "tank/tank.ioc": "#MicroXplorer Configuration settings - do not modify\nMcu.Family=STM32F4\nMcu.Name=STM32F411R(C-E)Tx\nProjectManager.ProjectName=tank\nProjectManager.TargetToolchain=STM32CubeIDE\n"
}

CLEAN = {
 "firmware/gate/gate.ino": "// Parking barrier on an Uno: a sensor on pin 2 sees a car, the barrier stays open for 5 minutes.\n#include <Arduino.h>\n#include <util/atomic.h>\n\nconst int SENSOR_PIN = 2;\nconst int EXIT_PIN = 3;\nconst int LED_PIN = 13;\nconst unsigned long OPEN_MS = 5UL * 60 * 1000;\nconst unsigned long CLOSE_MS = 60 * 1000UL;\nconst int SHORT_MS = 30 * 1000;\n#define SAMPLE_MS (16 * 1000)\n\nvolatile bool carWaiting = false;\nvolatile unsigned long carsCounted = 0;\nvolatile byte lastEdge = 0;\nvolatile int ticks = 0;\nvolatile bool secondPassed = false;\nunsigned long gateOpenedAt = 0;\nchar statusLine[32];\nString banner;\n\nvoid logEvent(const char *what)\n{\n    Serial.print(\"event: \");\n    Serial.println(what);\n}\n\nvoid carArrived()\n{\n    carWaiting = true;\n    carsCounted++;\n    lastEdge = 1;\n}\n\nvoid carLeft()\n{\n    lastEdge = 0;\n}\n\nISR(TIMER1_COMPA_vect)\n{\n    ticks++;\n    if (ticks % 1000 == 0)\n        secondPassed = true;\n}\n\nvoid setup()\n{\n    Serial.begin(9600);\n    pinMode(SENSOR_PIN, INPUT_PULLUP);\n    pinMode(EXIT_PIN, INPUT_PULLUP);\n    pinMode(LED_PIN, OUTPUT);\n    carsCounted = 0;\n    ticks = 0;\n    banner.reserve(32);\n    attachInterrupt(digitalPinToInterrupt(SENSOR_PIN), carArrived, FALLING);\n    attachInterrupt(1, carLeft, RISING);\n    unsigned long bootTime = millis();\n    Serial.println(bootTime);\n    Serial.println((long)SHORT_MS * 2);\n}\n\nvoid openGate()\n{\n    digitalWrite(LED_PIN, HIGH);\n    gateOpenedAt = millis();\n}\n\nbool waitForCarToLeave()\n{\n    unsigned long started = millis();\n    while (digitalRead(SENSOR_PIN) == LOW && millis() - started < CLOSE_MS) {\n    }\n    return digitalRead(SENSOR_PIN) == HIGH;\n}\n\nvoid loop()\n{\n    unsigned long cars;\n    int t;\n    if (carWaiting) {\n        carWaiting = false;\n        openGate();\n        if (!waitForCarToLeave())\n            logEvent(\"car still there\");\n    }\n    if (millis() - gateOpenedAt >= OPEN_MS) {\n        digitalWrite(LED_PIN, LOW);\n    }\n    noInterrupts();\n    cars = carsCounted;\n    interrupts();\n    if (cars % 10 == 0 && lastEdge) {\n        Serial.println(\"ten more cars\");\n    }\n    ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {\n        t = ticks;\n    }\n    if (t >= 100 || secondPassed) {\n        secondPassed = false;\n        logEvent(\"timer running\");\n    }\n    snprintf(statusLine, sizeof(statusLine), \"cars: %lu\", cars);\n    Serial.println(statusLine);\n    banner = \"cars\";\n    banner += \" counted\";\n    delay(SAMPLE_MS / 1000);\n}\n",
 "firmware/weather/.gitignore": "arduino_secrets.h\n",
 "firmware/weather/arduino_secrets.h": "// Copy this file, fill in your own values, and keep the copy out of git (it is listed in .gitignore).\n#define SECRET_SSID \"your-network\"\n#define SECRET_PASS \"your-password\"\n#define MQTT_USER \"your-user\"\n#define MQTT_PASS \"your-mqtt-password\"\n",
 "firmware/weather/weather.ino": "// Weather station on an ESP32: a rain gauge on pin 27, readings sent to an MQTT broker every minute.\n#include <WiFi.h>\n#include <PubSubClient.h>\n#include \"arduino_secrets.h\"\n\nconst int RAIN_PIN = 27;\nvolatile uint64_t rainTicks = 0;\nvolatile bool rainFlag = false;\nvolatile uint32_t secondsUp = 0;\nhw_timer_t *timer = NULL;\nportMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;\nunsigned long lastSend = 0;\nchar line[24];\nWiFiClient net;\nPubSubClient mqtt(net);\n\nvoid IRAM_ATTR onRain()\n{\n    portENTER_CRITICAL_ISR(&mux);\n    rainTicks++;\n    portEXIT_CRITICAL_ISR(&mux);\n    rainFlag = true;\n}\n\nvoid IRAM_ATTR onTimer()\n{\n    secondsUp++;\n}\n\nbool connectWifi(unsigned long limitMs)\n{\n    unsigned long started = millis();\n    WiFi.begin(SECRET_SSID, SECRET_PASS);\n    while (WiFi.status() != WL_CONNECTED) {\n        if (millis() - started > limitMs)\n            return false;\n        delay(500);\n        Serial.print(\".\");\n    }\n    return true;\n}\n\nvoid setup()\n{\n    Serial.begin(115200);\n    pinMode(RAIN_PIN, INPUT);\n    attachInterrupt(RAIN_PIN, onRain, RISING);\n    timer = timerBegin(0, 80, true);\n    timerAttachInterrupt(timer, &onTimer, true);\n    timerAlarmWrite(timer, 60 * 1000 * 1000, true);\n    timerAlarmEnable(timer);\n    if (!connectWifi(15000))\n        Serial.println(\"no wifi, logging offline\");\n    mqtt.setServer(\"broker.example.org\", 1883);\n    mqtt.connect(\"weather\", MQTT_USER, MQTT_PASS);\n}\n\nvoid loop()\n{\n    mqtt.loop();\n    if (!rainFlag)\n        return;\n    rainFlag = false;\n    portENTER_CRITICAL(&mux);\n    uint64_t total = rainTicks;\n    portEXIT_CRITICAL(&mux);\n    if (micros() - lastSend >= 60000000UL) {\n        lastSend = micros();\n        snprintf(line, sizeof(line), \"%lu\", (unsigned long)total);\n        mqtt.publish(\"weather/rain\", line);\n    }\n    Serial.println(secondsUp);\n}\n",
 "tank/Core/Inc/main.h": "/* USER CODE BEGIN Header */\n/* Water tank controller - pins and shared prototypes. */\n/* USER CODE END Header */\n#ifndef __MAIN_H\n#define __MAIN_H\n\n#include \"stm32f4xx_hal.h\"\n\nvoid Error_Handler(void);\n\n#define LED_Pin GPIO_PIN_5\n#define LED_GPIO_Port GPIOA\n#define PUMP_Pin GPIO_PIN_0\n#define PUMP_GPIO_Port GPIOB\n#define FLOAT_Pin GPIO_PIN_13\n#define FLOAT_GPIO_Port GPIOC\n\n#endif /* __MAIN_H */\n",
 "tank/Core/Src/link.c": "/* Status packets to the display board over UART2. */\n#include \"main.h\"\n\nextern UART_HandleTypeDef huart2;\nstatic uint8_t packet[4];\n\nvoid link_send_status(uint8_t level, uint8_t pump)\n{\n  packet[0] = 0xA5;\n  packet[1] = level;\n  packet[2] = pump;\n  packet[3] = (uint8_t)(packet[0] ^ level ^ pump);\n  HAL_UART_Transmit_IT(&huart2, packet, sizeof(packet));\n}\n\nvoid link_send_now(uint8_t level)\n{\n  uint8_t small[2];\n  small[0] = 0x5A;\n  small[1] = level;\n  HAL_UART_Transmit(&huart2, small, sizeof(small), 50);\n}\n\nint link_wait_float(void)\n{\n  uint32_t t0 = HAL_GetTick();\n  while (HAL_GPIO_ReadPin(FLOAT_GPIO_Port, FLOAT_Pin) == GPIO_PIN_SET && HAL_GetTick() - t0 < 2000) {\n  }\n  return HAL_GPIO_ReadPin(FLOAT_GPIO_Port, FLOAT_Pin) == GPIO_PIN_RESET;\n}\n",
 "tank/Core/Src/main.c": "/* USER CODE BEGIN Header */\n/* Water tank: a float switch on PC13 stops the pump on PB0; \"r\" on UART2 restarts it. */\n/* USER CODE END Header */\n#include \"main.h\"\n\n/* USER CODE BEGIN Includes */\n#include <string.h>\n/* USER CODE END Includes */\n\nIWDG_HandleTypeDef hiwdg;\nUART_HandleTypeDef huart2;\n\n/* USER CODE BEGIN PV */\nuint8_t rxByte;\nvolatile uint8_t tankFull = 0;\nvolatile uint8_t restartAsked = 0;\nuint32_t pumpStartedAt = 0;\nstatic const uint8_t levelMsg[] = \"level\\r\\n\";\n/* USER CODE END PV */\n\nvoid SystemClock_Config(void);\nstatic void MX_GPIO_Init(void);\nstatic void MX_USART2_UART_Init(void);\nstatic void MX_IWDG_Init(void);\n/* USER CODE BEGIN PFP */\nvoid link_send_status(uint8_t level, uint8_t pump);\nint link_wait_float(void);\nvoid link_send_now(uint8_t level);\nvoid pump_restart(void);\nvoid report_level(void);\n/* USER CODE END PFP */\n\nint main(void)\n{\n  HAL_Init();\n  SystemClock_Config();\n  MX_GPIO_Init();\n  MX_USART2_UART_Init();\n  MX_IWDG_Init();\n  /* USER CODE BEGIN 2 */\n  HAL_UART_Receive_IT(&huart2, &rxByte, 1);\n  pumpStartedAt = HAL_GetTick();\n  link_wait_float();\n  link_send_status(0, 1);\n  link_send_now(0);\n  /* USER CODE END 2 */\n\n  /* USER CODE BEGIN WHILE */\n  while (1)\n  {\n    /* USER CODE END WHILE */\n\n    /* USER CODE BEGIN 3 */\n    HAL_IWDG_Refresh(&hiwdg);\n    if (restartAsked) {\n      restartAsked = 0;\n      pump_restart();\n    }\n    if (tankFull) {\n      HAL_GPIO_WritePin(PUMP_GPIO_Port, PUMP_Pin, GPIO_PIN_RESET);\n      report_level();\n    }\n    if (HAL_GetTick() - pumpStartedAt >= 600000) {\n      HAL_GPIO_WritePin(PUMP_GPIO_Port, PUMP_Pin, GPIO_PIN_RESET);\n    }\n    HAL_GPIO_TogglePin(LED_GPIO_Port, LED_Pin);\n    HAL_Delay(500);\n  }\n  /* USER CODE END 3 */\n}\n\nvoid SystemClock_Config(void)\n{\n  RCC_OscInitTypeDef RCC_OscInitStruct = {0};\n  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSI;\n  RCC_OscInitStruct.HSIState = RCC_HSI_ON;\n  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)\n  {\n    Error_Handler();\n  }\n}\n\nstatic void MX_IWDG_Init(void)\n{\n  hiwdg.Instance = IWDG;\n  hiwdg.Init.Prescaler = IWDG_PRESCALER_32;\n  hiwdg.Init.Reload = 4095;\n  if (HAL_IWDG_Init(&hiwdg) != HAL_OK)\n  {\n    Error_Handler();\n  }\n}\n\nstatic void MX_USART2_UART_Init(void)\n{\n  huart2.Instance = USART2;\n  huart2.Init.BaudRate = 115200;\n  huart2.Init.WordLength = UART_WORDLENGTH_8B;\n  if (HAL_UART_Init(&huart2) != HAL_OK)\n  {\n    Error_Handler();\n  }\n}\n\nstatic void MX_GPIO_Init(void)\n{\n  GPIO_InitTypeDef GPIO_InitStruct = {0};\n\n  __HAL_RCC_GPIOA_CLK_ENABLE();\n  __HAL_RCC_GPIOB_CLK_ENABLE();\n  __HAL_RCC_GPIOC_CLK_ENABLE();\n\n  GPIO_InitStruct.Pin = LED_Pin;\n  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;\n  HAL_GPIO_Init(LED_GPIO_Port, &GPIO_InitStruct);\n\n  GPIO_InitStruct.Pin = PUMP_Pin;\n  HAL_GPIO_Init(PUMP_GPIO_Port, &GPIO_InitStruct);\n\n  GPIO_InitStruct.Pin = FLOAT_Pin;\n  GPIO_InitStruct.Mode = GPIO_MODE_IT_FALLING;\n  HAL_GPIO_Init(FLOAT_GPIO_Port, &GPIO_InitStruct);\n}\n\n/* USER CODE BEGIN 4 */\nvoid pump_restart(void)\n{\n  tankFull = 0;\n  pumpStartedAt = HAL_GetTick();\n}\n\nvoid report_level(void)\n{\n  HAL_UART_Transmit(&huart2, (uint8_t *)levelMsg, sizeof(levelMsg) - 1, 100);\n}\n\nvoid HAL_GPIO_EXTI_Callback(uint16_t GPIO_Pin)\n{\n  if (GPIO_Pin == FLOAT_Pin) {\n    tankFull = 1;\n  }\n}\n\nvoid HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)\n{\n  if (rxByte == 'r') {\n    restartAsked = 1;\n  }\n  HAL_UART_Receive_IT(&huart2, &rxByte, 1);\n}\n/* USER CODE END 4 */\n\nvoid Error_Handler(void)\n{\n  /* USER CODE BEGIN Error_Handler_Debug */\n  __disable_irq();\n  while (1)\n  {\n  }\n  /* USER CODE END Error_Handler_Debug */\n}\n",
 "tank/Core/Src/stm32f4xx_it.c": "/* USER CODE BEGIN Header */\n/* Interrupt handlers. */\n/* USER CODE END Header */\n#include \"main.h\"\n\nextern UART_HandleTypeDef huart2;\n\nvoid SysTick_Handler(void)\n{\n  /* USER CODE BEGIN SysTick_IRQn 0 */\n\n  /* USER CODE END SysTick_IRQn 0 */\n  HAL_IncTick();\n  /* USER CODE BEGIN SysTick_IRQn 1 */\n\n  /* USER CODE END SysTick_IRQn 1 */\n}\n\nvoid USART2_IRQHandler(void)\n{\n  /* USER CODE BEGIN USART2_IRQn 0 */\n\n  /* USER CODE END USART2_IRQn 0 */\n  HAL_UART_IRQHandler(&huart2);\n  /* USER CODE BEGIN USART2_IRQn 1 */\n  huart2.ErrorCode = HAL_UART_ERROR_NONE;\n  /* USER CODE END USART2_IRQn 1 */\n}\n\nvoid EXTI15_10_IRQHandler(void)\n{\n  /* USER CODE BEGIN EXTI15_10_IRQn 0 */\n\n  /* USER CODE END EXTI15_10_IRQn 0 */\n  HAL_GPIO_EXTI_IRQHandler(FLOAT_Pin);\n  /* USER CODE BEGIN EXTI15_10_IRQn 1 */\n\n  /* USER CODE END EXTI15_10_IRQn 1 */\n}\n",
 "tank/tank.ioc": "#MicroXplorer Configuration settings - do not modify\nMcu.Family=STM32F4\nMcu.Name=STM32F411R(C-E)Tx\nProjectManager.ProjectName=tank\nProjectManager.TargetToolchain=STM32CubeIDE\n"
}

TRUTH = [
 [
  "firmware/gate/gate.ino",
  "const unsigned long OPEN_MS = 5 * 60 * 1000;",
  "5 * 60 * 1000 worked out as a 16-bit int on an Uno",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "bool carWaiting = false;",
  "carWaiting is set by the interrupt but is not volatile",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "Serial.println(\"car!\");",
  "Serial.println inside the interrupt",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "logEvent(\"second\");",
  "the timer interrupt calls logEvent(), which prints to Serial",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "delay(1);",
  "delay() inside the timer interrupt",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "attachInterrupt(EXIT_PIN, carLeft, RISING);",
  "a pin number given to attachInterrupt() on an Uno",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "int bootTime = millis();",
  "int bootTime = millis() on an Uno: only 32 seconds",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "while (digitalRead(SENSOR_PIN) == LOW);",
  "waits forever for the sensor pin",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "if (millis() > gateOpenedAt + OPEN_MS) {",
  "millis() > start + time breaks when millis() rolls over",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "if (carsCounted % 10 == 0 && lastEdge) {",
  "4-byte counter read while the interrupt can change it halfway",
  1
 ],
 [
  "firmware/gate/gate.ino",
  "String status = \"cars: \";",
  "String built on every turn of loop() on a 2 KB Uno",
  1
 ],
 [
  "firmware/weather/weather.ino",
  "PubSubClient mqtt(net);",
  "MQTT client whose loop() is never called",
  1
 ],
 [
  "firmware/weather/weather.ino",
  "void onRain()",
  "ESP32 interrupt function without IRAM_ATTR",
  1
 ],
 [
  "firmware/weather/weather.ino",
  "String msg = \"tick\";",
  "String inside the timer interrupt",
  1
 ],
 [
  "firmware/weather/weather.ino",
  "WiFi.begin(ssid, password);",
  "Wi-Fi password written in the sketch",
  1
 ],
 [
  "firmware/weather/weather.ino",
  "while (WiFi.status() != WL_CONNECTED) {",
  "waits for Wi-Fi with no time limit (delay + Serial.print dots)",
  1
 ],
 [
  "firmware/weather/weather.ino",
  "mqtt.connect(\"weather\", \"meet\", \"rain-gauge-77\");",
  "MQTT password written in the sketch",
  1
 ],
 [
  "firmware/weather/weather.ino",
  "while (!rainFlag);",
  "waits forever for the rain flag",
  1
 ],
 [
  "firmware/weather/weather.ino",
  "uint64_t total = rainTicks;",
  "64-bit counter read in two halves on a 32-bit chip",
  1
 ],
 [
  "firmware/weather/weather.ino",
  "if (micros() >= lastSend + 60000000) {",
  "micros() >= start + time breaks when micros() rolls over",
  1
 ],
 [
  "tank/Core/Src/main.c",
  "uint8_t tankFull = 0;",
  "tankFull is set in a HAL callback but is not volatile",
  1
 ],
 [
  "tank/Core/Src/main.c",
  "if (HAL_GetTick() > pumpStartedAt + 600000) {",
  "HAL_GetTick() > start + time breaks after 49 days",
  1
 ],
 [
  "tank/Core/Src/main.c",
  "HAL_GPIO_TogglePin(LED_GPIO_Port, LED_Pin);",
  "main loop code outside USER CODE markers (Generate Code deletes it)",
  1
 ],
 [
  "tank/Core/Src/main.c",
  "if (HAL_IWDG_Init(&hiwdg) != HAL_OK)",
  "watchdog started but never refreshed",
  1
 ],
 [
  "tank/Core/Src/main.c",
  "HAL_GPIO_Init(PUMP_GPIO_Port, &GPIO_InitStruct);",
  "port B used but its clock is never enabled",
  1
 ],
 [
  "tank/Core/Src/main.c",
  "void pump_restart(void)",
  "a function written outside USER CODE markers",
  1
 ],
 [
  "tank/Core/Src/main.c",
  "HAL_Delay(20);",
  "HAL_Delay() inside the EXTI callback",
  1
 ],
 [
  "tank/Core/Src/main.c",
  "void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)",
  "UART receive not started again in its callback",
  1
 ],
 [
  "tank/Core/Src/stm32f4xx_it.c",
  "huart2.ErrorCode = HAL_UART_ERROR_NONE;",
  "a line in a generated interrupt handler outside the markers",
  1
 ],
 [
  "tank/Core/Src/stm32f4xx_it.c",
  "HAL_UART_Transmit(&huart2,",
  "blocking UART send inside an interrupt handler",
  1
 ],
 [
  "tank/Core/Src/link.c",
  "HAL_UART_Transmit_IT(&huart2, packet, sizeof(packet));",
  "a local buffer sent with _IT: gone before the send ends",
  1
 ],
 [
  "tank/Core/Src/link.c",
  "while (HAL_GPIO_ReadPin(FLOAT_GPIO_Port, FLOAT_Pin) == GPIO_PIN_SET);",
  "waits forever for the float switch",
  1
 ]
]


def write(root, files):
    for rel, text in files.items():
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def scan(root):
    subprocess.run([sys.executable, str(HERE / "arachnid.py"), "scan", str(root)], capture_output=True, text=True, errors="replace", timeout=900)
    ents = []
    for ln in (LEDGER.read_text("utf-8", "replace").splitlines() if LEDGER.exists() else []):
        try:
            ents.append(json.loads(ln))
        except ValueError:
            pass
    return ents


def main():
    tmp = Path(tempfile.mkdtemp(prefix="arachnid-brutal-emb-"))
    keep = tmp / "reports-backup"
    if (HERE / "reports").exists():
        shutil.copytree(HERE / "reports", keep)
    try:
        write(tmp / "firmware", FIRMWARE)
        write(tmp / "clean", CLEAN)
        ents = scan(tmp / "firmware")
        caught = 0
        print("HIDDEN BUGS (each must be found on its exact line)")
        for f, needle, what, nth in TRUTH:
            line = [i for i, l in enumerate(FIRMWARE[f].splitlines(), 1) if needle in l][nth - 1]
            hits = [e for e in ents if e["file"].replace(chr(92), "/").endswith(f) and int(e.get("line") or 0) == line]
            caught += bool(hits)
            print("  %-6s %-30s %3d  %s" % ("FOUND" if hits else "MISSED", f, line, what))
        # shorter-code suggestions (slim) are not bug reports: they have their own brutal test (qa_slim_brutal.py)
        noise = [e for e in scan(tmp / "clean") if e.get("tool") != "slim"]
        print("\nCLEAN TWIN (must stay completely quiet)")
        for e in noise:
            print("  FALSE ALARM  [%s] %s:%s %s" % (e["tool"], e["file"], e.get("line"), e["what"][:100]))
        print("  %d finding(s)" % len(noise))
        print("\nBRUTAL EMBEDDED SCORE: %d of %d hidden bugs found, %d false alarm(s) on the clean twin" % (caught, len(TRUTH), len(noise)))
        return 0 if caught == len(TRUTH) and not noise else 1
    finally:
        if keep.exists():
            shutil.rmtree(HERE / "reports", ignore_errors=True)
            shutil.copytree(keep, HERE / "reports", dirs_exist_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
