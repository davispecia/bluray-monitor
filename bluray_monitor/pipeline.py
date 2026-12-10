"""Orquestra uma execução: coleta -> filtro -> histórico -> alertas."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Dict, List, Sequence

from .alerts import Telegram, brl, formatar_mensagem, motivos_alerta
from .collectors import AmazonColetor, Cambio, Coletor, EnjoeiColetor, MercadoLivreColetor, Navegador
from .config import Config
from .db import Database
from .filters import motivo_descarte
from .models import Anuncio

log = logging.getLogger(__name__)

LOJAS = ("mercadolivre", "amazon", "enjoei")


def executar(cfg: Config, db: Database, lojas: Sequence[str] = LOJAS, dry_run: bool = False) -> Dict[str, int]:
    s = cfg.settings
    data_coleta = datetime.now().isoformat(timespec="seconds")
    hoje = data_coleta[:10]
    db.sincronizar_filmes(cfg.filmes)

    navegador = Navegador(s)
    coletores: List[Coletor] = []
    if "mercadolivre" in lojas:
        coletores.append(MercadoLivreColetor(s))
    if "amazon" in lojas:
        coletores.append(AmazonColetor(s, navegador, Cambio(s.cambio_usd_brl_fallback)))
    if "enjoei" in lojas:
        coletores.append(EnjoeiColetor(s, navegador))

    telegram = Telegram()
    resumo = {"anuncios_validos": 0, "descartados": 0, "alertas": 0}
    try:
        for filme in cfg.filmes:
            stats = db.estatisticas(filme.id, data_coleta, s.janela_media_dias)
            validos: List[Anuncio] = []
            for c in coletores:
                try:
                    brutos = c.coletar(filme)
                except Exception:  # noqa: BLE001 - uma loja falhando não derruba as outras
                    log.exception("[%s] falha coletando %s", c.nome, filme)
                    continue
                aceitos = []
                for a in brutos:
                    motivo = motivo_descarte(a, filme, s)
                    if motivo:
                        resumo["descartados"] += 1
                        log.debug("[%s] descartado (%s): %s", c.nome, motivo, a.titulo)
                    else:
                        aceitos.append(a)
                try:
                    c.enriquecer(aceitos)
                except Exception:  # noqa: BLE001
                    log.exception("[%s] falha ao enriquecer anúncios", c.nome)
                log.info("[%s] %s: %d válidos de %d", c.nome, filme, len(aceitos), len(brutos))
                validos.extend(aceitos)

            # mesmo anúncio vindo de duas buscas: fica uma vez só
            validos = list({a.url: a for a in validos}.values())
            if not dry_run:
                db.inserir_historico(filme.id, validos, data_coleta)
            resumo["anuncios_validos"] += len(validos)

            if not validos:
                log.info("%s: nenhum anúncio válido", filme)
                continue
            validos.sort(key=lambda a: a.total)
            log.info("%s: melhor preço %s (%s)", filme, brl(validos[0].total), validos[0].loja)

            enviados = 0
            for a in validos:
                motivos = motivos_alerta(a.total, filme, stats, s)
                if not motivos:
                    break  # lista ordenada: os próximos são mais caros
                if db.alerta_ja_enviado(filme.id, a.url, hoje):
                    continue
                msg = formatar_mensagem(filme, a, motivos)
                if dry_run or not telegram.configurado:
                    print("\n--- ALERTA ---\n" + msg)
                elif telegram.enviar(msg):
                    db.registrar_alerta(filme.id, a.url, motivos, a.total, hoje)
                resumo["alertas"] += 1
                enviados += 1
                if enviados >= s.max_alertas_por_filme:
                    break
    finally:
        navegador.fechar()

    log.info("execução concluída: %s", resumo)
    return resumo
