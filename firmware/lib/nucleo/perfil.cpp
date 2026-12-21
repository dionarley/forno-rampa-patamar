#include "perfil.h"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <sstream>

namespace forno {
namespace {

std::string aparar(const std::string& s) {
    size_t ini = 0;
    while (ini < s.size() && std::isspace(static_cast<unsigned char>(s[ini]))) ++ini;
    size_t fim = s.size();
    while (fim > ini && std::isspace(static_cast<unsigned char>(s[fim - 1]))) --fim;
    return s.substr(ini, fim - ini);
}

std::string minusculas(std::string s) {
    for (char& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

bool paraFloat(const std::string& s, float& valor) {
    if (s.empty()) return false;
    try {
        size_t pos = 0;
        float v = std::stof(s, &pos);
        while (pos < s.size() && std::isspace(static_cast<unsigned char>(s[pos]))) ++pos;
        if (pos != s.size() || !std::isfinite(v)) return false;
        valor = v;
        return true;
    } catch (...) {
        return false;
    }
}

std::vector<std::string> dividir(const std::string& linha) {
    std::istringstream ss(linha);
    std::vector<std::string> partes;
    std::string p;
    while (ss >> p) partes.push_back(p);
    return partes;
}

}  // namespace

bool interpretarPerfil(const std::string& texto, Perfil& saida, std::string& erro) {
    Perfil perfil;
    std::istringstream fluxo(texto);
    std::string linha;
    int numero_linha = 0;

    while (std::getline(fluxo, linha)) {
        ++numero_linha;
        if (!linha.empty() && linha.back() == '\r') linha.pop_back();
        linha = aparar(linha);
        if (linha.empty() || linha[0] == '#') continue;

        auto sep = linha.find(':');
        if (sep != std::string::npos) {
            std::string chave = minusculas(aparar(linha.substr(0, sep)));
            std::string valor = aparar(linha.substr(sep + 1));
            if (chave == "nome") {
                perfil.nome = valor;
            } else if (chave == "descricao") {
                perfil.descricao = valor;
            } else if (chave == "max_c") {
                float v = 0.0f;
                if (!paraFloat(valor, v) || v <= 0.0f) {
                    erro = "linha " + std::to_string(numero_linha) + ": max_c invalido";
                    return false;
                }
                perfil.max_c = v;
            } else {
                erro = "linha " + std::to_string(numero_linha) + ": chave desconhecida '" + chave + "'";
                return false;
            }
            continue;
        }

        auto partes = dividir(linha);
        std::string comando = minusculas(partes[0]);

        if (comando == "rampa") {
            if (partes.size() != 3) {
                erro = "linha " + std::to_string(numero_linha) + ": use 'rampa <alvo_c> <taxa_c_min>'";
                return false;
            }
            Segmento s;
            s.tipo = TipoSegmento::Rampa;
            if (!paraFloat(partes[1], s.alvo_c) || !paraFloat(partes[2], s.taxa_c_min)) {
                erro = "linha " + std::to_string(numero_linha) + ": numero invalido em rampa";
                return false;
            }
            if (s.taxa_c_min <= 0.0f) {
                erro = "linha " + std::to_string(numero_linha) + ": taxa da rampa deve ser > 0";
                return false;
            }
            if (s.alvo_c < 0.0f || s.alvo_c > 1400.0f) {
                erro = "linha " + std::to_string(numero_linha) + ": alvo da rampa fora da faixa 0..1400 C";
                return false;
            }
            perfil.segmentos.push_back(s);
        } else if (comando == "patamar") {
            if (partes.size() != 3 && partes.size() != 4) {
                erro = "linha " + std::to_string(numero_linha) +
                       ": use 'patamar <temperatura_c> <tempo_min> [tolerancia_c]'";
                return false;
            }
            Segmento s;
            s.tipo = TipoSegmento::Patamar;
            if (!paraFloat(partes[1], s.alvo_c) || !paraFloat(partes[2], s.tempo_min)) {
                erro = "linha " + std::to_string(numero_linha) + ": numero invalido em patamar";
                return false;
            }
            if (partes.size() == 4) {
                if (!paraFloat(partes[3], s.tolerancia_c)) {
                    erro = "linha " + std::to_string(numero_linha) + ": tolerancia invalida";
                    return false;
                }
            }
            if (s.alvo_c < 0.0f || s.alvo_c > 1400.0f) {
                erro = "linha " + std::to_string(numero_linha) + ": temperatura de patamar fora da faixa";
                return false;
            }
            if (s.tempo_min <= 0.0f) {
                erro = "linha " + std::to_string(numero_linha) + ": tempo de patamar deve ser > 0";
                return false;
            }
            if (s.tolerancia_c <= 0.0f) {
                erro = "linha " + std::to_string(numero_linha) + ": tolerancia deve ser > 0";
                return false;
            }
            perfil.segmentos.push_back(s);
        } else if (comando == "resfriamento") {
            if (partes.size() > 2) {
                erro = "linha " + std::to_string(numero_linha) + ": use 'resfriamento [ate_c]'";
                return false;
            }
            Segmento s;
            s.tipo = TipoSegmento::Resfriamento;
            if (partes.size() == 2) {
                if (!paraFloat(partes[1], s.alvo_c) || s.alvo_c < 0.0f || s.alvo_c > 1400.0f) {
                    erro = "linha " + std::to_string(numero_linha) + ": temperatura final de resfriamento invalida";
                    return false;
                }
                s.tem_limite = true;
            }
            perfil.segmentos.push_back(s);
        } else {
            erro = "linha " + std::to_string(numero_linha) + ": comando desconhecido '" + partes[0] + "'";
            return false;
        }
    }

    if (perfil.nome.empty()) {
        erro = "perfil sem campo 'nome:'";
        return false;
    }
    if (perfil.segmentos.empty()) {
        erro = "perfil sem segmentos";
        return false;
    }
    for (size_t i = 0; i < perfil.segmentos.size(); ++i) {
        if (perfil.segmentos[i].alvo_c > perfil.max_c) {
            erro = "segmento " + std::to_string(i + 1) + " excede max_c (" +
                   std::to_string(perfil.segmentos[i].alvo_c) + " > " + std::to_string(perfil.max_c) + ")";
            return false;
        }
    }

    saida = perfil;
    return true;
}

}  // namespace forno
