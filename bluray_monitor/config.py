"""Leitura do config.yaml."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List

import yaml

from .models import Filme

FORMATOS_VALIDOS = {"1080p", "4k"}

TERMOS_PROIBIDOS_PADRAO = [
    "personalizado", "personalizada", "bd-r", "bdr", "bd r", "menu oficial",
    "box azul", "printada", "printado", "gravado", "réplica", "replica",
    "dvd-r", "dvdr",
]


@dataclass
class Settings:
    # filtros
    termos_proibidos: List[str] = field(default_factory=lambda: list(TERMOS_PROIBIDOS_PADRAO))
    vendedores_blacklist: List[str] = field(default_factory=lambda: ["4KULTRAHD"])
    max_unidades_novo_fora_catalogo: int = 10

    # descoberta (varredura geral das lojas)
    descoberta_ativa: bool = True
    descoberta_amazon: List[Dict[str, str]] = field(default_factory=lambda: [
        {"busca": "blu-ray"},
        {"busca": "blu-ray", "ordem": "price-asc-rank"},
        {"busca": "blu-ray", "ordem": "date-desc-rank"},
        {"busca": "blu-ray dublado"},
        {"busca": "blu-ray filme legendado"},
        {"busca": "box blu-ray coleção"},
        {"busca": "steelbook blu-ray"},
        {"busca": "4k ultra hd"},
        {"busca": "4k ultra hd", "ordem": "price-asc-rank"},
        {"busca": "4k uhd dublado"},
    ])
    descoberta_enjoei: List[str] = field(default_factory=lambda: [
        "blu-ray", "bluray", "blu ray filme", "blu-ray lacrado", "box blu-ray", "steelbook", "bluray 4k", "4k uhd"])
    descoberta_mercadolivre: List[str] = field(default_factory=lambda: ["blu-ray", "4k uhd blu-ray"])
    paginas_amazon: int = 10
    paginas_enjoei: int = 20
    paginas_mercadolivre: int = 10
    # rodízio: a cada execução, busca N filmes do catálogo pelo nome em cada loja
    buscas_por_titulo: Dict[str, int] = field(default_factory=lambda: {"amazon": 60, "enjoei": 100, "mercadolivre": 60})
    frete_estimado_enjoei: float = 20.0      # o Enjoei só mostra o frete no checkout

    # catálogo canônico
    max_resolucoes_externas: int = 300       # consultas TMDb/Wikidata por execução
    detalhes_por_execucao: int = 20          # páginas de edição lidas (idiomas) por execução
    verificacoes_4k_por_execucao: int = 15   # 4K de marketplace fora do catálogo conferidos na Amazon
    seed_4k_buscas: List[Dict[str, str]] = field(default_factory=lambda: [
        {"busca": "4k ultra hd", "dominio": "com"},
        {"busca": "4k uhd blu-ray", "dominio": "com", "ordem": "date-desc-rank"},
        {"busca": "4k ultra hd steelbook", "dominio": "com"},
        {"busca": "4k ultra hd criterion", "dominio": "com"},
        {"busca": "4k ultra hd", "dominio": "com.br"},
        {"busca": "4k uhd", "dominio": "com.br", "ordem": "date-desc-rank"},
    ])
    seed_4k_paginas: int = 20
    bloquear_4k_nao_oficial: bool = True     # "4K" de filme sem 4K oficial = BD-R pirata
    min_catalogo_4k_para_bloquear: int = 300  # só bloqueia depois do seed (--seed-4k)
    lojas_sem_bloqueio_4k: List[str] = field(default_factory=lambda: ["Amazon BR", "Amazon Global"])

    # alvo de formato: filme com 4K oficial -> 4K; 1080p só como fallback
    fallback_1080p_se_4k_sem_ptbr: bool = True
    fallback_1080p_razao_preco: float = 2.0  # 1080p alerta se o 4K mais barato custar >= 2x

    # alertas
    teto_barato: Dict[str, float] = field(default_factory=lambda: {"1080p": 25.0, "4k": 100.0})
    queda_percentual_alerta: float = 25.0    # abaixo da mediana dos últimos N dias
    janela_media_dias: int = 30
    min_amostras_media: int = 3
    min_coletas_minima: int = 3
    max_ofertas_por_execucao: int = 25

    # lojas / navegador
    mercadolivre_categoria: str = "MLB1168"
    amazon_busca_automatica: bool = True
    cambio_usd_brl_fallback: float = 5.50
    delay_min_s: float = 2.0
    delay_max_s: float = 6.0
    headless: bool = True


@dataclass
class Config:
    settings: Settings
    filmes: List[Filme]  # prioridades (opcional)


def _filme(raw: dict, idx: int) -> Filme:
    try:
        formato = str(raw["formato"]).lower().replace(" ", "")
        formato = {"4kuhd": "4k", "uhd": "4k", "bluray": "1080p", "blu-ray": "1080p"}.get(formato, formato)
        if formato not in FORMATOS_VALIDOS:
            raise ValueError(f"formato inválido '{raw['formato']}' (use 1080p ou 4k)")
        return Filme(
            titulo_pt=str(raw["titulo_pt"]).strip(),
            titulo_original=(raw.get("titulo_original") or None),
            formato=formato,
            preco_alvo=float(raw["preco_alvo"]) if raw.get("preco_alvo") is not None else None,
            fora_de_catalogo=bool(raw.get("fora_de_catalogo", False)),
            aliases=[str(a) for a in raw.get("aliases") or []],
            excluir=[str(e) for e in raw.get("excluir") or []],
            busca=raw.get("busca") or None,
            amazon=[str(a).strip() for a in raw.get("amazon") or []],
        )
    except KeyError as e:
        raise ValueError(f"prioridade #{idx + 1} sem o campo obrigatório {e}") from e


def carregar(caminho: Path) -> Config:
    with open(caminho, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    cfg_raw = data.get("config") or {}
    desconhecidos = set(cfg_raw) - set(Settings.__dataclass_fields__)
    if desconhecidos:
        raise ValueError(f"chaves desconhecidas em config: {', '.join(sorted(desconhecidos))}")
    settings = Settings(**cfg_raw)
    brutos = data.get("prioridades") or data.get("filmes") or []
    filmes = [_filme(f, i) for i, f in enumerate(brutos)]
    if not filmes and not settings.descoberta_ativa:
        raise ValueError("sem prioridades e com descoberta desligada: nada para monitorar")
    return Config(settings=settings, filmes=filmes)
