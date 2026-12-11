"""Popula e atualiza o catálogo canônico.

    python -m bluray_monitor.catalog.sync --seed-4k            # lista de filmes com 4K UHD oficial
    python -m bluray_monitor.catalog.sync --seed-tmdb          # filmes mais votados/bem avaliados (TMDb)
    python -m bluray_monitor.catalog.sync --detalhes 200       # idiomas/dublagem/legendas das edições
    python -m bluray_monitor.catalog.sync --resolver-pendentes 200
    python -m bluray_monitor.catalog.sync --resumo

O 4K oficial vem de varejo oficial (buscas de 4K UHD na Amazon EUA e Brasil) e das datas de
lançamento físico do TMDb (quando TMDB_API_KEY está definido). Marketplaces (Mercado Livre,
Enjoei) nunca contam como evidência de 4K, porque é lá que aparecem os BD-R piratas.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv

from .. import config as config_mod
from ..collectors import AmazonColetor, Cambio, Navegador
from ..db import Database
from .normalize import detectar_formato, eh_nao_filme
from .resolver import Resolver

log = logging.getLogger(__name__)
RAIZ = Path(__file__).resolve().parents[2]


def seed_4k(db: Database, s, paginas: int) -> dict:
    nav = Navegador(s)
    amazon = AmazonColetor(s, nav, Cambio(s.cambio_usd_brl_fallback))
    resolver = Resolver(db, max_externas=100_000)
    stats = {"anuncios": 0, "4k": 0}
    try:
        for b in s.seed_4k_buscas:
            for a in amazon.varrer([b], paginas):
                stats["anuncios"] += 1
                if detectar_formato(a.titulo) != "4k" or eh_nao_filme(a.titulo):
                    continue
                fid = resolver.resolver(a.titulo)
                if fid is None:
                    continue
                db.marcar_4k(fid, a.loja)
                db.registrar_edicao(fid, a.loja, a.extra.get("asin") or a.url, a.url, "4k", a.titulo)
                stats["4k"] += 1
    finally:
        nav.fechar()
    stats["externas"] = resolver.externas
    return stats


LISTAS_TMDB = [
    # (caminho, parâmetros, páginas de 20 filmes)
    ("/discover/movie", {"sort_by": "vote_count.desc"}, 60),                       # os mais conhecidos
    ("/movie/top_rated", {}, 30),                                                 # os mais bem avaliados
    ("/discover/movie", {"sort_by": "vote_count.desc", "with_origin_country": "BR"}, 8),  # nacionais
]


def seed_tmdb(db: Database, escala: float = 1.0) -> dict:
    """Põe no catálogo os filmes mais conhecidos e mais bem avaliados do TMDb.

    Sem isso o catálogo só tem o que a varredura genérica das lojas encontrou; com isso o rodízio
    de buscas por título passa a procurar cada um deles (ex.: a trilogia do Senhor dos Anéis).
    """
    resolver = Resolver(db)
    if not resolver.tmdb.ativo:
        raise SystemExit("defina TMDB_API_KEY no .env")
    stats = {"lidos": 0, "novos": 0}
    antes = db.resumo()["filmes"]
    for caminho, params, paginas in LISTAS_TMDB:
        for pagina in range(1, max(1, int(paginas * escala)) + 1):
            res = resolver.tmdb._get(caminho, language="pt-BR", page=pagina, include_adult="false", **params)
            for m in res.get("results", []):
                stats["lidos"] += 1
                resolver.registrar_info({
                    "tmdb_id": m["id"],
                    "titulo_ptbr": m.get("title"),
                    "titulo_original": m.get("original_title"),
                    "ano": int(m["release_date"][:4]) if m.get("release_date") else None,
                })
            if pagina >= res.get("total_pages", 0):
                break
    stats["novos"] = db.resumo()["filmes"] - antes
    return stats


def detalhes(db: Database, s, limite: int) -> int:
    nav = Navegador(s)
    amazon = AmazonColetor(s, nav, None)
    n = 0
    try:
        for e in db.edicoes_sem_detalhe(limite):
            d = amazon.detalhar(e["url"])
            if d is None:
                break
            db.salvar_detalhe_edicao(e["id"], d)
            n += 1
            amazon.pausa()
    finally:
        nav.fechar()
    return n


def main(argv=None) -> int:
    load_dotenv(RAIZ / ".env")
    p = argparse.ArgumentParser(prog="bluray_monitor.catalog.sync")
    p.add_argument("--config", default=str(RAIZ / "config.yaml"))
    p.add_argument("--db", default=str(RAIZ / "data" / "precos.db"))
    p.add_argument("--seed-4k", action="store_true", help="importa os filmes com 4K UHD oficial")
    p.add_argument("--seed-tmdb", action="store_true", help="importa os filmes mais conhecidos do TMDb")
    p.add_argument("--paginas", type=int, help="páginas por busca no seed (padrão: seed_4k_paginas)")
    p.add_argument("--detalhes", type=int, metavar="N", help="lê idiomas de N edições pendentes")
    p.add_argument("--resolver-pendentes", type=int, metavar="N",
                   help="tenta vincular N filmes provisórios ao TMDb/Wikidata")
    p.add_argument("--resumo", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    s = config_mod.carregar(Path(args.config)).settings
    db = Database(args.db)
    try:
        if args.seed_4k:
            print("seed 4K:", seed_4k(db, s, args.paginas or s.seed_4k_paginas))
        if args.seed_tmdb:
            print("seed TMDb:", seed_tmdb(db))
        if args.resolver_pendentes:
            print("provisórios resolvidos:", Resolver(db).resolver_provisorios(args.resolver_pendentes))
        if args.detalhes:
            print("edições detalhadas:", detalhes(db, s, args.detalhes))
        print("catálogo:", db.resumo())
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
