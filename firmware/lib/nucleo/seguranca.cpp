#include "seguranca.h"

#include <cmath>

namespace forno {

void Seguranca::reiniciar() {
    falha_ = FalhaSeguranca::Nenhuma;
    tempo_desvio_s_ = 0.0f;
}

const char* Seguranca::mensagem(FalhaSeguranca f) {
    switch (f) {
        case FalhaSeguranca::Nenhuma:
            return "ok";
        case FalhaSeguranca::Sensor:
            return "falha no termopar (circuito aberto/curto)";
        case FalhaSeguranca::SobreTemperatura:
            return "sobretemperatura (limite absoluto ou do perfil)";
        case FalhaSeguranca::DesvioSetpoint:
            return "temperatura acima do setpoint alem do limite";
    }
    return "falha desconhecida";
}

bool Seguranca::avaliar(float temp_c, bool sensor_ok, bool em_execucao, float setpoint_c,
                        bool checar_desvio, float max_perfil_c, float dt_s) {
    if (falha_ != FalhaSeguranca::Nenhuma) return false;

    if (!sensor_ok) {
        falha_ = FalhaSeguranca::Sensor;
        return false;
    }
    if (!std::isfinite(temp_c) || temp_c < cfg_.temp_min_valida_c ||
        temp_c > cfg_.temp_max_abs_c) {
        falha_ = FalhaSeguranca::SobreTemperatura;
        return false;
    }
    if (em_execucao && max_perfil_c > 0.0f && temp_c > max_perfil_c) {
        falha_ = FalhaSeguranca::SobreTemperatura;
        return false;
    }

    if (em_execucao && checar_desvio) {
        if (temp_c > setpoint_c + cfg_.desvio_sp_max_c) {
            tempo_desvio_s_ += (dt_s > 0.0f ? dt_s : 0.0f);
            if (tempo_desvio_s_ >= cfg_.tempo_desvio_s) {
                falha_ = FalhaSeguranca::DesvioSetpoint;
                return false;
            }
        } else {
            tempo_desvio_s_ = 0.0f;
        }
    } else {
        tempo_desvio_s_ = 0.0f;
    }

    return true;
}

}  // namespace forno
