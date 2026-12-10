"""Filtro antipirataria e de compatibilidade (título/formato)."""
from __future__ import annotations

import re
import unicodedata
from typing import List, Optional

from .config import Settings
from .models import Anuncio, Filme

STOPWORDS = {
    "the", "and", "for", "with", "que", "nao", "das", "dos", "uma", "para", "por",
    "com", "sem", "del", "los", "las", "les", "aos",
}
TERMOS_4K = ["4k", "uhd", "ultra hd", "2160p"]
TERMOS_BLURAY = ["blu ray", "bluray", "bd"]


def normalizar(texto: str) -> str:
    """minúsculas, sem acento, só [a-z0-9] separados por um espaço."""
    t = unicodedata.normalize("NFKD", texto or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def contem_termo(texto: str, termo: str) -> bool:
    """Busca `termo` como palavra/expressão inteira (após normalização)."""
    t = normalizar(termo)
    if not t:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", normalizar(texto)) is not None


def tokens_relevantes(nome: str) -> List[str]:
    return [w for w in normalizar(nome).split() if len(w) > 2 and w not in STOPWORDS]


def corresponde_ao_filme(titulo_anuncio: str, filme: Filme) -> bool:
    palavras = set(normalizar(titulo_anuncio).split())
    nomes = [filme.titulo_pt, filme.titulo_original or "", *filme.aliases]
    for nome in nomes:
        toks = tokens_relevantes(nome)
        if toks and all(t in palavras for t in toks):
            return True
    return False


def formato_compativel(titulo_anuncio: str, formato: str) -> bool:
    tem_4k = any(contem_termo(titulo_anuncio, t) for t in TERMOS_4K)
    tem_bd = any(contem_termo(titulo_anuncio, t) for t in TERMOS_BLURAY)
    if formato == "4k":
        return tem_4k
    # 1080p: aceita Blu-ray comum (ou edições 4K que trazem o Blu-ray junto), mas não DVD puro
    so_dvd = contem_termo(titulo_anuncio, "dvd") and not tem_bd
    return (tem_bd or tem_4k) and not so_dvd


def motivo_pirataria(anuncio: Anuncio, s: Settings, fora_de_catalogo: bool = False) -> Optional[str]:
    """Regras que valem para qualquer anúncio: blacklist, termos suspeitos, estoque suspeito."""
    texto = f"{anuncio.titulo} {anuncio.observacao or ''}"

    vendedor = normalizar(anuncio.vendedor or "")
    for bl in s.vendedores_blacklist:
        nbl = normalizar(bl)
        if nbl and (nbl == vendedor or nbl.replace(" ", "") == vendedor.replace(" ", "")
                    or contem_termo(texto, bl)):
            return f"vendedor na blacklist ({bl})"

    for termo in s.termos_proibidos:
        if contem_termo(texto, termo):
            return f"termo suspeito: '{termo}'"

    if (
        fora_de_catalogo
        and anuncio.condicao == "novo"
        and anuncio.quantidade_disponivel is not None
        and anuncio.quantidade_disponivel > s.max_unidades_novo_fora_catalogo
    ):
        return (f"'novo' com {anuncio.quantidade_disponivel} unidades de título fora de catálogo "
                "(provável cópia)")

    if anuncio.preco <= 0:
        return "preço inválido"
    return None


def motivo_descarte_geral(anuncio: Anuncio, s: Settings) -> Optional[str]:
    """Para anúncios da varredura geral (o filme ainda não é conhecido)."""
    from .catalog.normalize import detectar_formato, eh_nao_filme

    motivo = motivo_pirataria(anuncio, s)
    if motivo:
        return motivo
    termo = eh_nao_filme(anuncio.titulo)
    if termo:
        return f"não é filme ('{termo}')"
    if detectar_formato(anuncio.titulo) is None:
        return "sem formato Blu-ray/4K no título"
    if contem_termo(anuncio.titulo, "dvd") and not formato_compativel(anuncio.titulo, "1080p"):
        return "DVD"
    return None


def motivo_descarte(anuncio: Anuncio, filme: Filme, s: Settings) -> Optional[str]:
    """Para anúncios das buscas de prioridades (filme conhecido)."""
    motivo = motivo_pirataria(anuncio, s, filme.fora_de_catalogo)
    if motivo:
        return motivo

    if anuncio.cadastrado:  # URL/ASIN escolhido a dedo: confia no título/formato
        return None

    texto = f"{anuncio.titulo} {anuncio.observacao or ''}"
    for termo in filme.excluir:
        if contem_termo(texto, termo):
            return f"termo excluído para este filme: '{termo}'"

    if not formato_compativel(anuncio.titulo, filme.formato):
        return f"formato incompatível com {filme.formato}"

    if not corresponde_ao_filme(anuncio.titulo, filme):
        return "título não corresponde ao filme"

    return None
