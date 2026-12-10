"""Regras de alerta e envio via Telegram."""
from __future__ import annotations

import html
import logging
import os
from typing import List

import requests

from .config import Settings
from .db import Estatisticas
from .models import Anuncio, Filme

log = logging.getLogger(__name__)


def brl(v: float) -> str:
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def motivos_alerta(total: float, filme: Filme, stats: Estatisticas, s: Settings) -> List[str]:
    """Lista de motivos que disparam alerta para um preço total (produto + frete)."""
    motivos = []
    if total <= filme.preco_alvo:
        motivos.append(f"🎯 abaixo do preço-alvo ({brl(filme.preco_alvo)})")
    if stats.minimo is not None and total <= stats.minimo:
        motivos.append(f"📉 mínima histórica (anterior: {brl(stats.minimo)})")
    if (
        stats.media is not None
        and stats.amostras >= s.min_amostras_media
        and total <= stats.media * (1 - s.queda_percentual_alerta / 100)
    ):
        queda = (1 - total / stats.media) * 100
        motivos.append(
            f"🔻 {queda:.0f}% abaixo da média de {s.janela_media_dias} dias ({brl(stats.media)})"
        )
    return motivos


def formatar_mensagem(filme: Filme, a: Anuncio, motivos: List[str]) -> str:
    e = html.escape
    frete = (
        "frete grátis" if a.frete == 0
        else f"frete {brl(a.frete)}" if a.frete is not None
        else "frete a calcular"
    )
    linhas = [
        f"<b>💿 {e(str(filme))}</b>",
        f"<b>{brl(a.total)}</b> ({brl(a.preco)} + {frete}) — {e(a.loja)}",
        *[e(m) for m in motivos],
        "",
        f"<i>{e(a.titulo[:200])}</i>",
    ]
    detalhes = [x for x in (a.condicao, f"vendedor: {a.vendedor}" if a.vendedor else None) if x]
    if detalhes:
        linhas.append(e(" · ".join(detalhes)))
    linhas.append(f'<a href="{e(a.url, quote=True)}">Abrir anúncio</a>')
    return "\n".join(linhas)


class Telegram:
    def __init__(self) -> None:
        self.token = os.getenv("TELEGRAM_BOT_TOKEN")
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID")

    @property
    def configurado(self) -> bool:
        return bool(self.token and self.chat_id)

    def enviar(self, texto: str) -> bool:
        if not self.configurado:
            log.warning("TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID não definidos; alerta só no console")
            return False
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={
                    "chat_id": self.chat_id,
                    "text": texto,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": False,
                },
                timeout=20,
            )
            if r.ok:
                return True
            log.error("Telegram respondeu %s: %s", r.status_code, r.text[:300])
        except requests.RequestException as ex:
            log.error("falha ao enviar para o Telegram: %s", ex)
        return False
