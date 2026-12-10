"""Resolve títulos de anúncios para um filme do catalogo_canonico.

Ordem: alias exato -> rapidfuzz nos aliases conhecidos -> TMDb (se houver chave) -> Wikidata -> provisório.
Cada chave resolvida vira alias, então cada título distinto custa no máximo uma consulta externa.
"""
from __future__ import annotations

import logging
import os
import re
import time
from typing import Dict, List, Optional

import requests
from rapidfuzz import fuzz, process

from ..filters import normalizar
from .normalize import chave_filme, titulo_exibicao

log = logging.getLogger(__name__)

UA = {"User-Agent": "bluray-monitor/0.2 (monitor pessoal de precos)"}
FILMES_WIKIDATA = {"Q11424", "Q24869", "Q202866", "Q506240", "Q20650540", "Q229390", "Q130232"}
TERMOS_4K_NOTA = re.compile(r"\b(4k|uhd|ultra\s*hd|2160p)\b", re.I)


def _numeros(chave: str) -> set:
    return set(re.findall(r"\d+", chave))


def similar(a: str, b: str) -> float:
    a, b = normalizar(a), normalizar(b)
    if not a or not b:
        return 0.0
    return max(fuzz.token_sort_ratio(a, b), fuzz.ratio(a, b))


class TMDb:
    API = "https://api.themoviedb.org/3"

    def __init__(self) -> None:
        self.key = os.getenv("TMDB_API_KEY")
        self.token = os.getenv("TMDB_TOKEN")
        self.http = requests.Session()
        if self.token:
            self.http.headers["Authorization"] = f"Bearer {self.token}"

    @property
    def ativo(self) -> bool:
        return bool(self.key or self.token)

    def _get(self, path: str, **params) -> dict:
        if self.key:
            params["api_key"] = self.key
        r = self.http.get(f"{self.API}{path}", params=params, timeout=20)
        r.raise_for_status()
        return r.json()

    def buscar(self, titulo: str) -> Optional[dict]:
        res = self._get("/search/movie", query=titulo, language="pt-BR", include_adult="false").get("results", [])
        melhor, nota = None, 0.0
        for m in res[:8]:
            s = max(similar(titulo, m.get("title", "")), similar(titulo, m.get("original_title", "")))
            s += min(m.get("popularity", 0), 50) / 100  # desempate leve por popularidade
            if s > nota:
                melhor, nota = m, s
        if not melhor or nota < 80:
            return None
        return self.detalhes(melhor["id"])

    def detalhes(self, tmdb_id: int) -> dict:
        d = self._get(f"/movie/{tmdb_id}", language="pt-BR", append_to_response="release_dates")
        fisicos = [
            rd for pais in d.get("release_dates", {}).get("results", [])
            for rd in pais.get("release_dates", []) if rd.get("type") == 5
        ]
        tem_4k = any(TERMOS_4K_NOTA.search(rd.get("note") or "") for rd in fisicos)
        return {
            "tmdb_id": d["id"],
            "imdb_id": d.get("imdb_id"),
            "titulo_ptbr": d.get("title"),
            "titulo_original": d.get("original_title"),
            "ano": int(d["release_date"][:4]) if d.get("release_date") else None,
            "tem_bluray_oficial": bool(fisicos),
            "tem_4k_oficial": tem_4k,
            "fonte_4k": "tmdb" if tem_4k else None,
        }


