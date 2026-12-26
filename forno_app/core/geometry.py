"""Modelo geométrico e de carga térmica da peça (WorkpieceSpec).

A geometria entra no escalonamento de perfis (``profile_scaler``) por meio de
duas grandezas físicas principais:

* ``espessura_secao_mm`` / ``secao_critica_in`` — distância característica de
  difusão térmica até o núcleo.  Para geometrias manuais: cilindro sólido é o
  raio (D/2); tubo é a espessura da parede ((D - d)/2); bloco é metade da
  menor dimensão.  Para peças importadas de CAD (STL/STEP/DXF/SVG) é estimada
  por ``fator_forma_secao * volume / área_superficial`` (ou meia menor
  dimensão da bbox como fallback), sempre sobrescrevível por
  ``espessura_secao_mm`` / ``secao_critica_override_mm``.
* ``massa_efetiva_kg`` / ``massa_termica_relativa`` — massa da carga (calculada
  por ``volume_cm3 * densidade_g_cm3 / 1000``, ou sobrescrita explicitamente),
  usada para limitar a taxa de rampa/resfriamento e escalar limites de
  segurança/PID.

Os parsers de arquivos CAD ficam isolados em ``forno_app/io/cad_loader.py``;
este módulo apenas armazena a origem e as métricas já normalizadas (mm, cm³,
cm² e kg).
"""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable

from .catalog import (
    MATERIAL_FAMILY_FERROUS,
    MATERIAL_FAMILY_NONFERROUS,
    MATERIAL_FAMILY_NONMETAL,
    MATERIAL_FAMILY_ORDER,
    MATERIAL_FAMILIES,
    MATERIAL_FAMILY_LABELS_PT,
)

INCH_MM = 25.4
DEFAULT_DENSITY_KG_M3 = 7850.0  # aços liga / aço-carbono
REFERENCE_MASS_KG = 1.0         # massa de referência para inércia relativa
DEFAULT_SHAPE_FACTOR = 2.0      # seção crítica ≈ fator × volume / área superficial
PX_TO_MM = 25.4 / 96.0          # CSS px a 96 dpi

GEOMETRY_TYPES: tuple[str, ...] = ("cilindro_solido", "tubo_oco", "bloco", "custom")
CAD_SOURCE_TYPES: tuple[str, ...] = ("manual", "stl", "step", "dxf", "svg")
CAD_UNITS: tuple[str, ...] = ("mm", "cm", "in", "px")
UNIT_TO_MM: dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "in": INCH_MM,
    "px": PX_TO_MM,
}
UNIT_LABELS_PT: dict[str, str] = {
    "mm": "mm",
    "cm": "cm",
    "in": "in (polegadas)",
    "px": "px (96 dpi)",
}

GEOMETRY_LABELS_PT: dict[str, str] = {
    "cilindro_solido": "Cilindro sólido (eixo/barrar)",
    "tubo_oco": "Tubo oco (parede)",
    "bloco": "Bloco / seção retangular",
    "custom": "Personalizado / CAD",
}

CAD_SOURCE_LABELS_PT: dict[str, str] = {
    "manual": "entrada manual",
    "stl": "STL",
    "step": "STEP",
    "dxf": "DXF",
    "svg": "SVG",
}

# Densidades nominais (kg/m³) para as ligas usuais dos perfis.  Usadas apenas
# como sugestão quando o usuário escolhe uma liga na UI; o campo Densidade
# continua editável e valores explícitos do perfil/JSON sempre prevalecem.
_KNOWN_MATERIAL_DENSITIES_KG_M3: dict[str, float] = {
    "AA2024": 2780.0,
    "AA6061": 2700.0,
    "AA7075": 2810.0,
    "AISID2": 7700.0,
    "AISIH13": 7800.0,
    "AISIM2": 8160.0,
    "AISIO1": 7810.0,
    "SAE1020": 7850.0,
    "SAE1045": 7850.0,
    "SAE4140": 7850.0,
    "SAE4340": 7850.0,
    "SAE5160": 7850.0,
    "SAE52100": 7810.0,
    "SAE8620": 7850.0,
    "SAE8640": 7850.0,
    "16MNCR5": 7850.0,
    "AA6063": 2700.0,
    "C17200": 8250.0,
    # Ligas aeronáuticas (aços PH e 300M, superligas A286/Inconel 718 e titânio).
    "155PH": 7800.0,
    "174PH": 7800.0,
    "300M": 7850.0,
    "A286": 7940.0,
    "INCONEL718": 8190.0,
    "TI6AL4V": 4430.0,
    # Ligas navais (alumínio marítimo, cobre-níquel, bronzes, inox, aços HY e Monel).
    "AA5083": 2660.0,
    "C70600": 8940.0,
    "C71500": 8940.0,
    "C46400": 8410.0,
    "C95800": 7640.0,
    "DUPLEX2205": 7800.0,
    "SUPERDUPLEX2507": 7800.0,
    "316L": 8000.0,
    "HY80": 7870.0,
    "HY100": 7870.0,
    "MONEL400": 8800.0,
    "MONELK500": 8440.0,
    # Ferros fundidos, aço maraging, magnésio e zinco (perfis indicativos).
    "FC250": 7200.0,
    "FCD450": 7100.0,
    "MARAGING300": 8000.0,
    "AZ31B": 1770.0,
    "AZ91D": 1810.0,
    "ZAMAK3": 6600.0,
    # Vidros (não metais) — densidades nominais indicativas.
    "VIDROSODALIME": 2500.0,
    "VIDROSODALIMAFLOAT": 2500.0,
    "VIDROSODALIMA": 2500.0,
    "VIDROSODACALCARIO": 2500.0,
    "SODALIMEGLASS": 2500.0,
    "FLOATGLASS": 2500.0,
    "VIDROBOROSILICATO33": 2230.0,
    "VIDROBOROSSILICATO33": 2230.0,
    "BOROSILICATO33": 2230.0,
    "BOROSILICATEGLASS33": 2230.0,
    "BORO33": 2230.0,
    "PYREX7740": 2230.0,
    "DURAN": 2230.0,
    # Ligas de alumínio citadas sem perfil (catálogo 2026.12-open.7; mantidas em 2026.12-open.8).
    "AA1060": 2700.0,
    "1060": 2700.0,
    "AA1100": 2700.0,
    "1100": 2700.0,
    "AA1350": 2700.0,
    "1350": 2700.0,
    "AA2014": 2780.0,
    "2014": 2780.0,
    "AA2017": 2780.0,
    "2017": 2780.0,
    "AA2117": 2780.0,
    "2117": 2780.0,
    "AA2124": 2780.0,
    "2124": 2780.0,
    "AA2219": 2840.0,
    "2219": 2840.0,
    "AA2036": 2780.0,
    "2036": 2780.0,
    "AA2011": 2780.0,
    "2011": 2780.0,
    "AA2025": 2780.0,
    "2025": 2780.0,
    "AA2018": 2780.0,
    "2018": 2780.0,
    "AA2038": 2780.0,
    "2038": 2780.0,
    "AA2218": 2780.0,
    "2218": 2780.0,
    "AA2008": 2780.0,
    "2008": 2780.0,
    "AA2618": 2780.0,
    "2618": 2780.0,
    "AA2090": 2590.0,
    "2090": 2590.0,
    "AA2091": 2590.0,
    "2091": 2590.0,
    "AA3003": 2720.0,
    "3003": 2720.0,
    "AA3004": 2720.0,
    "3004": 2720.0,
    "AA3105": 2720.0,
    "3105": 2720.0,
    "AA5005": 2660.0,
    "5005": 2660.0,
    "AA5050": 2660.0,
    "5050": 2660.0,
    "AA5052": 2660.0,
    "5052": 2660.0,
    "AA5056": 2660.0,
    "5056": 2660.0,
    "AA5086": 2660.0,
    "5086": 2660.0,
    "AA5154": 2660.0,
    "5154": 2660.0,
    "AA5182": 2660.0,
    "5182": 2660.0,
    "AA5254": 2660.0,
    "5254": 2660.0,
    "AA5454": 2660.0,
    "5454": 2660.0,
    "AA5456": 2660.0,
    "5456": 2660.0,
    "AA5457": 2660.0,
    "5457": 2660.0,
    "AA5652": 2660.0,
    "5652": 2660.0,
    "AA6005": 2700.0,
    "6005": 2700.0,
    "AA6009": 2700.0,
    "6009": 2700.0,
    "AA6010": 2700.0,
    "6010": 2700.0,
    "AA6053": 2700.0,
    "6053": 2700.0,
    "AA6066": 2700.0,
    "6066": 2700.0,
    "AA6013": 2700.0,
    "6013": 2700.0,
    "AA6070": 2700.0,
    "6070": 2700.0,
    "AA6111": 2700.0,
    "6111": 2700.0,
    "AA6151": 2700.0,
    "6151": 2700.0,
    "AA6262": 2700.0,
    "6262": 2700.0,
    "AA6463": 2700.0,
    "6463": 2700.0,
    "AA6951": 2700.0,
    "6951": 2700.0,
    "AA7005": 2810.0,
    "7005": 2810.0,
    "AA7001": 2810.0,
    "7001": 2810.0,
    "AA7049": 2810.0,
    "7049": 2810.0,
    "AA7050": 2810.0,
    "7050": 2810.0,
    "AA7079": 2810.0,
    "7079": 2810.0,
    "AA7178": 2810.0,
    "7178": 2810.0,
    "AA7475": 2810.0,
    "7475": 2810.0,
    "AA7175": 2810.0,
    "7175": 2810.0,
    "AA2010": 2800.0,
    "2010": 2800.0,
    "AA2040": 2800.0,
    "2040": 2800.0,
    "AA2060": 2800.0,
    "2060": 2800.0,
    "AA2220": 2800.0,
    "2220": 2800.0,
    "AA2950": 2800.0,
    "2950": 2800.0,
    "AA2960": 2800.0,
    "2960": 2800.0,
    "AA3280": 2680.0,
    "3280": 2680.0,
    "AA3330": 2680.0,
    "3330": 2680.0,
    "AA3360": 2680.0,
    "3360": 2680.0,
    "AA3550": 2680.0,
    "3550": 2680.0,
    "AA3560": 2680.0,
    "3560": 2680.0,
    "AAALCLAD7475": 2800.0,
    "ALCLAD7475": 2800.0,
}
MATERIAL_DENSITIES_KG_M3: dict[str, float] = dict(_KNOWN_MATERIAL_DENSITIES_KG_M3)

