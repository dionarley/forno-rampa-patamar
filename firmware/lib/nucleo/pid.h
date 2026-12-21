#pragma once

namespace forno {

struct GanhosPID {
    float kp = 1.5f;    // % / C
    float ki = 0.010f;  // % / (C * s)
    float kd = 60.0f;   // % * s / C
};

// PID com derivada na medicao (filtrada), saida limitada em 0..100 % e
// anti-windup condicional. O integrador e limitado em 0..100 %.
class ControladorPID {
public:
    void configurar(const GanhosPID& ganhos) { ganhos_ = ganhos; }
    const GanhosPID& ganhos() const { return ganhos_; }

    void reiniciar(float temp_inicial_c);
    float atualizar(float setpoint_c, float temp_c, float dt_s);

    float saida() const { return saida_; }
    float integral() const { return integral_; }

private:
    static constexpr float TAU_DERIVADA_S = 8.0f;
    GanhosPID ganhos_{};
    float integral_ = 0.0f;
    float temp_anterior_ = 0.0f;
    float deriv_filtrada_ = 0.0f;  // C/s
    bool primeiro_ = true;
    float saida_ = 0.0f;
};

}  // namespace forno
