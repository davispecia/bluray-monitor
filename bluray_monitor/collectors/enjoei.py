"""Coletor do Enjoei (usados) via Playwright, lendo a página de busca."""
from __future__ import annotations

import logging
from typing import Dict, List, Optional
from urllib.parse import quote_plus

from ..config import Settings
from ..models import Anuncio, Filme
from .base import Coletor, Navegador, parse_preco

log = logging.getLogger(__name__)

# O HTML do Enjoei muda com frequência: em vez de classes CSS, pegamos todo link de
# produto (/p/...) e lemos o texto do "card" que o contém.
JS_BUSCA = """
() => {
  const out = [];
  const vistos = new Set();
  for (const a of document.querySelectorAll('a[href*="/p/"]')) {
    const href = a.href.split('?')[0];
    if (vistos.has(href)) continue;
    let card = a;
    for (let i = 0; i < 6 && card.parentElement; i++) {
      if (/R\\$\\s?\\d/.test(card.innerText || '')) break;
      card = card.parentElement;
    }
    const texto = (card.innerText || '').trim();
    const img = card.querySelector('img');
    const titulo = a.getAttribute('title') || a.getAttribute('aria-label') ||
                   (img && img.getAttribute('alt')) ||
                   texto.split('\\n').find(l => l.trim() && !/R\\$/.test(l)) || '';
    const preco = (texto.match(/R\\$\\s?[\\d.]+(,\\d{2})?/) || [null])[0];
    if (!preco || !titulo) continue;
    vistos.add(href);
    out.push({url: href, titulo: titulo.trim(), preco, texto});
  }
  return out.slice(0, 40);
}
"""


class EnjoeiColetor(Coletor):
    nome = "enjoei"
    usa_navegador = True

    def __init__(self, settings: Settings, navegador: Navegador):
        super().__init__(settings)
        self.nav = navegador

    def _pagina(self, consulta: str, pagina: int = 1) -> List[Anuncio]:
        url = f"https://www.enjoei.com.br/s?q={quote_plus(consulta)}"
        if pagina > 1:
            url += f"&page={pagina}"
        page = self.nav.pagina()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_selector('a[href*="/p/"]', timeout=12000)
            except Exception:  # noqa: BLE001 - busca lenta ou sem resultados
                log.debug("Enjoei: busca lenta ou sem resultados para '%s' p.%d", consulta, pagina)
            page.mouse.wheel(0, 2500)
            page.wait_for_timeout(1500)
            itens = page.evaluate(JS_BUSCA)
        finally:
            page.close()
        out = []
        for it in itens:
            preco = parse_preco(it["preco"])
            if preco:
                out.append(Anuncio(
                    loja="Enjoei", titulo=it["titulo"], preco=preco, url=it["url"],
                    # o Enjoei só mostra o frete no checkout (depende do CEP): usamos uma estimativa
                    frete=self.settings.frete_estimado_enjoei,
                    condicao="usado",
                    extra={"frete_estimado": True},
                ))
        return out

    def coletar(self, filme: Filme) -> List[Anuncio]:
        anuncios: Dict[str, Anuncio] = {}
        for consulta in filme.consultas():
            for a in self._pagina(consulta):
                anuncios.setdefault(a.url, a)
            self.pausa()
        return list(anuncios.values())

    def buscar_titulo(self, nome: str) -> Optional[List[Anuncio]]:
        return self._pagina(f"{nome} blu-ray")

    def descobrir(self) -> List[Anuncio]:
        vistos: Dict[str, Anuncio] = {}
        for consulta in self.settings.descoberta_enjoei:
            for pagina in range(1, self.settings.paginas_enjoei + 1):
                itens = self._pagina(consulta, pagina)
                novos = [a for a in itens if a.url not in vistos]
                for a in novos:
                    vistos[a.url] = a
                log.info("[enjoei] '%s' p.%d: %d itens (%d novos)", consulta, pagina, len(itens), len(novos))
                self.pausa()
                if not novos:
                    break
        return list(vistos.values())