# Aplicação principal de cada liga (chave normalizada -> grupo).  A UI usa
# estes grupos para separar o combo e os atalhos do painel Peça; ligas
# personalizadas/de perfis novos caem em "custom".
_MATERIAL_APPLICATIONS: dict[str, str] = {
    "SAE1020": "industrial",
    "SAE1045": "industrial",
    "SAE4140": "industrial",
    "SAE4340": "industrial",
    "SAE5160": "industrial",
    "SAE52100": "industrial",
    "SAE8620": "industrial",
    "SAE8640": "industrial",
    "16MNCR5": "industrial",
    "AA6063": "aluminio_geral",
    "C17200": "cobre_berilio",
    "AISID2": "tool",
    "AISIH13": "tool",
    "AISIM2": "tool",
    "AISIO1": "tool",
    "MARAGING300": "special_steel",
    "FC250": "cast_iron",
    "FCD450": "cast_iron",
    "AA2024": "aero_aluminum",
    "AA6061": "aero_aluminum",
    "AA7075": "aero_aluminum",
    "155PH": "aero_steel",
    "174PH": "aero_steel",
    "300M": "aero_steel",
    "A286": "aero_superalloy",
    "INCONEL718": "aero_superalloy",
    "TI6AL4V": "aero_titanium",
    "AA5083": "naval",
    "C70600": "naval",
    "C71500": "naval",
    "C46400": "naval",
    "C95800": "naval",
    "DUPLEX2205": "naval",
    "SUPERDUPLEX2507": "naval",
    "316L": "naval",
    "HY80": "naval",
    "HY100": "naval",
    "MONEL400": "naval",
    "MONELK500": "naval",
    "AZ31B": "magnesium",
    "AZ91D": "magnesium",
    "ZAMAK3": "zinc",
    # Ligas de alumínio citadas sem perfil (catálogo 2026.12-open.7; mantidas em 2026.12-open.8).
    "AA1060": "aluminio_geral",
    "1060": "aluminio_geral",
    "AA1100": "aluminio_geral",
    "1100": "aluminio_geral",
    "AA1350": "aluminio_geral",
    "1350": "aluminio_geral",
    "AA2014": "aero_aluminum",
    "2014": "aero_aluminum",
    "AA2017": "aero_aluminum",
    "2017": "aero_aluminum",
    "AA2117": "aero_aluminum",
    "2117": "aero_aluminum",
    "AA2124": "aero_aluminum",
    "2124": "aero_aluminum",
    "AA2219": "aero_aluminum",
    "2219": "aero_aluminum",
    "AA2036": "aero_aluminum",
    "2036": "aero_aluminum",
    "AA2011": "aero_aluminum",
    "2011": "aero_aluminum",
    "AA2025": "aero_aluminum",
    "2025": "aero_aluminum",
    "AA2018": "aero_aluminum",
    "2018": "aero_aluminum",
    "AA2038": "aero_aluminum",
    "2038": "aero_aluminum",
    "AA2218": "aero_aluminum",
    "2218": "aero_aluminum",
    "AA2008": "aero_aluminum",
    "2008": "aero_aluminum",
    "AA2618": "aero_aluminum",
    "2618": "aero_aluminum",
    "AA2090": "aero_aluminum",
    "2090": "aero_aluminum",
    "AA2091": "aero_aluminum",
    "2091": "aero_aluminum",
    "AA3003": "aluminio_geral",
    "3003": "aluminio_geral",
    "AA3004": "aluminio_geral",
    "3004": "aluminio_geral",
    "AA3105": "aluminio_geral",
    "3105": "aluminio_geral",
    "AA5005": "aluminio_geral",
    "5005": "aluminio_geral",
    "AA5050": "aluminio_geral",
    "5050": "aluminio_geral",
    "AA5052": "aluminio_geral",
    "5052": "aluminio_geral",
    "AA5056": "aluminio_geral",
    "5056": "aluminio_geral",
    "AA5086": "aluminio_geral",
    "5086": "aluminio_geral",
    "AA5154": "aluminio_geral",
    "5154": "aluminio_geral",
    "AA5182": "aluminio_geral",
    "5182": "aluminio_geral",
    "AA5254": "aluminio_geral",
    "5254": "aluminio_geral",
    "AA5454": "aluminio_geral",
    "5454": "aluminio_geral",
    "AA5456": "aluminio_geral",
    "5456": "aluminio_geral",
    "AA5457": "aluminio_geral",
    "5457": "aluminio_geral",
    "AA5652": "aluminio_geral",
    "5652": "aluminio_geral",
    "AA6005": "aluminio_geral",
    "6005": "aluminio_geral",
    "AA6009": "aluminio_geral",
    "6009": "aluminio_geral",
    "AA6010": "aluminio_geral",
    "6010": "aluminio_geral",
    "AA6053": "aluminio_geral",
    "6053": "aluminio_geral",
    "AA6066": "aluminio_geral",
    "6066": "aluminio_geral",
    "AA6013": "aluminio_geral",
    "6013": "aluminio_geral",
    "AA6070": "aluminio_geral",
    "6070": "aluminio_geral",
    "AA6111": "aluminio_geral",
    "6111": "aluminio_geral",
    "AA6151": "aluminio_geral",
    "6151": "aluminio_geral",
    "AA6262": "aluminio_geral",
    "6262": "aluminio_geral",
    "AA6463": "aluminio_geral",
    "6463": "aluminio_geral",
    "AA6951": "aluminio_geral",
    "6951": "aluminio_geral",
    "AA7005": "aero_aluminum",
    "7005": "aero_aluminum",
    "AA7001": "aero_aluminum",
    "7001": "aero_aluminum",
    "AA7049": "aero_aluminum",
    "7049": "aero_aluminum",
    "AA7050": "aero_aluminum",
    "7050": "aero_aluminum",
    "AA7079": "aero_aluminum",
    "7079": "aero_aluminum",
    "AA7178": "aero_aluminum",
    "7178": "aero_aluminum",
    "AA7475": "aero_aluminum",
    "7475": "aero_aluminum",
    "AA7175": "aero_aluminum",
    "7175": "aero_aluminum",
    "AA2010": "aluminio_fundido",
    "2010": "aluminio_fundido",
    "AA2040": "aluminio_fundido",
    "2040": "aluminio_fundido",
    "AA2060": "aluminio_fundido",
    "2060": "aluminio_fundido",
    "AA2220": "aluminio_fundido",
    "2220": "aluminio_fundido",
    "AA2950": "aluminio_fundido",
    "2950": "aluminio_fundido",
    "AA2960": "aluminio_fundido",
    "2960": "aluminio_fundido",
    "AA3280": "aluminio_fundido",
    "3280": "aluminio_fundido",
    "AA3330": "aluminio_fundido",
    "3330": "aluminio_fundido",
    "AA3360": "aluminio_fundido",
    "3360": "aluminio_fundido",
    "AA3550": "aluminio_fundido",
    "3550": "aluminio_fundido",
    "AA3560": "aluminio_fundido",
    "3560": "aluminio_fundido",
    "AAALCLAD7475": "aero_aluminum",
    "ALCLAD7475": "aero_aluminum",
    # Vidros e outros não metais (catálogo 2026.12-open.8).
    "VIDROSODALIME": "vidros",
    "VIDROSODALIMAFLOAT": "vidros",
    "VIDROSODALIMA": "vidros",
    "VIDROSODACALCARIO": "vidros",
    "SODALIMEGLASS": "vidros",
    "FLOATGLASS": "vidros",
    "VIDROBOROSILICATO33": "vidros",
    "VIDROBOROSSILICATO33": "vidros",
    "BOROSILICATO33": "vidros",
    "BOROSILICATEGLASS33": "vidros",
    "BORO33": "vidros",
    "PYREX7740": "vidros",
    "DURAN": "vidros",
}

