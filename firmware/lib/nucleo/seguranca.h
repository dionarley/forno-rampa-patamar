#pragma once

namespace forno {

enum class FalhaSeguranca { Nenhuma, Sensor, SobreTemperatura, DesvioSetpoint };

struct ConfigSeguranca {
    float temp_max_abs_c = 1200.0f;
    float desvio_sp_max_c = 25.0f;
    float tempo_desvio_s = 10.0f;
    float temp_min_valida_c = -50.0f;
};

// Supervisao de seguranca com falhas travadas (latch). Depois de uma falha,
// avaliar() retorna false ate reiniciar() ser chamado explicitamente.
class Seguranca {
public:
    void configurar(const ConfigSeguranca& cfg) { cfg_ = cfg; }
    void reiniciar();

    bool avaliar(float temp_c, bool sensor_ok, bool em_execucao, float setpoint_c,
                 bool checar_desvio, float max_perfil_c, float dt_s);

    bool emFalha() const { return falha_ != FalhaSeguranca::Nenhuma; }
    FalhaSeguranca falha() const { return falha_; }
    static const char* mensagem(FalhaSeguranca f);

private:
    ConfigSeguranca cfg_{};
    FalhaSeguranca falha_ = FalhaSeguranca::Nenhuma;
    float tempo_desvio_s_ = 0.0f;
};

}  // namespace forno
