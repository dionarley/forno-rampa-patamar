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

- **Modbus RTU** em `Serial2` (RX 16, TX 17, 9600 8N1, slave 1), protocolo
  `esp32-modbus-1.1` descrito em `docs/esquemas.md` e usado pelo perfil
  `forno_app/io/profiles/esp32_modbus.json`:
  - `0x04` endereço 0 quantidade 1 → temperatura ×10 (int16, °C);
  - `0x04` endereço 1 quantidade 1 → status do sensor (0 ok, 1 aberto, 2 curto,
    3 fora de faixa); quantidade 2 a partir de 0 mantém compatibilidade legada;
  - `0x06` endereço 0, valor 0/1 → SSR ligado/desligado (compatibilidade legada);
  - `0x06` endereço 1, valor 0..31 → **sinalizadores físicos** (máscara de bits:
    bit 0 LED vermelho, bit 1 LED laranja, bit 2 LED verde, bit 3 baliza, bit 4
    buzzer), com watchdog;
  - `0x06` endereço 2, valor 0..1000 → duty do SSR em pontos por mil (0–100 %),
    proporção de tempo em janela fixa de 1 s; cada escrita válida ecoa a requisição e
    alimenta o watchdog.
- **Termopar**: MAX31855 (tipo K) via SPI (CS 5, SCK 18, MISO 19), leitura de 14 bits
  com sinal × 0,25 °C; bits de falha distinguem circuito aberto, curto para GND/VCC.
  **Limitação de exatidão**: resolução de 0,25 °C não é precisão. O datasheet do
  MAX31855 indica exatidão de ±2 °C para o termopar tipo K entre -200 e +700 °C,
  antes de somar a tolerância do próprio termopar e as demais incertezas da
  instalação. Em bancada/prototipagem, trate-o como canal de tendência, **não**
  como instrumento de processo. Para solubilização ou envelhecimento de alumínio,
  uma tolerância de 0,5% (~±2,7 °C em 540 °C) já é insuficiente: use transmissor/
  indicador externo calibrado e rastreável, com exatidão melhor que a banda do
  processo e, quando aplicável **AMS 2750H/2770R**, qualifique a cadeia por
  **SAT/TUS**. O firmware pode continuar lendo o MAX31855 apenas como canal
  auxiliar/de tendência; o corte físico de segurança continua independente.
- **Saídas físicas de sinalização** (todas via transistor/relé e resistor limitador;
  nunca alimentar carga direta pelo GPIO): LED verde **25**, LED laranja **33**, LED
  vermelho **32**, baliza/torre **27**, buzzer/sirene **14**; SSR **26**. A baliza
  física é comandada em conjunto com o LED correspondente e os três LEDs espelham a
  prioridade (verde=conclusão, laranja=aviso, vermelho=falha). O buzzer é acionado
  pelo mestre; a lógica de padrões de pulso e o silenciamento ficam no PC/worker (ou
  no firmware JSON que implemente o comando `signal`).
- **Fail-safe local**:
  - sem escrita Modbus válida por > 2 s → SSR desliga e o firmware acende **LED
    vermelho + baliza** localmente (watchdog), silenciando o buzzer, até receber nova
    escrita válida com sensor OK;
  - termopar aberto/curto/fora de faixa → SSR desliga imediatamente, LED vermelho +
    baliza acesos e o status é reportado ao mestre (que entra em `FAULT`).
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
   Conecte também os LEDs (GPIOs 25/33/32), a baliza (GPIO 27) e o buzzer (GPIO 14)
   pelos drivers/transistores adequados — a baliza e os LEDs não substituem o corte
   físico independente.
2. Na aplicação PySide6, na família **Microcontrolador (MCU)**, escolha o perfil
   **ESP32 — firmware Modbus RTU** (`esp32_modbus`) ou **Serial Modbus RTU** legado,
   informe a porta (ex.: `/dev/ttyUSB0`), baud 9600 e slave 1; clique **Conectar**.
   Use **Teste de beep e sinalizadores físicos...** (ou
   `python -m forno_app.io.signal_bench --profile esp32_modbus --scale 0.2`) para
   conferir LEDs, baliza e buzzer antes de qualquer ciclo com carga.
3. O driver/backend valida CRC, eco e timeout; qualquer anomalia vira `COMM_LOSS` →
   `FAULT` no PC, e o watchdog do ESP32 desliga o SSR e acende LED vermelho + baliza
   em ≤ 2 s se o PC parar de comandar.

> ⚠️ **Limitação**: LEDs, baliza e buzzer são sinalização complementar não
> certificada; não substituem sirene/baliza certificados, avaliação NR-12 nem o corte
> físico independente (contator + termostato de limite). O firmware não foi compilado
> neste ambiente (PlatformIO ausente); revise pinos, níveis elétricos e bibliotecas
> antes de gravar.
