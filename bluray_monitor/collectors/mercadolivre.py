"""Coletor do Mercado Livre via API oficial."""
from __future__ import annotations

import logging
import os
from typing import Dict, List, Optional

import requests

from ..config import Settings
from ..models import Anuncio, Filme
from .base import Coletor

log = logging.getLogger(__name__)

API = "https://api.mercadolibre.com"


class MercadoLivreColetor(Coletor):
    nome = "mercadolivre"

    def __init__(self, settings: Settings, session: Optional[requests.Session] = None):
        super().__init__(settings)
        self.http = session or requests.Session()
        self.http.headers.update({"Accept": "application/json", "User-Agent": "bluray-monitor/1.0"})
        self._vendedores: Dict[int, Optional[str]] = {}
        self._token_pronto = False
        self.bloqueado = False

    # ---------- autenticação ----------
    def _autenticar(self) -> None:
        """Usa ML_ACCESS_TOKEN ou obtém um token de app com ML_CLIENT_ID/ML_CLIENT_SECRET.

        O endpoint de busca pode exigir token dependendo da política atual do ML.
        """
        if self._token_pronto:
            return
        self._token_pronto = True
        token = os.getenv("ML_ACCESS_TOKEN")
        cid, secret = os.getenv("ML_CLIENT_ID"), os.getenv("ML_CLIENT_SECRET")
        if not token and cid and secret:
            try:
                r = self.http.post(
                    f"{API}/oauth/token",
                    data={"grant_type": "client_credentials", "client_id": cid, "client_secret": secret},
                    timeout=20,
                )
                r.raise_for_status()
                token = r.json()["access_token"]
            except Exception as ex:  # noqa: BLE001
                log.warning("não consegui obter token do Mercado Livre: %s", ex)
        if token:
            self.http.headers["Authorization"] = f"Bearer {token}"

    def _get(self, path: str, **params) -> Optional[dict]:
        r = self.http.get(f"{API}{path}", params=params, timeout=20)
        if r.status_code in (401, 403):
            if path.startswith("/sites/"):
                self.bloqueado = True
                log.error(
                    "Mercado Livre recusou a busca (%s). Defina ML_ACCESS_TOKEN ou "
                    "ML_CLIENT_ID/ML_CLIENT_SECRET no .env (veja o README).", r.status_code
                )
            return None
        r.raise_for_status()
        return r.json()

    # ---------- coleta ----------
    def _item(self, it: dict) -> Optional[Anuncio]:
        if it.get("currency_id", "BRL") != "BRL":
            return None
        seller = it.get("seller") or {}
        gratis = bool((it.get("shipping") or {}).get("free_shipping"))
        return Anuncio(
            loja="Mercado Livre",
            titulo=it.get("title", ""),
            preco=float(it.get("price") or 0),
            url=it.get("permalink") or f"https://produto.mercadolivre.com.br/{it['id']}",
            frete=0.0 if gratis else None,
            condicao={"new": "novo", "used": "usado"}.get(it.get("condition"), it.get("condition")),
            vendedor=seller.get("nickname") or self._apelido(seller.get("id")),
            quantidade_disponivel=it.get("available_quantity"),
            extra={"item_id": it.get("id")},
        )

    def _buscar(self, consulta: str, offset: int = 0) -> Optional[List[Anuncio]]:
        self._autenticar()
        if self.bloqueado:
            return None
        data = self._get("/sites/MLB/search", q=consulta, category=self.settings.mercadolivre_categoria,
                         limit=50, offset=offset)
        if not data:
            return None
        return [a for a in (self._item(it) for it in data.get("results", [])) if a]

    def coletar(self, filme: Filme) -> List[Anuncio]:
        anuncios: Dict[str, Anuncio] = {}
        for consulta in filme.consultas():
            itens = self._buscar(consulta)
            if itens is None:
                break
            for a in itens:
                anuncios.setdefault(a.url, a)
        return list(anuncios.values())

    def buscar_titulo(self, nome: str) -> Optional[List[Anuncio]]:
        return self._buscar(f"{nome} blu-ray")

    def descobrir(self) -> List[Anuncio]:
        vistos: Dict[str, Anuncio] = {}
        for consulta in self.settings.descoberta_mercadolivre:
            for pagina in range(self.settings.paginas_mercadolivre):
                itens = self._buscar(consulta, offset=pagina * 50)
                if not itens:
                    break
                for a in itens:
                    vistos.setdefault(a.url, a)
                log.info("[mercadolivre] '%s' p.%d: %d itens", consulta, pagina + 1, len(itens))
        return list(vistos.values())

    def _apelido(self, seller_id: Optional[int]) -> Optional[str]:
        if not seller_id:
            return None
        if seller_id not in self._vendedores:
            try:
                data = self._get(f"/users/{seller_id}")
                self._vendedores[seller_id] = (data or {}).get("nickname")
            except requests.RequestException:
                self._vendedores[seller_id] = None
        return self._vendedores[seller_id]

    def enriquecer(self, anuncios: List[Anuncio]) -> None:
        """Calcula o frete (se CEP_DESTINO estiver definido) só para anúncios aprovados."""
        cep = (os.getenv("CEP_DESTINO") or "").replace("-", "").strip()
        if not cep:
            return
        for a in anuncios:
            if a.frete is not None or not a.extra.get("item_id"):
                continue
            try:
                data = self._get(f"/items/{a.extra['item_id']}/shipping_options", zip_code=cep)
                custos = [o.get("cost") for o in (data or {}).get("options", []) if o.get("cost") is not None]
                if custos:
                    a.frete = float(min(custos))
            except requests.RequestException as ex:
                log.debug("frete indisponível para %s: %s", a.url, ex)
