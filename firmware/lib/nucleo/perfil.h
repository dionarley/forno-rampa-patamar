#pragma once

#include <cstddef>
#include <string>
#include <vector>

namespace forno {

enum class TipoSegmento { Rampa, Patamar, Resfriamento };

struct Segmento {
    TipoSegmento tipo = TipoSegmento::Rampa;
    float alvo_c = 0.0f;        // Rampa: temperatura alvo; Patamar: temperatura de patamar
    float taxa_c_min = 0.0f;    // Rampa: taxa em C/min (> 0)
    float tempo_min = 0.0f;     // Patamar: duracao em minutos (> 0)
    float tolerancia_c = 2.0f;  // Banda de tolerancia (Patamar / fim de Rampa / fim de Resfriamento)
    bool tem_limite = false;    // Resfriamento: true se ha temperatura final "resfriamento <ate_c>"
};

struct Perfil {
    std::string nome;
    std::string descricao;
    float max_c = 1200.0f;
    std::vector<Segmento> segmentos;
};

// Interpreta o formato textual PRF (ver docs/perfis-tratamento-termico.md).
// Retorna true em caso de sucesso; em erro preenche "erro" com mensagem legivel.
bool interpretarPerfil(const std::string& texto, Perfil& saida, std::string& erro);

}  // namespace forno
