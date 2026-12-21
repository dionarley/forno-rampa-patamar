#include "executador.h"

#include <algorithm>
#include <cmath>

namespace forno {

bool ExecutadorPerfil::iniciar(const Perfil& perfil, float temp_atual_c, std::string& erro) {
    if (perfil.segmentos.empty()) {
        erro = "perfil sem segmentos";
        return false;
    }
    if (!std::isfinite(temp_atual_c)) {
        erro = "temperatura atual invalida";
        return false;
    }
    perfil_ = perfil;
    estado_ = EstadoPerfil::Executando;
    indice_ = 0;
    tempo_patamar_min_ = 0.0f;
    setpoint_ = temp_atual_c;
    aquecimento_ = false;
    checar_desvio_ = false;
    aplicarSegmento(temp_atual_c);
    return true;
}

void ExecutadorPerfil::cancelar() {
    estado_ = EstadoPerfil::Parado;
    aquecimento_ = false;
    checar_desvio_ = false;
    tempo_patamar_min_ = 0.0f;
    indice_ = 0;
}

const Segmento* ExecutadorPerfil::segmentoAtual() const {
    if (estado_ != EstadoPerfil::Executando || indice_ >= perfil_.segmentos.size()) return nullptr;
    return &perfil_.segmentos[indice_];
}

float ExecutadorPerfil::tempoPatamarAlvoMin() const {
    const Segmento* s = segmentoAtual();
    if (s && s->tipo == TipoSegmento::Patamar) return s->tempo_min;
    return 0.0f;
}

void ExecutadorPerfil::aplicarSegmento(float temp_c) {
    const Segmento& s = perfil_.segmentos[indice_];
    switch (s.tipo) {
        case TipoSegmento::Rampa:
            setpoint_ = temp_c;
            aquecimento_ = true;
            // Rampa de aquecimento: monitora sobretemperatura em relacao ao SP.
            // Rampa de resfriamento (alvo abaixo da temperatura atual): nao monitora.
            checar_desvio_ = (s.alvo_c >= temp_c);
            break;
        case TipoSegmento::Patamar:
            setpoint_ = s.alvo_c;
            aquecimento_ = true;
            checar_desvio_ = true;
            break;
        case TipoSegmento::Resfriamento:
            setpoint_ = s.tem_limite ? s.alvo_c : temp_c;
            aquecimento_ = false;
            checar_desvio_ = false;
            break;
    }
}

void ExecutadorPerfil::avancarSegmento(float temp_c) {
    ++indice_;
    tempo_patamar_min_ = 0.0f;
    if (indice_ >= perfil_.segmentos.size()) {
        estado_ = EstadoPerfil::Concluido;
        aquecimento_ = false;
        checar_desvio_ = false;
        return;
    }
    aplicarSegmento(temp_c);
}

void ExecutadorPerfil::atualizar(float temp_c, float dt_s) {
    if (estado_ != EstadoPerfil::Executando) return;
    if (dt_s <= 0.0f) return;
    if (indice_ >= perfil_.segmentos.size()) {
        estado_ = EstadoPerfil::Concluido;
        aquecimento_ = false;
        checar_desvio_ = false;
        return;
    }

    const Segmento& s = perfil_.segmentos[indice_];

    switch (s.tipo) {
        case TipoSegmento::Rampa: {
            float passo = s.taxa_c_min * (dt_s / 60.0f);
            if (setpoint_ < s.alvo_c) {
                setpoint_ = std::min(s.alvo_c, setpoint_ + passo);
            } else if (setpoint_ > s.alvo_c) {
                setpoint_ = std::max(s.alvo_c, setpoint_ - passo);
            }
            if (std::fabs(setpoint_ - s.alvo_c) <= 1e-3f &&
                std::fabs(temp_c - s.alvo_c) <= s.tolerancia_c) {
                avancarSegmento(temp_c);
            }
            break;
        }
        case TipoSegmento::Patamar: {
            setpoint_ = s.alvo_c;
            if (std::fabs(temp_c - s.alvo_c) <= s.tolerancia_c) {
                tempo_patamar_min_ += dt_s / 60.0f;
                if (tempo_patamar_min_ >= s.tempo_min) {
                    avancarSegmento(temp_c);
                }
            }
            break;
        }
        case TipoSegmento::Resfriamento: {
            aquecimento_ = false;
            checar_desvio_ = false;
            if (!s.tem_limite) {
                avancarSegmento(temp_c);
            } else {
                setpoint_ = s.alvo_c;
                if (temp_c <= s.alvo_c + s.tolerancia_c) {
                    avancarSegmento(temp_c);
                }
            }
            break;
        }
    }
}

}  // namespace forno