# Mapa grupo de aplicação -> família ampla; casos ambíguos (naval e
# superligas) e aliases sem grupo de aplicação ficam em overrides explícitos.
_APPLICATION_FAMILIES: dict[str, str] = {
    "industrial": MATERIAL_FAMILY_FERROUS,
    "tool": MATERIAL_FAMILY_FERROUS,
    "special_steel": MATERIAL_FAMILY_FERROUS,
    "cast_iron": MATERIAL_FAMILY_FERROUS,
    "aero_steel": MATERIAL_FAMILY_FERROUS,
    "aero_superalloy": MATERIAL_FAMILY_NONFERROUS,
    "aero_aluminum": MATERIAL_FAMILY_NONFERROUS,
    "aluminio_geral": MATERIAL_FAMILY_NONFERROUS,
    "aluminio_fundido": MATERIAL_FAMILY_NONFERROUS,
    "aero_titanium": MATERIAL_FAMILY_NONFERROUS,
    "naval": MATERIAL_FAMILY_NONFERROUS,
    "cobre_berilio": MATERIAL_FAMILY_NONFERROUS,
    "magnesium": MATERIAL_FAMILY_NONFERROUS,
    "zinc": MATERIAL_FAMILY_NONFERROUS,
    "vidros": MATERIAL_FAMILY_NONMETAL,
    "custom": MATERIAL_FAMILY_NONMETAL,
}

