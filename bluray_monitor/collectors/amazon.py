"""Coletor Amazon BR / Amazon Global (amazon.com) via Playwright."""
from __future__ import annotations

import logging
import re
from typing import List, Optional, Tuple
from urllib.parse import quote_plus

from ..config import Settings
from ..models import Anuncio, Filme
from .base import Cambio, Coletor, Navegador, parse_preco

log = logging.getLogger(__name__)

ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")

JS_PRODUTO = """
() => {
  const txt = (sel) => { const el = document.querySelector(sel); return el ? el.innerText.trim() : null; };
  const first = (sels) => { for (const s of sels) { const v = txt(s); if (v) return v; } return null; };
  return {
    titulo: txt('#productTitle'),
    preco: first([
      '#corePrice_feature_div .a-price .a-offscreen',
      '#corePriceDisplay_desktop_feature_div .a-price .a-offscreen',
      '#apex_desktop .a-price .a-offscreen',
      '#price_inside_buybox', '#newBuyBoxPrice', '#kindle-price',
      '.a-price .a-offscreen'
    ]),
    entrega: first(['#mir-layout-DELIVERY_BLOCK', '#deliveryBlockMessage', '#delivery-message',
                    '#exports_desktop_qualifiedBuybox_deliveryPromiseMessaging_feature_div']),
    taxas: first(['#amazonGlobal_feature_div', '#exports_desktop_qualifiedBuybox_tlc_feature_div',
                  '#importFeesDeposit', '#desktop_qualifiedBuyBox']),
    disponibilidade: txt('#availability'),
    vendedor: first(['#sellerProfileTriggerId', '#merchantInfoFeature_feature_div .offer-display-feature-text',
                     '#merchant-info']),
    captcha: !!document.querySelector('form[action*="validateCaptcha"]') ||
             document.title.includes('Robot Check'),
  };
}
"""

JS_BUSCA = """
() => Array.from(document.querySelectorAll('div[data-component-type="s-search-result"]')).slice(0, 20).map(el => {
  const a = el.querySelector('a.a-link-normal[href*="/dp/"]');
  const h2 = el.querySelector('h2');
  const p = el.querySelector('.a-price:not(.a-text-price) .a-offscreen');
  return {
    titulo: h2 ? (h2.getAttribute('aria-label') || h2.innerText).trim() : null,
    url: a ? a.href : null,
    preco: p ? p.innerText : null,
    texto: el.innerText,
  };
})
"""

GRATIS_RE = re.compile(r"(frete|entrega)\s+gr[áa]tis|free\s+(shipping|delivery)", re.I)
VALOR = r"(?:R\$|US\$|\$)\s?\d[\d.,]*"
FORMATO_CARD_RE = re.compile(r"\b(4K Ultra HD|4K UHD|Blu-ray|Blu-Ray|DVD)\b")


def _valor_perto(texto: str, palavras: str) -> Optional[float]:
    """Primeiro valor monetário próximo (antes ou depois) de uma das palavras."""
    if not texto:
        return None
    m = re.search(rf"({VALOR})[^\n$]{{0,60}}?(?:{palavras})", texto, re.I) or re.search(
        rf"(?:{palavras})[^\n$]{{0,40}}?({VALOR})", texto, re.I
    )
    return parse_preco(m.group(1)) if m else None


class AmazonColetor(Coletor):
    nome = "amazon"
    usa_navegador = True

    def __init__(self, settings: Settings, navegador: Navegador, cambio: Cambio):
        super().__init__(settings)
        self.nav = navegador
        self.cambio = cambio

    @staticmethod
    def resolver_url(ref: str) -> Tuple[str, bool]:
        """ASIN puro -> amazon.com.br; 'global:ASIN' -> amazon.com; URL é usada como está."""
        ref = ref.strip()
        if ref.lower().startswith("global:"):
            return f"https://www.amazon.com/dp/{ref.split(':', 1)[1].strip().upper()}", True
        if ASIN_RE.match(ref.upper()):
            return f"https://www.amazon.com.br/dp/{ref.upper()}", False
        return ref, bool(re.search(r"amazon\.com(/|$)", ref))

    def coletar(self, filme: Filme) -> List[Anuncio]:
        anuncios: List[Anuncio] = []
        for ref in filme.amazon:
            url, global_ = self.resolver_url(ref)
            a = self._produto(url, global_)
            if a:
                anuncios.append(a)
            self.pausa()
        if not filme.amazon and self.settings.amazon_busca_automatica:
            anuncios.extend(self._busca(filme.consultas()[0]))
            self.pausa()
        return anuncios

    def _produto(self, url: str, global_: bool) -> Optional[Anuncio]:
        page = self.nav.pagina()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1500)
            d = page.evaluate(JS_PRODUTO)
        finally:
            page.close()
        if d.get("captcha"):
            log.warning("Amazon pediu CAPTCHA em %s; tente mais tarde ou com headless: false", url)
            return None
        preco = parse_preco(d.get("preco"))
        if not preco:
            log.info("sem preço (indisponível?) em %s — %s", url, (d.get("disponibilidade") or "")[:80])
            return None

        entrega = d.get("entrega") or ""
        taxas_txt = d.get("taxas") or ""
        frete: Optional[float]
        if GRATIS_RE.search(entrega):
            frete = 0.0
        else:
            frete = _valor_perto(entrega, r"frete|entrega|shipping|delivery")

        # "Shipping & Import Fees Deposit" (amazon.com) já soma frete + impostos
        imposto_combinado = _valor_perto(taxas_txt + "\n" + entrega, r"Shipping\s*&\s*Import Fees")
        if imposto_combinado is not None:
            frete = imposto_combinado
        else:
            taxas = _valor_perto(taxas_txt, r"import|importa[çc][ãa]o")
            if taxas is not None:
                frete = (frete or 0.0) + taxas

        obs = None
        if global_ or (d.get("preco") or "").strip().startswith(("$", "US$")):
            usd = self.cambio.usd_brl()
            preco = round(preco * usd, 2)
            frete = round(frete * usd, 2) if frete is not None else None
            obs = f"convertido de USD a {usd:.2f}"

        return Anuncio(
            loja="Amazon Global" if global_ else "Amazon BR",
            titulo=d.get("titulo") or url,
            preco=preco,
            frete=frete,
            url=url,
            condicao="novo",
            vendedor=(d.get("vendedor") or None),
            cadastrado=True,
            observacao=obs,
        )

    def _busca(self, consulta: str) -> List[Anuncio]:
        url = f"https://www.amazon.com.br/s?k={quote_plus(consulta)}&i=dvd"
        page = self.nav.pagina()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2000)
            itens = page.evaluate(JS_BUSCA)
        finally:
            page.close()
        anuncios = []
        for it in itens:
            preco = parse_preco(it.get("preco"))
            if not (it.get("url") and it.get("titulo") and preco):
                continue
            url_limpa = re.sub(r"(/dp/[A-Z0-9]{10}).*", r"\1", it["url"])
            texto = it.get("texto") or ""
            titulo = it["titulo"]
            # o formato costuma vir fora do título, como link do card ("Blu-ray", "4K Ultra HD", "DVD")
            fmt = FORMATO_CARD_RE.search(texto)
            if fmt and not FORMATO_CARD_RE.search(titulo):
                titulo = f"{titulo} [{fmt.group(1)}]"
            anuncios.append(Anuncio(
                loja="Amazon BR",
                titulo=titulo,
                preco=preco,
                frete=0.0 if GRATIS_RE.search(texto) else None,
                url=url_limpa,
                condicao="novo",
            ))
        return anuncios
