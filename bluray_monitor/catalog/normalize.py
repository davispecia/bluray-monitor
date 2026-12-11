"""Identificação de filmes a partir de títulos de anúncios (catálogo automático)."""
from __future__ import annotations

import re
from typing import List, Optional

from ..filters import contem_termo, normalizar

# palavras que descrevem a mídia/estado, não o filme
RUIDO = {
    "blu", "ray", "bluray", "blueray", "bd", "br", "4k", "uhd", "ultra", "hd", "2160p", "1080p", "full",
    "dvd", "lacrado", "lacrada", "original", "originais", "dublado", "dublada", "legendado", "legendada",
    "novo", "nova", "usado", "usada", "seminovo", "seminova", "edicao", "especial", "definitiva",
    "colecionador", "colecionadores", "steelbook", "importado", "importada", "nacional", "filme", "filmes",
    "disco", "discos", "digital", "luva", "slipcover", "slip", "envio", "imediato", "frete", "gratis",
    "versao", "audio", "portugues", "legenda", "legendas", "imp", "raro", "rara", "otimo", "estado",
    "perfeito", "excelente", "midia", "fisica", "fisico", "dolby", "atmos", "vision", "hdr", "hdr10",
    "remasterizado", "remasterizada", "remaster", "restaurado", "restaurada", "pt", "ptbr", "com", "sem",
    "lancamento", "unico", "unica", "oferta", "promocao", "anuncio", "patrocinado", "4kultrahd", "combo",
    "exclusivo", "exclusiva", "limitada", "limitado", "bom", "boa", "conservado", "conservada", "zero",
    "impecavel", "lindo", "linda", "otima", "raridade", "item", "unidade", "importacao",
}
STOP = {"o", "a", "os", "as", "de", "da", "do", "das", "dos", "e", "the", "of", "um", "uma", "em",
        "no", "na", "nos", "nas", "and", "to"}

TERMOS_4K = ["4k", "uhd", "ultra hd", "2160p"]
TERMOS_BLURAY = ["blu ray", "bluray", "blueray", "bd"]

# itens que aparecem nas buscas mas não são filmes
NAO_FILME = [
    "tv", "televisao", "projetor", "player", "reprodutor", "leitor", "controle", "cabo", "hdmi", "smart",
    "polegadas", "ps3", "ps4", "ps5", "playstation", "xbox", "nintendo", "switch", "jogo", "livro", "cd",
    "vinil", "lp", "case vazio", "caixa vazia", "estojo vazio", "poster", "camiseta", "adaptador",
    "suporte", "receiver", "soundbar", "home theater", "gravador", "drive", "webcam", "camera",
    "luminaria", "abajur", "monitor", "notebook", "celular", "fone", "caixa de som", "antena",
    "case para", "capa para", "caixa para", "estojo para", "estojos", "cases", "protetor", "organizador",
]

# selos especializados cujos 4K são sempre oficiais (piratas imitam estúdios grandes, não estes)
SELOS_4K = [
    "criterion", "arrow", "scream factory", "shout factory", "kino lorber", "paramount presents",
    "a24", "88 films", "vinegar syndrome", "imprint", "umbrella", "second sight", "eureka",
    "severin", "radiance", "indicator", "powerhouse", "blue underground", "mondo macabro",
    "versatil", "obras primas", "colecao 4k versatil",
]


def selo_oficial(titulo: str) -> Optional[str]:
    for selo in SELOS_4K:
        if contem_termo(titulo, selo):
            return selo
    return None

# nomes de edição (importados) que atrapalham a busca no TMDb
EDICAO_RE = re.compile(
    r"\b(\d+(st|nd|rd|th)\s+anniversary(\s+edition)?|anniversary\s+edition|"
    r"(ultimate\s+)?collector'?s\s+edition|limited\s+edition|special\s+edition|deluxe\s+edition|"
    r"steelbook\s+edition|director'?s\s+cut|theatrical\s+cut|extended\s+(edition|cut)|"
    r"(4k\s+)?remaster(ed)?|mediabook|limitiertes?|iconart\s*\w*|iconic\s+moments|"
    r"amazon\s+exclusive|exclusive|with\s+digital(\s+code)?|\+\s*digital(\s+code)?|"
    r"paramount\s+pictures\s+home\s+entertainment|warner\s+bros\.?(\s+home\s+entertainment)?|"
    r"universal\s+pictures(\s+home\s+entertainment)?|sony\s+pictures(\s+home\s+entertainment)?|"
    r"lionsgate|walt\s+disney\s+studios(\s+home\s+entertainment)?)\b",
    re.I,
)

PREFIXO_PATROCINADO = re.compile(r"^\s*an[uú]ncio patrocinado\s*[–-]\s*", re.I)


def limpar_titulo(titulo: str) -> str:
    return PREFIXO_PATROCINADO.sub("", titulo or "").strip()


def detectar_formato(titulo: str) -> Optional[str]:
    if any(contem_termo(titulo, t) for t in TERMOS_4K):
        return "4k"
    if any(contem_termo(titulo, t) for t in TERMOS_BLURAY):
        return "1080p"
    return None


def eh_nao_filme(titulo: str) -> Optional[str]:
    for t in NAO_FILME:
        if contem_termo(titulo, t):
            return t
    return None


def _palavras_relevantes(titulo: str) -> List[str]:
    t = limpar_titulo(titulo)
    t = re.sub(r"[\[(][^\])]*[\])]", " ", t)  # [Blu-ray], (importado), (4K UHD)...
    t = re.sub(r"\b\d+\s*discos?\b", " ", t, flags=re.I)
    t = re.sub(r"\bem (muito )?(bom|ótimo|otimo|perfeito|excelente) estado\b", " ", t, flags=re.I)
    t = re.sub(r"\b(19[0-9]\d|20[0-3]\d)\b", " ", t)  # anos; "2049" (Blade Runner) fica
    t = EDICAO_RE.sub(" ", t)
    saida = []
    for palavra in re.findall(r"[\wÀ-ÿ']+", t):
        n = normalizar(palavra).replace(" ", "")
        if n and n not in RUIDO:
            saida.append((palavra, n))
    return saida


def chave_filme(titulo: str) -> str:
    """Chave estável para agrupar anúncios do mesmo filme entre lojas."""
    return " ".join(n for _, n in _palavras_relevantes(titulo) if n not in STOP)


def titulo_exibicao(titulo: str) -> str:
    palavras = [p for p, _ in _palavras_relevantes(titulo)]
    texto = " ".join(palavras).strip(" -|:")
    return texto[:1].upper() + texto[1:] if texto else limpar_titulo(titulo)
