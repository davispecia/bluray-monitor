"""CLI: python -m bluray_monitor {run,painel,catalogo,historico,testar-telegram}"""
from __future__ import annotations

import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from dotenv import load_dotenv

from . import config as config_mod
from .alerts import Telegram, brl
from .db import Database
from .pipeline import LOJAS, executar

RAIZ = Path(__file__).resolve().parent.parent


def _logging(verbose: bool) -> None:
    (RAIZ / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    arquivo = RotatingFileHandler(RAIZ / "logs" / "monitor.log", maxBytes=5_000_000, backupCount=3,
                                  encoding="utf-8")
    arquivo.setFormatter(fmt)
    arquivo.setLevel(logging.DEBUG)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.handlers[:] = [arquivo, console]
    for ruidoso in ("urllib3", "asyncio"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)


def _preco(v) -> str:
    return brl(v) if v is not None else "—"


def main(argv=None) -> int:
    load_dotenv(RAIZ / ".env")
    p = argparse.ArgumentParser(prog="bluray_monitor", description="Monitor de preços de Blu-rays no Brasil")
    p.add_argument("--config", default=str(RAIZ / "config.yaml"))
    p.add_argument("--db", default=str(RAIZ / "data" / "precos.db"))
    p.add_argument("-v", "--verbose", action="store_true", help="mostra anúncios descartados e o motivo")
    sub = p.add_subparsers(dest="cmd")

    run = sub.add_parser("run", help="varre as lojas, grava o histórico e envia ofertas")
    run.add_argument("--lojas", default=",".join(LOJAS), help=f"subconjunto de: {','.join(LOJAS)}")
    run.add_argument("--dry-run", action="store_true", help="não grava histórico nem envia Telegram")
    run.add_argument("--sem-varredura", action="store_true", help="só as prioridades do config.yaml")

    cat = sub.add_parser("catalogo", help="lista o catálogo canônico com os menores preços")
    cat.add_argument("busca", nargs="?")
    cat.add_argument("--4k", dest="so_4k", action="store_true", help="só filmes com 4K oficial")
    cat.add_argument("-n", type=int, default=40)

    hist = sub.add_parser("historico", help="mostra o histórico de um filme")
    hist.add_argument("termo")
    hist.add_argument("-n", type=int, default=30)

    pn = sub.add_parser("painel", help="gera data/painel.html (busca, filtros, ordenação) e abre no navegador")
    pn.add_argument("--nao-abrir", action="store_true")

    sub.add_parser("testar-telegram", help="envia uma mensagem de teste")

    args = p.parse_args(argv)
    _logging(args.verbose)
    cmd = args.cmd or "run"

    if cmd == "testar-telegram":
        t = Telegram()
        if not t.configurado:
            print("Defina TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID no .env")
            return 1
        ok = t.enviar("✅ bluray-monitor conectado!")
        print("enviado" if ok else "falhou (veja logs/monitor.log)")
        return 0 if ok else 1

    db = Database(args.db)
    try:
        if cmd == "historico":
            rows = db.historico(args.termo, args.n)
            if not rows:
                print("nada encontrado")
            for r in rows:
                print(f"{r['data_coleta']}  {brl(r['total']):>12}  {r['formato']:<5} {r['condicao']:<5} "
                      f"{r['loja']:<13} {r['titulo_anuncio'][:60]}")
            return 0

        if cmd == "painel":
            from . import painel
            destino = painel.gerar(db, config_mod.carregar(Path(args.config)).settings,
                                   Path(args.db).with_name("painel.html"))
            print(f"painel: {destino}")
            if not args.nao_abrir:
                import webbrowser
                webbrowser.open(destino.resolve().as_uri())
            return 0

        if cmd == "catalogo":
            print(f"{db.resumo()}\n")
            for r in db.catalogo(args.so_4k, args.busca, args.n):
                nome = r["titulo_ptbr"] or r["titulo_original"] or "?"
                if r["titulo_original"] and r["titulo_original"] != r["titulo_ptbr"]:
                    nome += f" / {r['titulo_original']}"
                marcas = ("4K " if r["tem_4k_oficial"] else "   ") + ("✓" if r["resolvido"] else "?")
                ptbr = f" PT-BR:{r['ptbr']}" if r["ptbr"] else ""
                print(f"{marcas} {nome[:55]:<55} {r['ano'] or '':<5} 4K {_preco(r['min_4k']):>11}  "
                      f"BD {_preco(r['min_1080p']):>11}  ({r['anuncios']} preços){ptbr}")
            return 0

        lojas = [x.strip() for x in args.lojas.split(",") if x.strip()] if cmd == "run" else list(LOJAS)
        invalidas = set(lojas) - set(LOJAS)
        if invalidas:
            p.error(f"lojas inválidas: {', '.join(invalidas)}")
        cfg = config_mod.carregar(Path(args.config))
        executar(cfg, db, lojas, dry_run=getattr(args, "dry_run", False),
                 descoberta=False if getattr(args, "sem_varredura", False) else None)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
