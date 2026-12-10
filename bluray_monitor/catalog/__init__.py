"""Catálogo canônico de filmes lançados em disco (fonte da verdade) e normalização de títulos."""
from .normalize import (
    chave_filme, detectar_formato, eh_nao_filme, limpar_titulo, titulo_exibicao,
)

__all__ = ["chave_filme", "detectar_formato", "eh_nao_filme", "limpar_titulo", "titulo_exibicao"]
