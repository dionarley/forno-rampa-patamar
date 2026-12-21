// Firmware complementar ESP32 — escravo Modbus RTU para o controlador de forno.
//
// Protocolo implementado (ver docs/esquemas.md):
//   Funcao 0x04, endereco 0x0000, quantidade 2:
//     registro 0 = temperatura x10 (int16, C)
//     registro 1 = status do sensor (0 ok, 1 aberto, 2 curto, 3 fora de faixa)
//   Funcao 0x06, endereco 0x0000:
//     valor 0/1 = SSR desligado/ligado; tambem serve de "chute" do watchdog.
//
// Seguranca local (fail-safe), independente do PC:
//   - se nao houver escrita Modbus valida por > WATCHDOG_MS, SSR e desligado;
//   - se o termopar falhar (aberto/curto) ou a leitura ficar fora da faixa, SSR
//     e desligado imediatamente (o status ainda e reportado ao mestre).
//
// Hardware assumido:
//   - MAX31855 (termopar tipo K) via SPI: SCK=18, MISO=19, CS=5 (VSPI);
//   - SSR zero-crossing comandado por GPIO 26 (ativo em nivel alto);
//   - Modbus RTU em Serial2: RX=16, TX=17, 9600 8N1, slave id 1.
//
// ATENCAO: o SSR pode falhar em curto. Este firmware NAO substitui o corte
// fisico independente (contator comandado por termostato de limite).

#include <Arduino.h>
#include <SPI.h>

#include <cmath>
#include <cstdint>

namespace {

constexpr uint8_t SLAVE_ID = 1;
constexpr int PIN_SSR = 26;
constexpr int PIN_MAX31855_CS = 5;
constexpr int PIN_MODBUS_RX = 16;
constexpr int PIN_MODBUS_TX = 17;

constexpr uint32_t WATCHDOG_MS = 2000;
constexpr size_t MAX_FRAME = 32;

constexpr int16_t TEMP_RAW_INVALID = -32768;

HardwareSerial ModbusSerial(2);

uint32_t g_last_write_ms = 0;
bool g_ssr_on = false;
int16_t g_temp_raw = TEMP_RAW_INVALID;
uint16_t g_sensor_status = 3;
uint8_t g_rx_buf[MAX_FRAME];
size_t g_rx_len = 0;
uint32_t g_last_rx_ms = 0;

uint16_t modbusCrc16(const uint8_t* data, size_t len) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < len; ++i) {
    crc ^= data[i];
    for (int b = 0; b < 8; ++b) {
      if (crc & 0x0001) {
        crc = (crc >> 1) ^ 0xA001;
      } else {
        crc >>= 1;
      }
    }
  }
  return crc;
}

void ssrSet(bool on) {
  g_ssr_on = on;
  digitalWrite(PIN_SSR, on ? HIGH : LOW);
}

// Le o MAX31855 (32 bits). Retorna status 0=ok, 1=aberto, 2=curto, 3=fora de faixa.
uint16_t readThermocouple(int16_t& raw_out) {
  SPI.beginTransaction(SPISettings(1000000, MSBFIRST, SPI_MODE0));
  digitalWrite(PIN_MAX31855_CS, LOW);
  uint8_t b[4];
  for (int i = 0; i < 4; ++i) {
    b[i] = static_cast<uint8_t>(SPI.transfer(0));
  }
  digitalWrite(PIN_MAX31855_CS, HIGH);
  SPI.endTransaction();

  uint32_t v = (static_cast<uint32_t>(b[0]) << 24) | (static_cast<uint32_t>(b[1]) << 16) |
               (static_cast<uint32_t>(b[2]) << 8) | static_cast<uint32_t>(b[3]);
  raw_out = TEMP_RAW_INVALID;

  if (v & 0x00010000UL) {  // bit de falha
    if (v & 0x00000001UL) return 1;  // circuito aberto
    if (v & 0x00000006UL) return 2;  // curto para GND/VCC
    return 3;
  }
  // Temperatura: 14 bits com sinal, 0,25 C/LSB, nos bits 31..18.
  int16_t raw = static_cast<int16_t>(static_cast<int32_t>(v) >> 18);
  float temp_c = raw * 0.25f;
  if (!std::isfinite(temp_c) || temp_c < -10.0f || temp_c > 1250.0f) {
    return 3;
  }
  long scaled = lroundf(temp_c * 10.0f);
  if (scaled <= -32768 || scaled > 32767) return 3;
  raw_out = static_cast<int16_t>(scaled);
  return 0;
}

