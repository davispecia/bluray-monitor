"""Regras de "está barato" e envio via Telegram."""
from __future__ import annotations

import html
import logging
import os
from dataclasses import dataclass, field
from typing import List, Optional

import requests

from .config import Settings
from .db import Estatisticas, FilmeCanonico
from .models import Anuncio

log = logging.getLogger(__name__)

LIMITE_TELEGRAM = 3800


def brl(v: float) -> str:
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def motivos_alerta(total: float, formato: str, stats: Estatisticas, s: Settings,
                   preco_alvo: Optional[float] = None) -> List[str]:
    """Motivos que tornam este preço total (produto + frete) uma oportunidade."""
    motivos = []
    if preco_alvo is not None and total <= preco_alvo:
        motivos.append(f"🎯 abaixo do seu preço-alvo ({brl(preco_alvo)})")
    teto = s.teto_barato.get(formato)
    if teto is not None and total <= teto:
        motivos.append(f"💸 faixa de oportunidade ({formato.upper()} até {brl(teto)})")
    if stats.minimo is not None and stats.coletas >= s.min_coletas_minima and total < stats.minimo:
        motivos.append(f"📉 nova mínima histórica (antes {brl(stats.minimo)})")
    if (
        stats.mediana is not None
        and stats.amostras >= s.min_amostras_media
        and total <= stats.mediana * (1 - s.queda_percentual_alerta / 100)
    ):
        queda = (1 - total / stats.mediana) * 100
        motivos.append(f"🔻 {queda:.0f}% abaixo da mediana de {s.janela_media_dias} dias ({brl(stats.mediana)})")
    return motivos


def formato_alvo_permite(formato: str, filme: FilmeCanonico, ptbr: dict, melhor_4k: Optional[float],
                         total: float, s: Settings) -> bool:
    """Teto técnico: com 4K oficial o alvo é o 4K; o 1080p só entra como fallback."""
    if formato == "4k" or not filme.tem_4k_oficial:
        return True
    if s.fallback_1080p_se_4k_sem_ptbr and ptbr.get("4k") is not True:
        return True  # nenhuma edição 4K com PT-BR conhecida
    if melhor_4k is None or melhor_4k >= total * s.fallback_1080p_razao_preco:
        return True  # 4K sumiu ou está muito mais caro
    return False


@dataclass
class Oferta:
    filme: FilmeCanonico
    formato: str
    condicao: str
    anuncio: Anuncio
    motivos: List[str]
    idiomas: Optional[str] = None
    peso: float = field(default=0.0)


def _linha_oferta(o: Oferta) -> str:
    e = html.escape
    a = o.anuncio
    if a.frete == 0:
        frete = " com frete grátis"
    elif a.frete and a.extra.get("frete_estimado"):
        frete = f" ({brl(a.preco)} + ~{brl(a.frete)} de frete estimado)"
    elif a.frete:
        frete = f" ({brl(a.preco)} + {brl(a.frete)} de frete)"
    else:
        frete = " + frete (não informado)"
    fmt = "4K UHD" if o.formato == "4k" else "Blu-ray"
    partes = [
        f"💿 <b>{e(o.filme.nome)}</b> — {fmt}, {o.condicao}",
        f"<b>{brl(a.total)}</b>{frete} · {e(a.loja)}",
        e(" · ".join(o.motivos)),
    ]
    if o.idiomas:
        partes.append(f"🗣 {e(o.idiomas)}")
    partes.append(f'<a href="{e(a.url, quote=True)}">abrir anúncio</a>')
    return "\n".join(partes)


def mensagens_resumo(ofertas: List[Oferta]) -> List[str]:
    """Agrupa as ofertas em mensagens que cabem no limite do Telegram."""
    msgs, atual = [], f"🔥 <b>{len(ofertas)} oferta(s) de Blu-ray</b>\n"
    for o in ofertas:
        bloco = "\n" + _linha_oferta(o) + "\n"
        if len(atual) + len(bloco) > LIMITE_TELEGRAM:
            msgs.append(atual)
            atual = ""
        atual += bloco
    if atual.strip():
        msgs.append(atual)
    return msgs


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
                json={"chat_id": self.chat_id, "text": texto, "parse_mode": "HTML",
                      "disable_web_page_preview": True},
                timeout=20,
            )
            if r.ok:
                return True
            log.error("Telegram respondeu %s: %s", r.status_code, r.text[:300])
        except requests.RequestException as ex:
            log.error("falha ao enviar para o Telegram: %s", ex)
        return False