# Overrides explícitos por chave normalizada (material/alias -> família ampla).
_MATERIAL_FAMILY_OVERRIDES: dict[str, str] = {
    # ferrous
    "100CR6": MATERIAL_FAMILY_FERROUS, "13343": MATERIAL_FAMILY_FERROUS, "17131": MATERIAL_FAMILY_FERROUS,
    "18NI300": MATERIAL_FAMILY_FERROUS, "2205": MATERIAL_FAMILY_FERROUS, "2507": MATERIAL_FAMILY_FERROUS,
    "316L": MATERIAL_FAMILY_FERROUS, "42CRMO4": MATERIAL_FAMILY_FERROUS, "654512": MATERIAL_FAMILY_FERROUS,
    "8620": MATERIAL_FAMILY_FERROUS, "8640": MATERIAL_FAMILY_FERROUS, "A286": MATERIAL_FAMILY_FERROUS,
    "AISI1020": MATERIAL_FAMILY_FERROUS, "AISI1045": MATERIAL_FAMILY_FERROUS, "AISI316L": MATERIAL_FAMILY_FERROUS,
    "AISI4140": MATERIAL_FAMILY_FERROUS, "AISI4340": MATERIAL_FAMILY_FERROUS, "AISI5160": MATERIAL_FAMILY_FERROUS,
    "AISI52100": MATERIAL_FAMILY_FERROUS, "AISI8620": MATERIAL_FAMILY_FERROUS, "AISI8640": MATERIAL_FAMILY_FERROUS,
    "AISIM2ACORAPIDO": MATERIAL_FAMILY_FERROUS, "ALLOYA286": MATERIAL_FAMILY_FERROUS, "AMS6514": MATERIAL_FAMILY_FERROUS,
    "AMS6515": MATERIAL_FAMILY_FERROUS, "ASTMA48CLASS40": MATERIAL_FAMILY_FERROUS, "ASTMA536654512": MATERIAL_FAMILY_FERROUS,
    "ASTMA600": MATERIAL_FAMILY_FERROUS, "C300": MATERIAL_FAMILY_FERROUS, "D2": MATERIAL_FAMILY_FERROUS,
    "D2TOOLSTEEL": MATERIAL_FAMILY_FERROUS, "DUCTILEIRON654512": MATERIAL_FAMILY_FERROUS, "DUPLEX2205": MATERIAL_FAMILY_FERROUS,
    "FERROFUNDIDOCINZAFC250": MATERIAL_FAMILY_FERROUS, "FERROFUNDIDONODULARFCD450": MATERIAL_FAMILY_FERROUS, "G2500": MATERIAL_FAMILY_FERROUS,
    "GGG45": MATERIAL_FAMILY_FERROUS, "GRAYIRON40": MATERIAL_FAMILY_FERROUS, "H13": MATERIAL_FAMILY_FERROUS,
    "H13TOOLSTEEL": MATERIAL_FAMILY_FERROUS, "HS652": MATERIAL_FAMILY_FERROUS, "HY100": MATERIAL_FAMILY_FERROUS,
    "HY80": MATERIAL_FAMILY_FERROUS, "M2": MATERIAL_FAMILY_FERROUS, "MARAGING30018NI": MATERIAL_FAMILY_FERROUS,
    "O1": MATERIAL_FAMILY_FERROUS, "O1TOOLSTEEL": MATERIAL_FAMILY_FERROUS, "SKH51": MATERIAL_FAMILY_FERROUS,
    "SUPERDUPLEX2507": MATERIAL_FAMILY_FERROUS, "UNSK44220": MATERIAL_FAMILY_FERROUS, "UNSS15500": MATERIAL_FAMILY_FERROUS,
    "UNSS17400": MATERIAL_FAMILY_FERROUS, "UNSS31603": MATERIAL_FAMILY_FERROUS, "UNSS32205": MATERIAL_FAMILY_FERROUS,
    "UNSS32750": MATERIAL_FAMILY_FERROUS, "UNSS66286": MATERIAL_FAMILY_FERROUS, "X2NICOMO1895": MATERIAL_FAMILY_FERROUS,
    # nonferrous
    "2024": MATERIAL_FAMILY_NONFERROUS, "5083": MATERIAL_FAMILY_NONFERROUS, "6061": MATERIAL_FAMILY_NONFERROUS,
    "6063": MATERIAL_FAMILY_NONFERROUS, "7075": MATERIAL_FAMILY_NONFERROUS, "ALCU4MG1": MATERIAL_FAMILY_NONFERROUS,
    "ALMGSI05": MATERIAL_FAMILY_NONFERROUS, "ASTMB86": MATERIAL_FAMILY_NONFERROUS, "BRONZEALUMINIONIQUEL": MATERIAL_FAMILY_NONFERROUS,
    "C4640": MATERIAL_FAMILY_NONFERROUS, "C9580": MATERIAL_FAMILY_NONFERROUS, "CN70": MATERIAL_FAMILY_NONFERROUS,
    "CN90": MATERIAL_FAMILY_NONFERROUS, "CUBE": MATERIAL_FAMILY_NONFERROUS, "CUBE2": MATERIAL_FAMILY_NONFERROUS,
    "CUBE20": MATERIAL_FAMILY_NONFERROUS, "CUNI7030": MATERIAL_FAMILY_NONFERROUS, "CUNI9010": MATERIAL_FAMILY_NONFERROUS,
    "IN718": MATERIAL_FAMILY_NONFERROUS, "K500": MATERIAL_FAMILY_NONFERROUS, "LATAONAVAL": MATERIAL_FAMILY_NONFERROUS,
    "M11311": MATERIAL_FAMILY_NONFERROUS, "M11916": MATERIAL_FAMILY_NONFERROUS, "MAGNESIOAZ31B": MATERIAL_FAMILY_NONFERROUS,
    "MAGNESIOAZ91D": MATERIAL_FAMILY_NONFERROUS, "NAVALBRASS": MATERIAL_FAMILY_NONFERROUS, "TI64": MATERIAL_FAMILY_NONFERROUS,
    "UNSC17200": MATERIAL_FAMILY_NONFERROUS, "UNSM11311": MATERIAL_FAMILY_NONFERROUS, "UNSM11916": MATERIAL_FAMILY_NONFERROUS,
    "UNSN04400": MATERIAL_FAMILY_NONFERROUS, "UNSN05500": MATERIAL_FAMILY_NONFERROUS, "UNSN07718": MATERIAL_FAMILY_NONFERROUS,
    "UNSR56400": MATERIAL_FAMILY_NONFERROUS, "UNSZ35531": MATERIAL_FAMILY_NONFERROUS, "Z35531": MATERIAL_FAMILY_NONFERROUS,
    "ZAMAK3ZNAL": MATERIAL_FAMILY_NONFERROUS, "ZNAL4": MATERIAL_FAMILY_NONFERROUS,
}

MATERIAL_APPLICATION_LABELS_PT: dict[str, str] = {
    "industrial": "Aços carbono e liga",
    "tool": "Aços ferramenta",
    "special_steel": "Aços especiais (maraging)",
    "cast_iron": "Ferros fundidos",
    "aero_aluminum": "Aeronáutica (alumínio)",
    "aluminio_geral": "Alumínio — extrusão e uso geral",
    "aluminio_fundido": "Alumínio — fundidos",
    "aero_steel": "Aeronáutica (aços PH e 300M)",
    "aero_superalloy": "Aeronáutica (superligas)",
    "aero_titanium": "Aeronáutica (titânio)",
    "naval": "Naval (ligas marítimas)",
    "cobre_berilio": "Cobre-berílio (Cu-Be) — molas/contatos",
    "magnesium": "Magnésio e ligas",
    "zinc": "Zinco e ligas",
    "vidros": "Vidros — alívio de tensões",
    "custom": "Outras ligas / personalizadas",
}