void refreshSensor() {
  g_sensor_status = readThermocouple(g_temp_raw);
  if (g_sensor_status != 0) {
    g_temp_raw = TEMP_RAW_INVALID;
    ssrSet(false);  // falha de sensor: corta o SSR localmente (fail-safe)
  }
}

void sendFrame(const uint8_t* payload, size_t len) {
  uint16_t crc = modbusCrc16(payload, len);
  ModbusSerial.write(payload, len);
  ModbusSerial.write(static_cast<uint8_t>(crc & 0xFF));
  ModbusSerial.write(static_cast<uint8_t>((crc >> 8) & 0xFF));
  ModbusSerial.flush();
}

void sendException(uint8_t function, uint8_t code) {
  uint8_t frame[3] = {SLAVE_ID, static_cast<uint8_t>(function | 0x80), code};
  sendFrame(frame, sizeof(frame));
}

void handleReadInputRegisters(const uint8_t* req) {
  uint16_t addr = (static_cast<uint16_t>(req[2]) << 8) | req[3];
  uint16_t count = (static_cast<uint16_t>(req[4]) << 8) | req[5];
  if (addr != 0x0000 || count != 0x0002) {
    sendException(0x04, 0x02);  // endereco ilegal
    return;
  }
  refreshSensor();
  uint8_t resp[9];
  resp[0] = SLAVE_ID;
  resp[1] = 0x04;
  resp[2] = 4;
  resp[3] = static_cast<uint8_t>((static_cast<uint16_t>(g_temp_raw) >> 8) & 0xFF);
  resp[4] = static_cast<uint8_t>(static_cast<uint16_t>(g_temp_raw) & 0xFF);
  resp[5] = 0;
  resp[6] = static_cast<uint8_t>(g_sensor_status & 0xFF);
  sendFrame(resp, sizeof(resp));
}

void handleWriteSingleRegister(const uint8_t* req) {
  uint16_t addr = (static_cast<uint16_t>(req[2]) << 8) | req[3];
  uint16_t value = (static_cast<uint16_t>(req[4]) << 8) | req[5];
  if (addr != 0x0000 || (value != 0 && value != 1)) {
    sendException(0x06, 0x03);  // valor ilegal
    return;
  }
  g_last_write_ms = millis();
  refreshSensor();
  if (g_sensor_status == 0) {
    ssrSet(value == 1);
  } else {
    ssrSet(false);
  }
  // Eco exato da requisicao: 6 bytes de payload + CRC recalculado = 8 bytes.
  sendFrame(req, 6);
}

void handleFrame(const uint8_t* frame, size_t len) {
  if (len < 4 || frame[0] != SLAVE_ID) return;
  uint16_t crc_rx = static_cast<uint16_t>(frame[len - 2]) |
                    (static_cast<uint16_t>(frame[len - 1]) << 8);
  if (modbusCrc16(frame, len - 2) != crc_rx) return;

  if (frame[1] == 0x04 && len == 8) {
    handleReadInputRegisters(frame);
  } else if (frame[1] == 0x06 && len == 8) {
    handleWriteSingleRegister(frame);
  } else {
    sendException(frame[1], 0x01);  // funcao ilegal
  }
}

void pollModbus() {
  while (ModbusSerial.available() > 0) {
    int c = ModbusSerial.read();
    if (c < 0) break;
    if (g_rx_len < MAX_FRAME) {
      g_rx_buf[g_rx_len++] = static_cast<uint8_t>(c);
    } else {
      g_rx_len = 0;  // frame grande demais: descarta
    }
    g_last_rx_ms = millis();
  }
  // Fim de frame por silencio de linha (3,5 caracteres a 9600 bps ~ 4 ms).
  if (g_rx_len > 0 && (millis() - g_last_rx_ms) >= 5) {
    handleFrame(g_rx_buf, g_rx_len);
    g_rx_len = 0;
  }
}

}  // namespace

void setup() {
  pinMode(PIN_SSR, OUTPUT);
  ssrSet(false);

  pinMode(PIN_MAX31855_CS, OUTPUT);
  digitalWrite(PIN_MAX31855_CS, HIGH);
  SPI.begin();

  ModbusSerial.begin(9600, SERIAL_8N1, PIN_MODBUS_RX, PIN_MODBUS_TX);
  g_last_write_ms = millis();
}

void loop() {
  pollModbus();

  // Watchdog: sem escrita Modbus valida por > WATCHDOG_MS -> SSR desligado.
  if (g_ssr_on && (millis() - g_last_write_ms) > WATCHDOG_MS) {
    ssrSet(false);
  }
  delay(1);
}
