"""Estruturas de dados compartilhadas."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Filme:
    """Um item da wishlist (espelhado na tabela filmes_monitorados)."""

    titulo_pt: str
    formato: str  # "1080p" ou "4k"
    preco_alvo: Optional[float] = None
    titulo_original: Optional[str] = None
    fora_de_catalogo: bool = False
    aliases: List[str] = field(default_factory=list)
    excluir: List[str] = field(default_factory=list)
    busca: Optional[str] = None
    amazon: List[str] = field(default_factory=list)
    id: Optional[int] = None
    chave: Optional[str] = None
    prioridade: bool = True  # False = filme achado pela descoberta

    def consultas(self) -> List[str]:
        """Termos de busca usados nas lojas (PT e título original)."""
        sufixo = "4k" if self.formato == "4k" else "blu-ray"
        bases = [self.busca or self.titulo_pt]
        if self.titulo_original and self.titulo_original.lower() != bases[0].lower():
            bases.append(self.titulo_original)
        return [f"{b} {sufixo}" for b in bases]

    def __str__(self) -> str:
        return f"{self.titulo_pt} [{self.formato.upper()}]"


@dataclass
class Anuncio:
    """Um anúncio encontrado em alguma loja."""

    loja: str
    titulo: str
    preco: float
    url: str
    frete: Optional[float] = None  # None = desconhecido / a calcular
    condicao: Optional[str] = None  # "novo" | "usado"
    vendedor: Optional[str] = None
    quantidade_disponivel: Optional[int] = None
    cadastrado: bool = False  # URL/ASIN cadastrado manualmente -> pula checagem de título
    observacao: Optional[str] = None
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def total(self) -> float:
        return round(self.preco + (self.frete or 0.0), 2)
