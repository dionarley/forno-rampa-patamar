#pragma once

#include <cstddef>
#include <string>

#include "perfil.h"

namespace forno {

enum class EstadoPerfil { Parado, Executando, Concluido };

// Executa a trajetoria de temperatura (setpoint) de um Perfil.
// Nao aciona hardware: apenas calcula setpoint e permissoes a cada passo.
class ExecutadorPerfil {
public:
    bool iniciar(const Perfil& perfil, float temp_atual_c, std::string& erro);
    void cancelar();
    void atualizar(float temp_c, float dt_s);

    EstadoPerfil estado() const { return estado_; }
    size_t indiceSegmento() const { return indice_; }
    const Segmento* segmentoAtual() const;
    const Perfil& perfil() const { return perfil_; }

    float setpoint() const { return setpoint_; }
    bool aquecimentoPermitido() const { return aquecimento_; }
    bool checarDesvioSetpoint() const { return checar_desvio_; }
    float tempoPatamarMin() const { return tempo_patamar_min_; }
    float tempoPatamarAlvoMin() const;

private:
    void aplicarSegmento(float temp_c);
    void avancarSegmento(float temp_c);

    Perfil perfil_;
    EstadoPerfil estado_ = EstadoPerfil::Parado;
    size_t indice_ = 0;
    float setpoint_ = 0.0f;
    float tempo_patamar_min_ = 0.0f;
    bool aquecimento_ = false;
    bool checar_desvio_ = false;
};

}  // namespace forno