MATERIAL_APPLICATION_ORDER: tuple[str, ...] = (
    "industrial",
    "tool",
    "special_steel",
    "cast_iron",
    "aero_aluminum",
    "aluminio_geral",
    "aluminio_fundido",
    "aero_steel",
    "aero_superalloy",
    "aero_titanium",
    "naval",
    "cobre_berilio",
    "magnesium",
    "zinc",
    "vidros",
    "custom",
)


def normalize_material_key(name: str) -> str:
    """Normaliza uma liga para comparação (ex.: ``SAE 4140`` → ``SAE4140``)."""
    text = unicodedata.normalize("NFKD", str(name))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return "".join(ch for ch in text.upper() if ch.isalnum())


def known_material_density_kg_m3(name: str) -> float | None:
    """Densidade nominal conhecida para a liga, ou ``None`` se não mapeada."""
    return _KNOWN_MATERIAL_DENSITIES_KG_M3.get(normalize_material_key(name))


def material_application_key(name: str) -> str:
    """Chave do grupo de aplicação da liga (``custom`` se desconhecida)."""
    return _MATERIAL_APPLICATIONS.get(normalize_material_key(name), "custom")


def material_application_label(name: str) -> str:
    """Rótulo em português do grupo de aplicação da liga."""
    return MATERIAL_APPLICATION_LABELS_PT[material_application_key(name)]


def material_family_key(name: str) -> str:
    """Família ampla do material: ferrosos, não ferrosos ou outros/não metais.

    Casos conhecidos (incluindo aliases e vidros) retornam a família explícita;
    materiais personalizados/desconhecidos caem em ``nonmetal`` (outros/não metais).
    """
    key = normalize_material_key(name)
    if key in _MATERIAL_FAMILY_OVERRIDES:
        return _MATERIAL_FAMILY_OVERRIDES[key]
    app_key = _MATERIAL_APPLICATIONS.get(key, "custom")
    return _APPLICATION_FAMILIES.get(app_key, MATERIAL_FAMILY_NONMETAL)


def material_family_label(name: str) -> str:
    """Rótulo em português da família ampla do material."""
    return MATERIAL_FAMILY_LABELS_PT.get(material_family_key(name), material_family_key(name))


def group_materials_by_family(materials: Iterable[str]) -> list[tuple[str, str, list[str]]]:
    """Agrupa materiais pela família ampla na ordem de exibição da UI.

    Retorna ``[(family_key, label_pt, [materiais...]), ...]``, omitindo grupos
    vazios e ordenando os materiais dentro de cada grupo.
    """
    buckets: dict[str, set[str]] = {key: set() for key in MATERIAL_FAMILY_ORDER}
    for material in materials:
        text = str(material).strip()
        if not text:
            continue
        buckets[material_family_key(text)].add(text)
    groups: list[tuple[str, str, list[str]]] = []
    for key in MATERIAL_FAMILY_ORDER:
        if buckets[key]:
            label = MATERIAL_FAMILY_LABELS_PT[key]
            groups.append((key, label, sorted(buckets[key])))
    return groups


def group_materials_by_family_and_application(
    materials: Iterable[str],
) -> list[tuple[str, str, list[tuple[str, str, list[str]]]]]:
    """Agrupa materiais por família ampla e, dentro dela, por aplicação.

    Retorna ``[(family_key, family_label, [(app_key, app_label, [materiais...]), ...]), ...]``.
    """
    by_family: dict[str, list[str]] = {key: [] for key in MATERIAL_FAMILY_ORDER}
    for material in materials:
        text = str(material).strip()
        if text:
            by_family[material_family_key(text)].append(text)
    result: list[tuple[str, str, list[tuple[str, str, list[str]]]]] = []
    for family_key in MATERIAL_FAMILY_ORDER:
        names = by_family.get(family_key) or []
        if not names:
            continue
        result.append((
            family_key,
            MATERIAL_FAMILY_LABELS_PT[family_key],
            group_materials_by_application(names),
        ))
    return result


def group_materials_by_application(materials: Iterable[str]) -> list[tuple[str, str, list[str]]]:
    """Agrupa ligas por aplicação na ordem de exibição da UI.

    Retorna ``[(application_key, label_pt, [materiais...]), ...]``, omitindo
    grupos vazios e ordenando as ligas dentro de cada grupo.
    """
    buckets: dict[str, set[str]] = {key: set() for key in MATERIAL_APPLICATION_ORDER}
    for material in materials:
        text = str(material).strip()
        if not text:
            continue
        buckets[material_application_key(text)].add(text)
    groups: list[tuple[str, str, list[str]]] = []
    for key in MATERIAL_APPLICATION_ORDER:
        if buckets[key]:
            label = MATERIAL_APPLICATION_LABELS_PT[key]
            groups.append((key, label, sorted(buckets[key])))
    return groups


def _finite_positive(value: Any) -> bool:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and v > 0.0


def _as_optional_float(value: Any, name: str) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"'{name}' deve ser número")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"'{name}' deve ser número") from exc
    if not math.isfinite(result):
        raise ValueError(f"'{name}' deve ser finito")
    return result


def _as_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_bbox(value: Any) -> tuple[float, float, float] | None:
    if value is None or value == "":
        return None
    if isinstance(value, (list, tuple)) and len(value) == 3:
        dims = tuple(_as_optional_float(v, "bbox_mm") for v in value)
        if any(d is None for d in dims):
            raise ValueError("bbox_mm exige três dimensões")
        return tuple(float(d) for d in dims)  # type: ignore[arg-type]
    if isinstance(value, dict):
        x = _as_optional_float(value.get("x"), "bbox_mm.x")
        y = _as_optional_float(value.get("y"), "bbox_mm.y")
        z = _as_optional_float(value.get("z"), "bbox_mm.z")
        if x is None or y is None or z is None:
            raise ValueError("bbox_mm exige x, y e z")
        return (x, y, z)
    raise ValueError("bbox_mm deve ser [x, y, z]")


def _opt_round(value: float | None, ndigits: int = 6) -> float | None:
    return round(float(value), ndigits) if value is not None else None