class Wikidata:
    API = "https://www.wikidata.org/w/api.php"
    INTERVALO_S = 1.5  # a API limita clientes anônimos

    def __init__(self) -> None:
        self.http = requests.Session()
        self.http.headers.update(UA)
        self._ultimo = 0.0

    def _get(self, **params) -> dict:
        for tentativa in range(3):
            espera = self._ultimo + self.INTERVALO_S - time.monotonic()
            if espera > 0:
                time.sleep(espera)
            r = self.http.get(self.API, params={**params, "format": "json"}, timeout=30)
            self._ultimo = time.monotonic()
            if r.status_code == 429:
                time.sleep(min(float(r.headers.get("Retry-After") or 10), 60) * (tentativa + 1))
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()
        return {}

    def buscar(self, titulo: str) -> Optional[dict]:
        ids: List[str] = []
        for lang in ("pt-br", "pt", "en"):
            res = self._get(action="wbsearchentities", search=titulo, language=lang, uselang=lang,
                            type="item", limit=7)
            ids += [x["id"] for x in res.get("search", []) if x["id"] not in ids]
        if not ids:
            return None
        ents = self._get(action="wbgetentities", ids="|".join(ids[:20]), props="claims|labels|aliases",
                         languages="pt-br|pt|en").get("entities", {})
        melhor, nota = None, 0.0
        for qid in ids:
            e = ents.get(qid) or {}
            claims = e.get("claims", {})
            tipos = {c["mainsnak"].get("datavalue", {}).get("value", {}).get("id") for c in claims.get("P31", [])}
            if not tipos & FILMES_WIKIDATA:
                continue
            labels = e.get("labels", {})
            pt = (labels.get("pt-br") or labels.get("pt") or {}).get("value")
            en = (labels.get("en") or {}).get("value")
            apelidos = [a["value"] for lang in ("pt-br", "pt") for a in e.get("aliases", {}).get(lang, [])]
            s = max([similar(titulo, x) for x in [pt or "", en or "", *apelidos]])
            if s >= 85 and apelidos and similar(titulo, pt or "") < 85:
                pt = titulo  # o título brasileiro costuma estar nos apelidos (o rótulo "pt" é de Portugal)
            if s > nota:
                melhor, nota = (qid, e, pt, en), s
        if not melhor or nota < 85:
            return None
        qid, e, pt, en = melhor
        claims = e.get("claims", {})

        def valor(p: str):
            for c in claims.get(p, []):
                v = c["mainsnak"].get("datavalue", {}).get("value")
                if v is not None:
                    return v
            return None

        original = valor("P1476")
        data = valor("P577")
        formatos = {c["mainsnak"].get("datavalue", {}).get("value", {}).get("id") for c in claims.get("P437", [])}
        tmdb = valor("P4947")
        return {
            "wikidata_id": qid,
            "tmdb_id": int(tmdb) if tmdb and str(tmdb).isdigit() else None,
            "imdb_id": valor("P345"),
            "titulo_ptbr": pt,
            "titulo_original": (original or {}).get("text") if isinstance(original, dict) else en,
            "ano": int(data["time"][1:5]) if isinstance(data, dict) and data.get("time") else None,
            "tem_bluray_oficial": "Q47770" in formatos,
        }


class Resolver:
    def __init__(self, db, max_externas: int = 300, fuzzy_min: float = 94.0):
        self.db = db
        self.max_externas = max_externas
        self.fuzzy_min = fuzzy_min
        self.aliases: Dict[str, int] = db.aliases()
        self.tmdb = TMDb()
        self.wikidata = Wikidata()
        self.externas = 0
        if not self.tmdb.ativo:  # o Wikidata leva ~5 s por título
            self.max_externas = min(self.max_externas, 80)

    def _alias(self, chave: str, fid: int) -> None:
        if chave and self.aliases.get(chave) != fid:
            self.aliases[chave] = fid
            self.db.salvar_alias(chave, fid)

    def _fuzzy(self, chave: str) -> Optional[int]:
        if len(chave) < 6 or not self.aliases:
            return None
        m = process.extractOne(chave, list(self.aliases), scorer=fuzz.token_sort_ratio, score_cutoff=self.fuzzy_min)
        if m and _numeros(m[0]) == _numeros(chave):  # "toy story 2" != "toy story 3"
            return self.aliases[m[0]]
        return None

    def consultar_externo(self, titulo: str) -> Optional[dict]:
        try:
            if self.tmdb.ativo:  # com TMDb, o Wikidata (lento) não compensa
                return self.tmdb.buscar(titulo)
            return self.wikidata.buscar(titulo)
        except requests.RequestException as ex:
            log.warning("falha ao resolver '%s': %s", titulo, ex)
            return None

    def registrar_info(self, info: dict, chave_extra: Optional[str] = None) -> int:
        fid = self.db.upsert_canonico(info)
        chaves = [chave_filme(t) for t in (info.get("titulo_ptbr"), info.get("titulo_original")) if t]
        for c in chaves + [chave_extra or ""]:
            self._alias(c, fid)
        return fid

    def resolver(self, titulo_anuncio: str) -> Optional[int]:
        chave = chave_filme(titulo_anuncio)
        if len(chave) < 2:
            return None
        if chave in self.aliases:
            return self.aliases[chave]
        fid = self._fuzzy(chave)
        if fid:
            self._alias(chave, fid)
            return fid
        nome = titulo_exibicao(titulo_anuncio)
        if self.externas < self.max_externas:
            self.externas += 1
            info = self.consultar_externo(nome)
            if info:
                return self.registrar_info(info, chave_extra=chave)
        fid = self.db.criar_provisorio(nome)
        self._alias(chave, fid)
        return fid

    @property
    def orcamento(self) -> int:
        return max(self.max_externas - self.externas, 0)

    def resolver_provisorios(self, limite: int) -> int:
        """Tenta vincular filmes provisórios ao TMDb/Wikidata; mescla quando achar."""
        ok = 0
        for r in self.db.provisorios(limite):
            self.externas += 1
            info = self.consultar_externo(titulo_exibicao(r["titulo_ptbr"]))
            if not info:
                continue
            alvo = self.registrar_info(info)
            if alvo != r["id"]:
                self.db.mesclar(r["id"], alvo)
                self.aliases = self.db.aliases()
            ok += 1
        return ok
