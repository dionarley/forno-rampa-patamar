#include "pid.h"

#include <algorithm>
#include <cmath>

namespace forno {

void ControladorPID::reiniciar(float temp_inicial_c) {
    integral_ = 0.0f;
    temp_anterior_ = temp_inicial_c;
    deriv_filtrada_ = 0.0f;
    primeiro_ = true;
    saida_ = 0.0f;
}

float ControladorPID::atualizar(float setpoint_c, float temp_c, float dt_s) {
    if (dt_s <= 0.0f || !std::isfinite(setpoint_c) || !std::isfinite(temp_c)) {
        return saida_;
    }

    if (!primeiro_) {
        float taxa = (temp_c - temp_anterior_) / dt_s;
        float alpha = dt_s / (TAU_DERIVADA_S + dt_s);
        deriv_filtrada_ += alpha * (taxa - deriv_filtrada_);
    }
    primeiro_ = false;
    temp_anterior_ = temp_c;

    float erro = setpoint_c - temp_c;
    float p = ganhos_.kp * erro;
    float d = -ganhos_.kd * deriv_filtrada_;
    float integral_proposta = integral_ + ganhos_.ki * erro * dt_s;
    float bruta = p + integral_proposta + d;
    float limitada = std::clamp(bruta, 0.0f, 100.0f);

    bool saturando_alto = bruta > 100.0f && erro > 0.0f;
    bool saturando_baixo = bruta < 0.0f && erro < 0.0f;
    if (!saturando_alto && !saturando_baixo) {
        integral_ = std::clamp(integral_proposta, 0.0f, 100.0f);
    }

    saida_ = std::clamp(p + integral_ + d, 0.0f, 100.0f);
    (void)limitada;
    return saida_;
}

}  // namespace forno
