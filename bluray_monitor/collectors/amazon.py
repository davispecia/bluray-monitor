"""Coletor Amazon BR / Amazon Global (amazon.com) via Playwright."""
from __future__ import annotations

import logging
import re
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote_plus

from ..config import Settings
from ..models import Anuncio, Filme
from ..catalog.normalize import chave_filme, detectar_formato, limpar_titulo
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
() => Array.from(document.querySelectorAll('div[data-component-type="s-search-result"]')).map(el => {
  const a = el.querySelector('a.a-link-normal[href*="/dp/"]');
  const h2 = el.querySelector('h2');
  const p = el.querySelector('.a-price:not(.a-text-price) .a-offscreen');
  // um card pode ter várias edições (DVD, Blu-ray, 4K), cada uma com link, preço e entrega próprios
  const links = Array.from(el.querySelectorAll('a[href*="/dp/"]'))
    .map(x => ({txt: (x.innerText || '').trim(), href: x.href}))
    .filter(x => x.txt && x.txt.length < 40);
  return {
    titulo: h2 ? (h2.getAttribute('aria-label') || h2.innerText).trim() : null,
    url: a ? a.href : null,
    asin: el.getAttribute('data-asin'),
    patrocinado: /patrocinado|sponsored/i.test(el.innerText.slice(0, 200)),
    preco: p ? p.innerText : null,
    texto: el.innerText,
    links,
  };
})
"""

JS_DETALHES = """
() => {
  const linhas = [];
  document.querySelectorAll('#detailBullets_feature_div li, #productDetails_techSpec_section_1 tr, ' +
    '#productDetails_detailBullets_sections1 tr, #productOverview_feature_div tr').forEach(
    e => linhas.push(e.innerText.replace(/[\\u200e\\u200f]/g, '').replace(/\\s+/g, ' ').trim()));
  const formato = (document.querySelector('#bylineInfo') || {}).innerText || '';
  return {linhas, formato, titulo: (document.querySelector('#productTitle') || {}).innerText || '',
          captcha: !!document.querySelector('form[action*="validateCaptcha"]')};
}
"""

CAMPOS_DETALHE = {
    "idioma": ("idioma", "language"),
    "dublagens": ("dublado", "dubbed"),
    "legendas": ("legendas", "subtitles"),
    "estudio": ("estúdio", "estudio", "studio"),
    "lancamento": ("data de lançamento", "release date"),
    "discos": ("número de discos", "number of discs"),
    "descontinuado": ("descontinuado pelo fabricante", "is discontinued by manufacturer"),
}


def parse_detalhes(linhas: List[str]) -> dict:
    """Converte as linhas 'Rótulo : valor' da página do produto em campos da tabela edicoes."""
    d: dict = {}
    for linha in linhas:
        linha = re.sub(r"[\u200e\u200f\xa0]", " ", linha)
        if ":" not in linha:
            continue
        rotulo, _, valor = linha.partition(":")
        rotulo = rotulo.strip().lower()
        valor = valor.strip(" :\t")
        for campo, nomes in CAMPOS_DETALHE.items():
            if rotulo in nomes and valor:
                d[campo] = valor
    if "discos" in d:
        m = re.search(r"\d+", d["discos"])
        d["discos"] = int(m.group(0)) if m else None
    if "descontinuado" in d:
        d["descontinuado"] = 1 if d["descontinuado"].lower().startswith(("sim", "yes")) else 0
    idiomas = " ".join(str(d.get(c, "")) for c in ("idioma", "dublagens", "legendas")).lower()
    if any(c in d for c in ("idioma", "dublagens", "legendas")):
        d["tem_ptbr"] = 1 if ("portugu" in idiomas) else 0
    return d


JS_CAPTCHA = "() => !!document.querySelector('form[action*=validateCaptcha]')"

ROTULO_FORMATO_RE = re.compile(
    r"^(dvd|blu-ray|blu-ray 3d|4k|4k ultra hd|4k uhd|ultra hd|multi-?formato|multi-format|prime video|"
    r"vídeo sob demanda|capa dura|cd|vinil|kindle|hd|sd|uhd)$", re.I)
PRECO_LINHA_RE = re.compile(r"^(?:R\$|US\$|\$)\s?\d[\d.]*,\d{2}$|^(?:US\$|\$)\s?\d[\d,]*\.\d{2}$")
ENTREGA_RE = re.compile(r"^(?:entrega|frete|delivery|shipping)\b(.*)$", re.I)


def secoes_card(texto: str, links: List[dict]) -> List[dict]:
    """Divide o texto de um card de busca nas edições que ele lista.

    Cada seção começa num rótulo de formato ("DVD", "Blu-ray", "4K Ultra HD") e traz o preço da
    edição logo depois de "Preço, página do produto" e a linha "Entrega R$ 12,90" / "Entrega GRÁTIS".
    Linhas como "R$ 101,52 (3 ofertas de produtos novos)" são de outros vendedores e ficam de fora.
    """
    secoes: List[dict] = []
    atual: Optional[dict] = None
    for bruta in texto.split("\n"):
        linha = bruta.strip()
        if not linha:
            continue
        if ROTULO_FORMATO_RE.match(linha):
            atual = {"rotulo": linha, "preco": None, "frete": None, "href": None}
            secoes.append(atual)
            continue
        if atual is None:
            continue
        # o primeiro valor "R$ 136,35" sozinho na linha é o preço da edição; parcelas vêm depois
        if atual["preco"] is None and PRECO_LINHA_RE.match(linha):
            atual["preco"] = linha
            continue
        m = ENTREGA_RE.match(linha)
        if m and atual["frete"] is None:
            resto = m.group(1)
            if re.search(r"gr[áa]tis|free", resto, re.I):
                atual["frete"] = 0.0
            else:
                v = re.search(r"(?:R\$|US\$|\$)\s?\d[\d.,]*", resto)
                if v:
                    atual["frete"] = parse_preco(v.group(0))
    # liga cada seção ao link de mesmo rótulo, na ordem em que aparecem
    rotulos = [l for l in links if ROTULO_FORMATO_RE.match(l.get("txt", ""))]
    for sec in secoes:
        for i, l in enumerate(rotulos):
            if l["txt"].lower() == sec["rotulo"].lower():
                sec["href"] = l["href"]
                rotulos.pop(i)
                break
    return secoes


def formato_da_secao(rotulo: str, titulo: str, primeira: bool) -> Optional[str]:
    """'4k', '1080p' ou None (DVD, streaming, ou ambíguo)."""
    r = rotulo.lower()
    if "4k" in r or r in ("ultra hd", "uhd"):
        return "4k"
    if not r.startswith("blu-ray"):
        return None
    if detectar_formato(titulo) == "4k":
        # a Amazon rotula muito 4K como "Blu-ray": vale para a edição principal do card;
        # as outras edições do mesmo card não têm título próprio, então não dá para saber
        return "4k" if primeira else None
    return "1080p"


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
            anuncios.extend(self._busca(filme.consultas()[0]) or [])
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

    def _busca(self, consulta: str, pagina: int = 1, ordem: Optional[str] = None,
               dominio: str = "com.br") -> Optional[List[Anuncio]]:
        """Uma página de busca. None = bloqueio (CAPTCHA)."""
        cat = "dvd" if dominio == "com.br" else "movies-tv"
        url = f"https://www.amazon.{dominio}/s?k={quote_plus(consulta)}&i={cat}&page={pagina}"
        if ordem:
            url += f"&s={ordem}"
        page = self.nav.pagina()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2000)
            if page.evaluate(JS_CAPTCHA):
                log.warning("Amazon (%s) pediu CAPTCHA na busca; parando a varredura desta execução", dominio)
                return None
            itens = page.evaluate(JS_BUSCA)
        finally:
            page.close()
        loja = "Amazon BR" if dominio == "com.br" else "Amazon Global"
        anuncios = []
        for it in itens:
            if it.get("patrocinado"):
                continue
            preco = parse_preco(it.get("preco"))
            if not (it.get("url") and it.get("titulo")):
                continue
            asin = it.get("asin") or (re.search(r"/dp/([A-Z0-9]{10})", it["url"]) or [None, None])[1]
            titulo = limpar_titulo(it["titulo"])
            secoes = secoes_card(it.get("texto") or "", it.get("links") or [])
            if not secoes:  # card sem rótulos de edição: usa o preço principal
                secoes = [{"rotulo": "Blu-ray", "preco": it.get("preco"), "frete": None, "href": it["url"]}]
            for i, sec in enumerate(secoes):
                fmt = formato_da_secao(sec["rotulo"], titulo, i == 0)
                preco = parse_preco(sec["preco"])
                if fmt is None or not preco:
                    continue
                asin_sec = (re.search(r"/dp/([A-Z0-9]{10})", sec.get("href") or "") or [None, asin])[1] if i else asin
                url_limpa = f"https://www.amazon.{dominio}/dp/{asin_sec}" if asin_sec else it["url"]
                tit = titulo
                if detectar_formato(tit) != fmt:
                    tit = f"{titulo} [{'4K Ultra HD' if fmt == '4k' else 'Blu-ray'}]"
                anuncios.append(Anuncio(
                    loja=loja,
                    titulo=tit,
                    preco=preco,
                    frete=sec["frete"],
                    url=url_limpa,
                    condicao="novo",
                    extra={"asin": asin_sec},
                ))
        return anuncios

    def varrer(self, buscas: List[dict], paginas: int, dominio: str = "com.br") -> List[Anuncio]:
        """Percorre várias páginas de várias buscas; para quando uma página não traz nada novo."""
        vistos: Dict[str, Anuncio] = {}
        for b in buscas:
            dom = b.get("dominio", dominio)
            for pagina in range(1, paginas + 1):
                itens = self._busca(b["busca"], pagina, b.get("ordem"), dom)
                if itens is None:
                    return list(vistos.values())
                novos = [a for a in itens if a.url not in vistos]
                for a in novos:
                    vistos[a.url] = a
                log.info("[amazon.%s] '%s' p.%d: %d itens (%d novos)", dom, b["busca"], pagina,
                         len(itens), len(novos))
                self.pausa()
                if not novos:
                    break
        return list(vistos.values())

    def descobrir(self) -> List[Anuncio]:
        anuncios = self.varrer(self.settings.descoberta_amazon, self.settings.paginas_amazon)
        if self.cambio is not None:
            usd = None
            for a in anuncios:
                if a.loja == "Amazon Global" and a.preco:
                    usd = usd or self.cambio.usd_brl()
                    a.preco = round(a.preco * usd, 2)
                    a.frete = round(a.frete * usd, 2) if a.frete else a.frete
        return anuncios

    def buscar_titulo(self, nome: str) -> Optional[List[Anuncio]]:
        return self._busca(f"{nome} blu-ray")

    def verificar_4k(self, titulos: List[str]) -> Optional[bool]:
        """Procura o filme em 4K na Amazon (EUA e BR). `titulos`: original primeiro, depois PT-BR. True = achou edição 4K do mesmo filme;
        False = não achou; None = bloqueio (CAPTCHA)."""
        from rapidfuzz import fuzz
        alvos = {chave_filme(t) for t in titulos if t and len(chave_filme(t)) >= 2}
        if not alvos:
            return False
        num = lambda c: set(re.findall(r"\d+", c))
        nomes = [t for t in titulos if t]
        # EUA com o título original; BR com o título em português (se houver outro)
        consultas = {"com": nomes[0], "com.br": nomes[1] if len(nomes) > 1 else nomes[0]}
        for dominio, consulta in consultas.items():
            itens = self._busca(f"{consulta} 4K Ultra HD Blu-ray", 1, None, dominio)
            if itens is None:
                return None
            for a in itens:
                if detectar_formato(a.titulo) != "4k":
                    continue
                c = chave_filme(a.titulo)
                for alvo in alvos:
                    # token_sort (não token_set): "mary poppins" não pode casar com "mary poppins returns"
                    if num(c) == num(alvo) and fuzz.token_sort_ratio(c, alvo) >= 90:
                        log.info("4K confirmado na Amazon (%s): %s", dominio, a.titulo)
                        return True
            self.pausa()
        return False

    def detalhar(self, url: str) -> Optional[dict]:
        """Lê idiomas/dublagem/legendas/estúdio da página de uma edição."""
        page = self.nav.pagina()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1500)
            d = page.evaluate(JS_DETALHES)
        finally:
            page.close()
        if d.get("captcha"):
            log.warning("Amazon pediu CAPTCHA em %s", url)
            return None
        return parse_detalhes(d.get("linhas") or [])
