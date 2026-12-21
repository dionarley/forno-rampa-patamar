# Camada embarcada (C++ / ESP32) — complementar

O controlador principal roda no PC (Python/PySide6) e pode operar **somente com o
simulador** ou com um MCU/controlador externo via **Modbus RTU**. O diretório
`firmware/` contém uma camada embarcada complementar:

```text
firmware/
├── platformio.ini           # esqueleto PlatformIO para ESP32 (pio run / upload)
├── src/main.cpp             # escravo Modbus RTU (0x04/0x06) + MAX31855 + watchdog
└── lib/nucleo/
    ├── perfil.h/.cpp        # interpretador de perfil textual PRF
    ├── executador.h/.cpp    # execução de rampa/patamar/resfriamento (setpoint)
    ├── pid.h/.cpp           # PID com derivada na medição e anti-windup
    └── seguranca.h/.cpp     # supervisão de segurança com latch
```

O núcleo em `lib/nucleo/` é C++ puro (sem Arduino), compila com
`g++ -std=c++17 -Wall -Wextra` e pode ser testado no PC. O `main.cpp` usa Arduino
framework no ESP32 e **não foi compilado neste ambiente** (PlatformIO ausente) —
revise pinos e bibliotecas antes de gravar.

> ⚠️ O firmware **não substitui** o corte físico independente (contator comandado por
> termostato de limite). O SSR pode falhar em curto; o watchdog e o corte por sensor
> só atuam sobre o comando do SSR.

## Comportamento do `src/main.cpp`

- **Modbus RTU** em `Serial2` (RX 16, TX 17, 9600 8N1, slave 1), mesmo protocolo
  descrito em `docs/esquemas.md`:
  - `0x04` endereço 0, 2 registradores → temperatura ×10 (int16) e status
    (0 ok, 1 aberto, 2 curto, 3 fora de faixa);
  - `0x06` endereço 0, valor 0/1 → comanda o SSR (GPIO 26) e ecoa a requisição;
    cada escrita válida alimenta o watchdog.
- **Termopar**: MAX31855 (tipo K) via SPI (CS 5, SCK 18, MISO 19), leitura de 14 bits
  com sinal × 0,25 °C; bits de falha distinguem circuito aberto, curto para GND/VCC.
- **Fail-safe local**:
  - sem escrita Modbus válida por > 2 s → SSR desliga (watchdog);
  - termopar aberto/curto/fora de faixa → SSR desliga imediatamente e o status é
    reportado ao mestre (que entra em `FAULT`).
- O laço principal é simples (`pollModbus` + watchdog a cada ~1 ms); o parsing de
  quadro usa silêncio de linha ≥ 5 ms.

## Núcleo C++ (`lib/nucleo`)

- `perfil`: interpreta o formato textual **PRF**; `executador` calcula o setpoint a
  cada passo (`atualizar(temp_c, dt_s)`) e informa `aquecimentoPermitido()` e
  `checarDesvioSetpoint()`; `pid` é um PID com derivada na medição filtrada
  (`τ = 8 s`) e anti-windup condicional; `seguranca` trava em falha de sensor,
  sobretemperatura (absoluta ou `max_c` do perfil) e desvio sustentado acima do
  setpoint, exigindo `reiniciar()` explícito.
- Compilação verificada neste repositório:

  ```bash
  g++ -std=c++17 -Wall -Wextra -c firmware/lib/nucleo/perfil.cpp -o /tmp/perfil.o
  g++ -std=c++17 -Wall -Wextra -c firmware/lib/nucleo/executador.cpp -o /tmp/executador.o
  g++ -std=c++17 -Wall -Wextra -c firmware/lib/nucleo/pid.cpp -o /tmp/pid.o
  g++ -std=c++17 -Wall -Wextra -c firmware/lib/nucleo/seguranca.cpp -o /tmp/seguranca.o
  ```

### Formato de perfil PRF

Texto UTF-8, uma instrução por linha, `#` inicia comentário, campos separados por
espaço:

```text
nome: Normalizacao 4140
descricao: 300 C/h ate 870 C, patamar 45 min, resfriamento natural
max_c: 1000
rampa 870 5.0          # alvo_c taxa_c_min
patamar 870 45 3.0     # temperatura_c tempo_min [tolerancia_c]
resfriamento 100       # resfriamento [ate_c] (sem "ate_c" = resfriamento natural)
```

Chaves aceitas antes dos segmentos: `nome` (obrigatório), `descricao`, `max_c`.
Cada segmento tem alvo entre 0 e 1400 °C; `max_c` limita todos os alvos. O arquivo
deve conter ao menos um segmento. O interpretador retorna mensagem de erro com o
número da linha em caso de falha.

## Integração com o PC

1. Grave o firmware no ESP32 (`pio run -t upload`), conecte o MAX31855 ao termopar e
   o GPIO 26 à entrada do SSR (via driver adequado; respeite isolação e distâncias).
2. Na aplicação PySide6 escolha **Serial Modbus RTU**, informe a porta (ex.:
   `/dev/ttyUSB0`), baud 9600 e slave 1; clique **Conectar**.
3. O backend serial valida CRC, eco e timeout; qualquer anomalia vira `COMM_LOSS` →
   `FAULT` no PC, e o watchdog do ESP32 desliga o SSR em ≤ 2 s se o PC parar de
   comandar.
