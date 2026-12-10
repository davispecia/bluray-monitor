"""CLI: python -m bluray_monitor {run,historico,testar-telegram}"""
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
    arquivo = RotatingFileHandler(RAIZ / "logs" / "monitor.log", maxBytes=2_000_000, backupCount=3,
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


def main(argv=None) -> int:
    load_dotenv(RAIZ / ".env")
    p = argparse.ArgumentParser(prog="bluray_monitor", description="Monitor de preços de Blu-rays no Brasil")
    p.add_argument("--wishlist", default=str(RAIZ / "wishlist.yaml"))
    p.add_argument("--db", default=str(RAIZ / "data" / "precos.db"))
    p.add_argument("-v", "--verbose", action="store_true", help="mostra anúncios descartados e o motivo")
    sub = p.add_subparsers(dest="cmd")

    run = sub.add_parser("run", help="coleta preços e dispara alertas")
    run.add_argument("--lojas", default=",".join(LOJAS), help=f"subconjunto de: {','.join(LOJAS)}")
    run.add_argument("--dry-run", action="store_true", help="não grava histórico nem envia Telegram")

    hist = sub.add_parser("historico", help="mostra o histórico de um filme")
    hist.add_argument("termo")
    hist.add_argument("-n", type=int, default=30)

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
                print(f"{r['data_coleta']}  {brl(r['total']):>12}  {r['loja']:<14} {r['titulo_anuncio'][:70]}")
            return 0

        lojas = [x.strip() for x in getattr(args, "lojas", ",".join(LOJAS)).split(",") if x.strip()]
        invalidas = set(lojas) - set(LOJAS)
        if invalidas:
            p.error(f"lojas inválidas: {', '.join(invalidas)}")
        cfg = config_mod.carregar(Path(args.wishlist))
        executar(cfg, db, lojas, dry_run=getattr(args, "dry_run", False))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
