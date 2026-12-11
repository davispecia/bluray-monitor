"""Infra comum dos coletores: interface, navegador Playwright, preços e câmbio."""
from __future__ import annotations

import logging
import random
import re
import time
from typing import List, Optional

import requests

from ..config import Settings
from ..models import Anuncio, Filme

log = logging.getLogger(__name__)

USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.1 Safari/605.1.15",
]


class Coletor:
    nome = "base"
    usa_navegador = False

    def __init__(self, settings: Settings):
        self.settings = settings

    def coletar(self, filme: Filme) -> List[Anuncio]:
        raise NotImplementedError

    def descobrir(self) -> List[Anuncio]:
        """Varredura geral da loja (sem lista de filmes)."""
        return []

    def enriquecer(self, anuncios: List[Anuncio]) -> None:
        """Chamado só com anúncios aprovados no filtro (ex.: cálculo de frete)."""

    def buscar_titulo(self, nome: str) -> Optional[List[Anuncio]]:
        """Busca um filme pelo nome (rodízio do catálogo). None = loja bloqueou."""
        return []

    def pausa(self) -> None:
        time.sleep(random.uniform(self.settings.delay_min_s, self.settings.delay_max_s))


def parse_preco(texto: Optional[str]) -> Optional[float]:
    """Converte 'R$ 1.234,56', '$1,234.56', '89,90', '1.299' em float."""
    if not texto:
        return None
    m = re.search(r"\d[\d.,]*", texto.replace("\xa0", " "))
    if not m:
        return None
    num = m.group(0).rstrip(".,")
    if "," in num and "." in num:
        dec = "," if num.rfind(",") > num.rfind(".") else "."
    elif "," in num:
        dec = "," if re.search(r",\d{1,2}$", num) else None
    elif "." in num:
        dec = "." if re.search(r"\.\d{1,2}$", num) else None
    else:
        dec = None
    if dec:
        inteiro, _, frac = num.rpartition(dec)
        inteiro = re.sub(r"[.,]", "", inteiro)
        return float(f"{inteiro}.{frac}")
    return float(re.sub(r"[.,]", "", num))


class Navegador:
    """Sessão Playwright (Chromium) compartilhada entre coletores; abre sob demanda."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._pw = None
        self._browser = None
        self._context = None

    def pagina(self):
        if self._context is None:
            from playwright.sync_api import sync_playwright

            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(
                headless=self.settings.headless,
                args=["--disable-blink-features=AutomationControlled"],
            )
            self._context = self._browser.new_context(
                user_agent=random.choice(USER_AGENTS),
                locale="pt-BR",
                timezone_id="America/Sao_Paulo",
                viewport={"width": random.choice([1366, 1440, 1536, 1920]), "height": 900},
                extra_http_headers={"Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.7,en;q=0.6"},
            )
            self._context.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
            )
        return self._context.new_page()

    def fechar(self) -> None:
        for obj in (self._context, self._browser):
            try:
                if obj:
                    obj.close()
            except Exception:  # noqa: BLE001
                pass
        if self._pw:
            self._pw.stop()
        self._pw = self._browser = self._context = None


class Cambio:
    """Cotação USD→BRL (AwesomeAPI, sem chave), com fallback do wishlist."""

    def __init__(self, fallback: float):
        self.fallback = fallback
        self._valor: Optional[float] = None

    def usd_brl(self) -> float:
        if self._valor is None:
            try:
                r = requests.get("https://economia.awesomeapi.com.br/json/last/USD-BRL", timeout=10)
                r.raise_for_status()
                self._valor = float(r.json()["USDBRL"]["ask"])
            except Exception as ex:  # noqa: BLE001
                log.warning("cotação USD indisponível (%s); usando fallback %.2f", ex, self.fallback)
                self._valor = self.fallback
        return self._valor