@dataclass
class WorkpieceSpec:
    """Geometria, liga e massa da peça carregada no forno."""

    material_liga: str = "SAE_4140"
    geometria: str = "cilindro_solido"
    diametro_mm: float = 0.0
    diametro_interno_mm: float | None = None
    comprimento_mm: float = 0.0
    espessura_secao_mm: float | None = None
    densidade_kg_m3: float = DEFAULT_DENSITY_KG_M3
    # Sobrescrita explícita da massa. None/0 => massa calculada pela geometria.
    massa_kg: float | None = None
    # Opcionais para bloco (se omitidos, usa diametro_mm como lado quadrado)
    # e para geometria custom (volume informado diretamente).
    largura_mm: float | None = None
    altura_mm: float | None = None
    volume_mm3: float | None = None
    # Nome de um perfil de ganhos específico (opcional).
    gain_profile: str | None = None

    # ---- origem e métricas derivadas de CAD (opcionais) ---------------------
    source_type: str = "manual"          # manual | stl | step | dxf | svg
    source_path: str | None = None       # caminho local do arquivo importado
    hash_sha256: str | None = None       # hash do arquivo no momento da importação
    unidade_entrada: str = "mm"          # mm | cm | in | px (SVG)
    extrusao_mm: float | None = None     # profundidade/comprimento para DXF/SVG
    area_2d_mm2: float | None = None     # área líquida do perfil 2D (externo − furos)
    area_superficial_cm2: float | None = None
    bbox_mm: tuple[float, float, float] | None = None
    fator_forma_secao: float = DEFAULT_SHAPE_FACTOR

    # ---- geometria efetiva --------------------------------------------------
    @property
    def _bloco_lado_a_mm(self) -> float:
        return float(self.largura_mm) if self.largura_mm is not None else float(self.diametro_mm)

    @property
    def _bloco_lado_b_mm(self) -> float:
        return float(self.altura_mm) if self.altura_mm is not None else float(self.diametro_mm)

    @property
    def is_cad(self) -> bool:
        return self.source_type in ("stl", "step", "dxf", "svg")

    @property
    def is_2d_cad(self) -> bool:
        return self.source_type in ("dxf", "svg")

    def volume_calculado_mm3(self) -> float:
        geom = self.geometria
        if geom == "custom":
            if self.volume_mm3 is not None:
                return float(self.volume_mm3)
            if _finite_positive(self.area_2d_mm2) and _finite_positive(self.extrusao_mm):
                return float(self.area_2d_mm2) * float(self.extrusao_mm)
            return 0.0
        if geom == "cilindro_solido":
            d = float(self.diametro_mm)
            return math.pi * (d ** 2) / 4.0 * float(self.comprimento_mm)
        if geom == "tubo_oco":
            d = float(self.diametro_mm)
            di = float(self.diametro_interno_mm or 0.0)
            return math.pi * (d ** 2 - di ** 2) / 4.0 * float(self.comprimento_mm)
        if geom == "bloco":
            return self._bloco_lado_a_mm * self._bloco_lado_b_mm * float(self.comprimento_mm)
        return 0.0

    @property
    def volume_cm3(self) -> float:
        """Volume real (malha/sólido CAD ou ``area_2d_mm2 * extrusao_mm``) em cm³."""
        return self.volume_calculado_mm3() / 1000.0

    @property
    def area_superficial_mm2(self) -> float | None:
        if self.area_superficial_cm2 is None:
            return None
        return float(self.area_superficial_cm2) * 100.0

    @property
    def razao_sv_cm(self) -> float | None:
        """Razão superfície/volume (S/V) em cm⁻¹, usada para troca térmica."""
        if self.area_superficial_cm2 is None:
            return None
        vol = self.volume_cm3
        if not (vol > 0.0 and math.isfinite(vol)):
            return None
        return float(self.area_superficial_cm2) / vol

    @property
    def razao_superficie_volume_cm_inv(self) -> float | None:
        return self.razao_sv_cm

    def _secao_manual_convencional_mm(self) -> float:
        geom = self.geometria
        if geom == "cilindro_solido":
            return float(self.diametro_mm) / 2.0
        if geom == "tubo_oco":
            return (float(self.diametro_mm) - float(self.diametro_interno_mm or 0.0)) / 2.0
        if geom == "bloco":
            dims = [self._bloco_lado_a_mm, self._bloco_lado_b_mm, float(self.comprimento_mm)]
            return min(dims) / 2.0
        # custom sem espessura explícita: usa raio equivalente do diâmetro se houver.
        return float(self.diametro_mm) / 2.0

    @property
    def secao_critica_estimada_mm(self) -> float:
        """Seção crítica estimada (mm), ignorando eventual override manual.

        Para CAD: ``fator_forma_secao * volume / área_superficial`` (unidades em
        mm); se a área não estiver disponível, usa metade da menor dimensão da
        bbox.  Para geometria manual, mantém a convenção geométrica histórica.
        """
        if self.is_cad:
            vol_mm3 = self.volume_calculado_mm3()
            area_mm2 = self.area_superficial_mm2
            if area_mm2 is not None and area_mm2 > 0.0 and vol_mm3 > 0.0:
                return float(self.fator_forma_secao) * vol_mm3 / area_mm2
            if self.bbox_mm is not None:
                dims = [float(d) for d in self.bbox_mm if _finite_positive(d)]
                if dims:
                    return min(dims) / 2.0
        return self._secao_manual_convencional_mm()

    @property
    def secao_critica_override_mm(self) -> float | None:
        """Override manual da seção crítica (alias de ``espessura_secao_mm``)."""
        return float(self.espessura_secao_mm) if self.espessura_secao_mm is not None else None

    @property
    def espessura_secao_efetiva_mm(self) -> float:
        """Distância característica de difusão térmica até o núcleo (mm)."""
        if self.espessura_secao_mm is not None:
            return float(self.espessura_secao_mm)
        return self.secao_critica_estimada_mm

    @property
    def secao_critica_mm(self) -> float:
        """Seção crítica efetiva em mm (override manual ou estimativa CAD/geométrica)."""
        return self.espessura_secao_efetiva_mm

    @property
    def secao_critica_in(self) -> float:
        """Seção crítica em polegadas (regra de encharque dos perfis)."""
        return self.secao_critica_mm / INCH_MM

    @property
    def massa_calculada_kg(self) -> float:
        # volume_cm3 [cm³] × densidade [g/cm³] / 1000 = massa [kg]
        return self.volume_cm3 * (float(self.densidade_kg_m3) / 1000.0) / 1000.0

    @property
    def massa_efetiva_kg(self) -> float:
        """Massa usada nos cálculos: sobrescrita explícita ou calculada."""
        if self.massa_kg is not None and float(self.massa_kg) > 0.0:
            return float(self.massa_kg)
        return self.massa_calculada_kg

    @property
    def massa_override(self) -> bool:
        return self.massa_kg is not None and float(self.massa_kg) > 0.0

    @property
    def massa_termica_relativa(self) -> float:
        """Massa efetiva em relação à carga de referência de 1 kg."""
        return self.massa_efetiva_kg / REFERENCE_MASS_KG

    @property
    def inercia_termica(self) -> float:
        """Alias descritivo para :attr:`massa_termica_relativa`."""
        return self.massa_termica_relativa

    # ---- validação ----------------------------------------------------------
    def validate(self) -> list[str]:
        errors: list[str] = []
        if not isinstance(self.material_liga, str) or not self.material_liga.strip():
            errors.append("material_liga não pode ser vazio")
        if self.geometria not in GEOMETRY_TYPES:
            errors.append(
                f"geometria {self.geometria!r} inválida (use {', '.join(GEOMETRY_TYPES)})"
            )
        if self.source_type not in CAD_SOURCE_TYPES:
            errors.append(
                f"source_type {self.source_type!r} inválido (use {', '.join(CAD_SOURCE_TYPES)})"
            )
        if self.unidade_entrada not in CAD_UNITS:
            errors.append(
                f"unidade_entrada {self.unidade_entrada!r} inválida (use {', '.join(CAD_UNITS)})"
            )
        elif self.unidade_entrada == "px" and self.source_type != "svg":
            errors.append("unidade_entrada 'px' só é aplicável a arquivos SVG")
        if not _finite_positive(self.densidade_kg_m3):
            errors.append("densidade_kg_m3 deve ser finita e > 0")
        if self.densidade_kg_m3 is not None and (
            not math.isfinite(float(self.densidade_kg_m3)) or not (100.0 <= float(self.densidade_kg_m3) <= 25000.0)
        ):
            errors.append("densidade_kg_m3 fora da faixa plausível [100, 25000] kg/m³")
        if not _finite_positive(self.fator_forma_secao):
            errors.append("fator_forma_secao deve ser finito e > 0")

        if self.extrusao_mm is not None and not _finite_positive(self.extrusao_mm):
            errors.append("extrusao_mm deve ser > 0 quando informado")
        if self.area_2d_mm2 is not None and not _finite_positive(self.area_2d_mm2):
            errors.append("area_2d_mm2 deve ser > 0 quando informada")
        if self.area_superficial_cm2 is not None and not _finite_positive(self.area_superficial_cm2):
            errors.append("area_superficial_cm2 deve ser > 0 quando informada")
        if self.bbox_mm is not None:
            try:
                dims = tuple(float(d) for d in self.bbox_mm)
            except (TypeError, ValueError):
                dims = ()
            if len(dims) != 3 or any(not math.isfinite(d) or d <= 0.0 for d in dims):
                errors.append("bbox_mm deve ter três dimensões finitas e > 0")
        if self.source_type in ("dxf", "svg"):
            if not _finite_positive(self.extrusao_mm):
                errors.append("peça importada de DXF/SVG exige extrusao_mm > 0")
            if not _finite_positive(self.area_2d_mm2):
                errors.append("peça importada de DXF/SVG exige area_2d_mm2 > 0")
        if self.source_type in ("stl", "step"):
            if not _finite_positive(self.volume_mm3):
                errors.append("peça importada de STL/STEP exige volume_mm3 > 0")
            if self.area_superficial_cm2 is not None and not _finite_positive(self.area_superficial_cm2):
                errors.append("area_superficial_cm2 deve ser > 0 quando informada")

        geom = self.geometria
        if geom in ("cilindro_solido", "tubo_oco"):
            if not _finite_positive(self.diametro_mm):
                errors.append("diametro_mm deve ser > 0")
            if not _finite_positive(self.comprimento_mm):
                errors.append("comprimento_mm deve ser > 0")
            if geom == "tubo_oco":
                if self.diametro_interno_mm is None or not _finite_positive(self.diametro_interno_mm):
                    errors.append("tubo_oco exige diametro_interno_mm > 0")
                elif _finite_positive(self.diametro_mm) and float(self.diametro_interno_mm) >= float(self.diametro_mm):
                    errors.append("diametro_interno_mm deve ser menor que diametro_mm")
        elif geom == "bloco":
            if self.diametro_mm is not None and float(self.diametro_mm) < 0:
                errors.append("diametro_mm (lado do bloco) não pode ser negativo")
            if self.largura_mm is not None and not _finite_positive(self.largura_mm):
                errors.append("largura_mm deve ser > 0")
            if self.altura_mm is not None and not _finite_positive(self.altura_mm):
                errors.append("altura_mm deve ser > 0")
            if not _finite_positive(self._bloco_lado_a_mm) or not _finite_positive(self._bloco_lado_b_mm):
                errors.append("bloco exige dimensões positivas (diametro_mm ou largura/altura)")
            if not _finite_positive(self.comprimento_mm):
                errors.append("comprimento_mm deve ser > 0")
        elif geom == "custom":
            if self.volume_mm3 is not None and not _finite_positive(self.volume_mm3):
                errors.append("volume_mm3 deve ser > 0 quando informado")
            has_volume = _finite_positive(self.volume_mm3) or (
                _finite_positive(self.area_2d_mm2) and _finite_positive(self.extrusao_mm)
            )
            if not self.massa_override and not has_volume:
                errors.append("geometria custom exige volume_mm3 (ou area_2d_mm2 × extrusao_mm) ou massa_kg de sobrescrita")

        if self.espessura_secao_mm is not None:
            if not _finite_positive(self.espessura_secao_mm):
                errors.append("espessura_secao_mm deve ser > 0 quando informada")
        else:
            try:
                estimated = float(self.secao_critica_estimada_mm)
            except (TypeError, ValueError):
                estimated = 0.0
            if not (_finite_positive(estimated) and math.isfinite(estimated)):
                errors.append(
                    "seção crítica não pôde ser estimada: informe espessura_secao_mm "
                    "(override manual) ou área superficial/bbox do CAD"
                )

        if self.massa_kg is not None:
            if not _finite_positive(self.massa_kg):
                errors.append("massa_kg deve ser > 0 quando informada (use null/0 para calcular)")
        if not errors:
            if not (self.massa_efetiva_kg > 0.0 and math.isfinite(self.massa_efetiva_kg)):
                errors.append("massa efetiva resultou inválida (<= 0)")
            if not (self.secao_critica_efetiva_mm > 0.0 and math.isfinite(self.secao_critica_efetiva_mm)):
                errors.append("espessura de seção efetiva resultou inválida (<= 0)")
        return errors

    @property
    def secao_critica_efetiva_mm(self) -> float:
        return self.espessura_secao_efetiva_mm

    def validated(self) -> "WorkpieceSpec":
        errors = self.validate()
        if errors:
            raise ValueError("peça inválida:\n- " + "\n- ".join(errors))
        return self

    # ---- (de)serialização ---------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "material_liga": self.material_liga,
            "geometria": self.geometria,
            "diametro_mm": float(self.diametro_mm),
            "diametro_interno_mm": (
                float(self.diametro_interno_mm) if self.diametro_interno_mm is not None else None
            ),
            "comprimento_mm": float(self.comprimento_mm),
            "largura_mm": float(self.largura_mm) if self.largura_mm is not None else None,
            "altura_mm": float(self.altura_mm) if self.altura_mm is not None else None,
            "volume_mm3": float(self.volume_mm3) if self.volume_mm3 is not None else None,
            "espessura_secao_mm": (
                float(self.espessura_secao_mm) if self.espessura_secao_mm is not None else None
            ),
            "densidade_kg_m3": float(self.densidade_kg_m3),
            # massa_kg no JSON é informativa (efetiva); massa_override diz se
            # deve ser tratada como sobrescrita ao recarregar.
            "massa_kg": round(float(self.massa_efetiva_kg), 6),
            "massa_override": bool(self.massa_override),
            "massa_calculada_kg": round(float(self.massa_calculada_kg), 6),
            "espessura_secao_efetiva_mm": round(float(self.espessura_secao_efetiva_mm), 4),
            "secao_critica_in": round(float(self.secao_critica_in), 6),
            "massa_termica_relativa": round(float(self.massa_termica_relativa), 6),
            "gain_profile": self.gain_profile,
            # ---- origem e métricas CAD -------------------------------------
            "source_type": self.source_type,
            "source_path": self.source_path,
            "hash_sha256": self.hash_sha256,
            "unidade_entrada": self.unidade_entrada,
            "extrusao_mm": _opt_round(self.extrusao_mm),
            "area_2d_mm2": _opt_round(self.area_2d_mm2),
            "area_superficial_cm2": _opt_round(self.area_superficial_cm2),
            "bbox_mm": (
                [round(float(v), 6) for v in self.bbox_mm] if self.bbox_mm is not None else None
            ),
            "fator_forma_secao": round(float(self.fator_forma_secao), 6),
            "secao_critica_override_mm": _opt_round(self.espessura_secao_mm, 4),
            "secao_critica_mm": round(float(self.secao_critica_mm), 4),
            "secao_critica_estimada_mm": round(float(self.secao_critica_estimada_mm), 4),
            "volume_cm3": round(float(self.volume_cm3), 6),
            "razao_sv_cm": _opt_round(self.razao_sv_cm, 6),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorkpieceSpec":
        if not isinstance(data, dict):
            raise ValueError("workpiece deve ser um objeto JSON")
        try:
            massa_raw = data.get("massa_kg")
            massa_val = _as_optional_float(massa_raw, "massa_kg")
            if massa_val is not None and massa_val <= 0.0:
                massa_val = None
            if "massa_override" in data:
                massa_override = bool(data.get("massa_override"))
                massa_val = massa_val if massa_override else None
            espessura_raw = data.get("espessura_secao_mm")
            if espessura_raw is None and data.get("secao_critica_override_mm") is not None:
                espessura_raw = data.get("secao_critica_override_mm")
            source_type_raw = data.get("source_type", "manual")
            source_type = str(source_type_raw) if source_type_raw not in (None, "") else "manual"
            unit_raw = data.get("unidade_entrada", "mm")
            unidade = str(unit_raw) if unit_raw not in (None, "") else "mm"
            fator_raw = data.get("fator_forma_secao", DEFAULT_SHAPE_FACTOR)
            fator = _as_optional_float(fator_raw, "fator_forma_secao")
            if fator is None:
                fator = DEFAULT_SHAPE_FACTOR
            spec = cls(
                material_liga=str(data.get("material_liga", "SAE_4140")),
                geometria=str(data.get("geometria", "cilindro_solido")),
                diametro_mm=_as_optional_float(data.get("diametro_mm", 0.0), "diametro_mm") or 0.0,
                diametro_interno_mm=_as_optional_float(data.get("diametro_interno_mm"), "diametro_interno_mm"),
                comprimento_mm=_as_optional_float(data.get("comprimento_mm", 0.0), "comprimento_mm") or 0.0,
                largura_mm=_as_optional_float(data.get("largura_mm"), "largura_mm"),
                altura_mm=_as_optional_float(data.get("altura_mm"), "altura_mm"),
                volume_mm3=_as_optional_float(data.get("volume_mm3"), "volume_mm3"),
                espessura_secao_mm=_as_optional_float(espessura_raw, "espessura_secao_mm"),
                densidade_kg_m3=_as_optional_float(
                    data.get("densidade_kg_m3", DEFAULT_DENSITY_KG_M3), "densidade_kg_m3"
                )
                or DEFAULT_DENSITY_KG_M3,
                massa_kg=massa_val,
                gain_profile=(
                    str(data.get("gain_profile")) if data.get("gain_profile") not in (None, "") else None
                ),
                source_type=source_type,
                source_path=_as_optional_str(data.get("source_path")),
                hash_sha256=_as_optional_str(data.get("hash_sha256")),
                unidade_entrada=unidade,
                extrusao_mm=_as_optional_float(data.get("extrusao_mm"), "extrusao_mm"),
                area_2d_mm2=_as_optional_float(data.get("area_2d_mm2"), "area_2d_mm2"),
                area_superficial_cm2=_as_optional_float(
                    data.get("area_superficial_cm2"), "area_superficial_cm2"
                ),
                bbox_mm=_parse_bbox(data.get("bbox_mm")),
                fator_forma_secao=fator,
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(f"workpiece inválido: {exc}") from exc
        spec.validated()
        return spec

    def summary_pt(self) -> str:
        section = self.espessura_secao_efetiva_mm
        text = (
            f"{self.material_liga} — {GEOMETRY_LABELS_PT.get(self.geometria, self.geometria)} — "
            f"massa {self.massa_efetiva_kg:.3f} kg — seção {section:.1f} mm ({self.secao_critica_in:.3f} in)"
        )
        if self.source_type != "manual":
            text += f" — CAD {CAD_SOURCE_LABELS_PT.get(self.source_type, self.source_type.upper())}"
        return text

    def cad_metrics_summary_pt(self) -> str:
        """Resumo numérico das métricas (bbox, volume, área, massa, S/V, seção)."""
        parts: list[str] = []
        if self.bbox_mm is not None:
            x, y, z = self.bbox_mm
            parts.append(f"bbox {x:.1f} × {y:.1f} × {z:.1f} mm")
        parts.append(f"volume {self.volume_cm3:.3f} cm³")
        if self.area_superficial_cm2 is not None:
            parts.append(f"área superficial {self.area_superficial_cm2:.2f} cm²")
        if self.razao_sv_cm is not None:
            parts.append(f"S/V {self.razao_sv_cm:.3f} cm⁻¹")
        parts.append(f"massa {self.massa_efetiva_kg:.3f} kg")
        parts.append(f"seção crítica {self.secao_critica_mm:.2f} mm ({self.secao_critica_in:.3f} in)")
        if self.is_cad:
            parts.append(
                "seção: override manual"
                if self.espessura_secao_mm is not None
                else f"seção: estimada (fator {self.fator_forma_secao:g}×V/A)"
            )
        return " • ".join(parts)

    def origin_label_pt(self) -> str:
        """Indicador curto de origem para a UI."""
        if self.source_type == "manual":
            return "Origem: entrada manual (geometria informada nos campos)"
        label = CAD_SOURCE_LABELS_PT.get(self.source_type, self.source_type.upper())
        if self.espessura_secao_mm is not None:
            text = f"Origem: override manual da seção crítica (base CAD {label})"
        else:
            text = f"Origem: calculado via CAD ({label})"
        if self.massa_override:
            text += " • massa: override manual"
        return text
