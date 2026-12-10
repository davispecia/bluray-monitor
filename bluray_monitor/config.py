"""Leitura do wishlist.yaml."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import List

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
    termos_proibidos: List[str] = field(default_factory=lambda: list(TERMOS_PROIBIDOS_PADRAO))
    vendedores_blacklist: List[str] = field(default_factory=lambda: ["4KULTRAHD"])
    max_unidades_novo_fora_catalogo: int = 10
    queda_percentual_alerta: float = 20.0
    janela_media_dias: int = 30
    min_amostras_media: int = 3
    max_alertas_por_filme: int = 3
    mercadolivre_categoria: str = "MLB1168"
    amazon_busca_automatica: bool = True
    cambio_usd_brl_fallback: float = 5.50
    delay_min_s: float = 2.0
    delay_max_s: float = 6.0
    headless: bool = True


@dataclass
class Config:
    settings: Settings
    filmes: List[Filme]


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
            preco_alvo=float(raw["preco_alvo"]),
            fora_de_catalogo=bool(raw.get("fora_de_catalogo", False)),
            aliases=[str(a) for a in raw.get("aliases") or []],
            excluir=[str(e) for e in raw.get("excluir") or []],
            busca=raw.get("busca") or None,
            amazon=[str(a).strip() for a in raw.get("amazon") or []],
        )
    except KeyError as e:
        raise ValueError(f"filme #{idx + 1} do wishlist sem o campo obrigatório {e}") from e


def carregar(caminho: Path) -> Config:
    with open(caminho, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    cfg_raw = data.get("config") or {}
    conhecidos = Settings.__dataclass_fields__.keys()
    desconhecidos = set(cfg_raw) - set(conhecidos)
    if desconhecidos:
        raise ValueError(f"chaves desconhecidas em config: {', '.join(sorted(desconhecidos))}")
    settings = Settings(**cfg_raw)
    filmes = [_filme(f, i) for i, f in enumerate(data.get("filmes") or [])]
    if not filmes:
        raise ValueError("nenhum filme em 'filmes' no wishlist")
    return Config(settings=settings, filmes=filmes)
