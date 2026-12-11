"""Persistência em SQLite.

Camadas:
  catalogo_canonico  fonte da verdade: um registro por filme (TMDb/Wikidata), com tem_4k_oficial
  aliases            chave normalizada de título -> filme (agrupa anúncios entre lojas e idiomas)
  edicoes            edições físicas conhecidas (ASIN etc.) com idiomas de dublagem/legenda
  historico_precos   preços por (filme, formato, condição)
  alertas_enviados   controle de repetição de alertas
"""
from __future__ import annotations

import shutil
import sqlite3
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Union

from .models import Anuncio

VERSAO_SCHEMA = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS catalogo_canonico (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    tmdb_id            INTEGER UNIQUE,
    imdb_id            TEXT,
    wikidata_id        TEXT UNIQUE,
    titulo_ptbr        TEXT,
    titulo_original    TEXT,
    ano                INTEGER,
    tem_bluray_oficial INTEGER NOT NULL DEFAULT 0,
    tem_4k_oficial     INTEGER NOT NULL DEFAULT 0,
    fonte_4k           TEXT,
    resolvido          INTEGER NOT NULL DEFAULT 0,   -- 1 = vinculado ao TMDb/Wikidata
    prioridade         INTEGER NOT NULL DEFAULT 0,   -- veio das prioridades do config.yaml
    preco_alvo         REAL,
    fora_de_catalogo   INTEGER NOT NULL DEFAULT 0,
    criado_em          TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    atualizado_em      TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS aliases (
    chave    TEXT PRIMARY KEY,
    filme_id INTEGER NOT NULL REFERENCES catalogo_canonico(id)
);

CREATE TABLE IF NOT EXISTS edicoes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    filme_id      INTEGER NOT NULL REFERENCES catalogo_canonico(id),
    loja          TEXT NOT NULL,
    ref           TEXT NOT NULL UNIQUE,      -- ASIN ou URL
    url           TEXT NOT NULL,
    formato       TEXT NOT NULL CHECK (formato IN ('1080p', '4k')),
    titulo        TEXT,
    idioma        TEXT,
    dublagens     TEXT,
    legendas      TEXT,
    tem_ptbr      INTEGER,                   -- NULL = desconhecido
    estudio       TEXT,
    lancamento    TEXT,
    discos        INTEGER,
    descontinuado INTEGER,
    detalhado_em  TEXT
);

CREATE TABLE IF NOT EXISTS historico_precos (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    filme_id       INTEGER NOT NULL REFERENCES catalogo_canonico(id),
    formato        TEXT    NOT NULL CHECK (formato IN ('1080p', '4k')),
    condicao       TEXT    NOT NULL DEFAULT 'novo',
    loja           TEXT    NOT NULL,
    titulo_anuncio TEXT    NOT NULL,
    preco          REAL    NOT NULL,
    frete          REAL,
    url            TEXT    NOT NULL,
    vendedor       TEXT,
    data_coleta    TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hist_grupo ON historico_precos (filme_id, formato, condicao, data_coleta);

CREATE TABLE IF NOT EXISTS alertas_enviados (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    filme_id    INTEGER NOT NULL REFERENCES catalogo_canonico(id),
    formato     TEXT    NOT NULL,
    url         TEXT    NOT NULL,
    motivos     TEXT    NOT NULL,
    preco_total REAL    NOT NULL,
    data_alerta TEXT    NOT NULL,  -- YYYY-MM-DD
    enviado_em  TEXT    NOT NULL,
    UNIQUE (filme_id, url, data_alerta)
);

-- rodízio de buscas pelo título de cada filme do catálogo, por loja
CREATE TABLE IF NOT EXISTS buscas_titulo (
    filme_id   INTEGER NOT NULL REFERENCES catalogo_canonico(id),
    loja       TEXT    NOT NULL,
    buscado_em TEXT    NOT NULL,
    PRIMARY KEY (filme_id, loja)
);

-- 4K de marketplace sem confirmação no catálogo: resultado da checagem na Amazon
CREATE TABLE IF NOT EXISTS verificacoes_4k (
    filme_id      INTEGER PRIMARY KEY REFERENCES catalogo_canonico(id),
    tem_4k        INTEGER NOT NULL,
    verificado_em TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
"""


@dataclass
class Estatisticas:
    minimo: Optional[float]
    mediana: Optional[float]
    amostras: int  # coletas dentro da janela
    coletas: int = 0  # coletas anteriores no total


@dataclass
class FilmeCanonico:
    id: int
    titulo_ptbr: Optional[str]
    titulo_original: Optional[str]
    ano: Optional[int]
    tem_4k_oficial: bool
    resolvido: bool
    prioridade: bool
    preco_alvo: Optional[float]
    fora_de_catalogo: bool
    tmdb_id: Optional[int] = None

    @property
    def nome(self) -> str:
        base = self.titulo_ptbr or self.titulo_original or f"filme #{self.id}"
        if self.titulo_original and self.titulo_ptbr and self.titulo_original.lower() != self.titulo_ptbr.lower():
            base += f" ({self.titulo_original})"
        return base + (f" [{self.ano}]" if self.ano else "")


def _schema_antigo(caminho: Path) -> bool:
    if not caminho.exists():
        return False
    conn = sqlite3.connect(str(caminho))
    try:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='filmes_monitorados'"
        ).fetchone() is not None
    finally:
        conn.close()


class Database:
    def __init__(self, caminho: Union[str, Path]):
        self.caminho = None if str(caminho) == ":memory:" else Path(caminho)
        if str(caminho) != ":memory:":
            caminho = Path(caminho)
            caminho.parent.mkdir(parents=True, exist_ok=True)
            if _schema_antigo(caminho):  # banco da versão com wishlist: guarda e começa do zero
                shutil.move(str(caminho), str(caminho.with_name(caminho.stem + "_v1.db")))
        self.conn = sqlite3.connect(str(caminho))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.execute(f"PRAGMA user_version = {VERSAO_SCHEMA}")

    def close(self) -> None:
        self.conn.close()

    # ---------- catálogo canônico ----------
    def upsert_canonico(self, info: dict) -> int:
        """Insere/atualiza pelo tmdb_id ou wikidata_id. `info` usa os nomes das colunas."""
        row = None
        if info.get("tmdb_id"):
            row = self.conn.execute("SELECT id FROM catalogo_canonico WHERE tmdb_id = ?", (info["tmdb_id"],)).fetchone()
        if row is None and info.get("wikidata_id"):
            row = self.conn.execute(
                "SELECT id FROM catalogo_canonico WHERE wikidata_id = ?", (info["wikidata_id"],)
            ).fetchone()
        campos = ["tmdb_id", "imdb_id", "wikidata_id", "titulo_ptbr", "titulo_original", "ano"]
        with self.conn:
            if row:
                fid = row["id"]
                sets = [f"{c} = COALESCE(?, {c})" for c in campos]
                self.conn.execute(
                    f"UPDATE catalogo_canonico SET {', '.join(sets)}, resolvido = 1, "
                    "atualizado_em = datetime('now','localtime') WHERE id = ?",
                    (*[info.get(c) for c in campos], fid),
                )
            else:
                fid = self.conn.execute(
                    f"INSERT INTO catalogo_canonico ({', '.join(campos)}, resolvido) VALUES (?, ?, ?, ?, ?, ?, 1)",
                    tuple(info.get(c) for c in campos),
                ).lastrowid
            if info.get("tem_bluray_oficial"):
                self.conn.execute("UPDATE catalogo_canonico SET tem_bluray_oficial = 1 WHERE id = ?", (fid,))
        if info.get("tem_4k_oficial"):
            self.marcar_4k(fid, info.get("fonte_4k") or "tmdb")
        return fid

    def criar_provisorio(self, titulo: str) -> int:
        with self.conn:
            return self.conn.execute(
                "INSERT INTO catalogo_canonico (titulo_ptbr, resolvido) VALUES (?, 0)", (titulo,)
            ).lastrowid

    def marcar_4k(self, filme_id: int, fonte: str) -> None:
        with self.conn:
            self.conn.execute(
                """UPDATE catalogo_canonico SET tem_4k_oficial = 1, tem_bluray_oficial = 1,
                       fonte_4k = COALESCE(fonte_4k, ?), atualizado_em = datetime('now','localtime')
                   WHERE id = ?""",
                (fonte, filme_id),
            )

    def catalogo_4k_pronto(self, minimo: int) -> bool:
        """A trava de 4K falso só vale depois do seed (senão bloquearia 4K legítimos)."""
        return self.conn.execute(
            "SELECT COUNT(*) FROM catalogo_canonico WHERE tem_4k_oficial = 1"
        ).fetchone()[0] >= minimo

    def verificacao_4k(self, filme_id: int, validade_dias: int = 30) -> Optional[bool]:
        """Resultado recente da checagem de 4K (None = nunca checado ou vencido)."""
        r = self.conn.execute(
            "SELECT tem_4k FROM verificacoes_4k WHERE filme_id = ? AND verificado_em >= datetime('now','localtime',?)",
            (filme_id, f"-{validade_dias} days"),
        ).fetchone()
        return None if r is None else bool(r[0])

    def salvar_verificacao_4k(self, filme_id: int, tem_4k: bool) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO verificacoes_4k (filme_id, tem_4k, verificado_em) "
                "VALUES (?, ?, datetime('now','localtime'))", (filme_id, int(tem_4k)))
        if tem_4k:
            self.marcar_4k(filme_id, "verificação Amazon")

    def proximos_para_buscar(self, loja: str, n: int) -> List[sqlite3.Row]:
        """Filmes cuja busca pelo título nesta loja é a mais antiga (nunca buscados primeiro)."""
        return self.conn.execute(
            """SELECT c.id, c.titulo_ptbr, c.titulo_original FROM catalogo_canonico c
               LEFT JOIN buscas_titulo b ON b.filme_id = c.id AND b.loja = ?
               WHERE c.titulo_ptbr IS NOT NULL AND c.resolvido = 1
               ORDER BY b.buscado_em IS NOT NULL, b.buscado_em,
                        EXISTS (SELECT 1 FROM historico_precos h WHERE h.filme_id = c.id), c.id
               LIMIT ?""",
            (loja, n),
        ).fetchall()

    def marcar_buscado(self, filme_id: int, loja: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO buscas_titulo (filme_id, loja, buscado_em) VALUES (?, ?, datetime('now','localtime'))",
                (filme_id, loja))

    def marcar_bluray(self, filme_id: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE catalogo_canonico SET tem_bluray_oficial = 1 WHERE id = ?", (filme_id,))

    def mesclar(self, de: int, para: int) -> None:
        """Junta um filme provisório (`de`) a um canônico (`para`)."""
        if de == para:
            return
        with self.conn:
            for tabela in ("aliases", "edicoes", "historico_precos", "alertas_enviados"):
                self.conn.execute(f"UPDATE {tabela} SET filme_id = ? WHERE filme_id = ?", (para, de))
            old = self.conn.execute("SELECT * FROM catalogo_canonico WHERE id = ?", (de,)).fetchone()
            if old and old["tem_4k_oficial"]:
                self.conn.execute("UPDATE catalogo_canonico SET tem_4k_oficial = 1 WHERE id = ?", (para,))
            if old and old["prioridade"]:
                self.conn.execute(
                    "UPDATE catalogo_canonico SET prioridade = 1, preco_alvo = COALESCE(preco_alvo, ?), "
                    "fora_de_catalogo = MAX(fora_de_catalogo, ?) WHERE id = ?",
                    (old["preco_alvo"], old["fora_de_catalogo"], para),
                )
            self.conn.execute("DELETE FROM verificacoes_4k WHERE filme_id = ?", (de,))
            self.conn.execute("DELETE FROM buscas_titulo WHERE filme_id = ?", (de,))
            self.conn.execute("DELETE FROM catalogo_canonico WHERE id = ?", (de,))

    def filme(self, filme_id: int) -> FilmeCanonico:
        r = self.conn.execute("SELECT * FROM catalogo_canonico WHERE id = ?", (filme_id,)).fetchone()
        return FilmeCanonico(
            id=r["id"], titulo_ptbr=r["titulo_ptbr"], titulo_original=r["titulo_original"], ano=r["ano"],
            tem_4k_oficial=bool(r["tem_4k_oficial"]), resolvido=bool(r["resolvido"]),
            prioridade=bool(r["prioridade"]), preco_alvo=r["preco_alvo"],
            fora_de_catalogo=bool(r["fora_de_catalogo"]), tmdb_id=r["tmdb_id"],
        )

    def provisorios(self, limite: int) -> List[sqlite3.Row]:
        return self.conn.execute(
            "SELECT id, titulo_ptbr FROM catalogo_canonico WHERE resolvido = 0 ORDER BY id LIMIT ?", (limite,)
        ).fetchall()

    def definir_prioridades(self, itens: Iterable[tuple]) -> None:
        """itens: (filme_id, preco_alvo, fora_de_catalogo). Zera as prioridades antigas."""
        with self.conn:
            self.conn.execute("UPDATE catalogo_canonico SET prioridade = 0, preco_alvo = NULL")
            for fid, alvo, fora in itens:
                self.conn.execute(
                    "UPDATE catalogo_canonico SET prioridade = 1, preco_alvo = ?, fora_de_catalogo = ? WHERE id = ?",
                    (alvo, int(fora), fid),
                )

    # ---------- aliases ----------
    def aliases(self) -> Dict[str, int]:
        return {r["chave"]: r["filme_id"] for r in self.conn.execute("SELECT chave, filme_id FROM aliases")}

    def salvar_alias(self, chave: str, filme_id: int) -> None:
        if not chave:
            return
        with self.conn:
            self.conn.execute(
                "INSERT INTO aliases (chave, filme_id) VALUES (?, ?) "
                "ON CONFLICT (chave) DO UPDATE SET filme_id = excluded.filme_id",
                (chave, filme_id),
            )

    # ---------- edições ----------
    def registrar_edicao(self, filme_id: int, loja: str, ref: str, url: str, formato: str, titulo: str) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT INTO edicoes (filme_id, loja, ref, url, formato, titulo) VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT (ref) DO UPDATE SET filme_id = excluded.filme_id""",
                (filme_id, loja, ref, url, formato, titulo),
            )

    def edicoes_sem_detalhe(self, limite: int) -> List[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM edicoes WHERE detalhado_em IS NULL ORDER BY formato DESC, id LIMIT ?", (limite,)
        ).fetchall()

    def salvar_detalhe_edicao(self, edicao_id: int, d: dict) -> None:
        campos = ["idioma", "dublagens", "legendas", "tem_ptbr", "estudio", "lancamento", "discos", "descontinuado"]
        with self.conn:
            self.conn.execute(
                f"UPDATE edicoes SET {', '.join(c + ' = ?' for c in campos)}, "
                "detalhado_em = datetime('now','localtime') WHERE id = ?",
                (*[d.get(c) for c in campos], edicao_id),
            )

    def ptbr_por_formato(self, filme_id: int) -> Dict[str, Optional[bool]]:
        """{'4k': True/False/None, '1080p': ...}: existe edição conhecida com PT-BR?"""
        out: Dict[str, Optional[bool]] = {}
        for r in self.conn.execute(
            "SELECT formato, MAX(tem_ptbr) AS p FROM edicoes WHERE filme_id = ? GROUP BY formato", (filme_id,)
        ):
            out[r["formato"]] = None if r["p"] is None else bool(r["p"])
        return out

    def idiomas(self, filme_id: int, formato: str) -> Optional[sqlite3.Row]:
        return self.conn.execute(
            """SELECT dublagens, legendas, idioma FROM edicoes
               WHERE filme_id = ? AND formato = ? AND detalhado_em IS NOT NULL
               ORDER BY tem_ptbr DESC LIMIT 1""",
            (filme_id, formato),
        ).fetchone()

    # ---------- histórico ----------
    def inserir_historico(self, filme_id: int, formato: str, condicao: str,
                          anuncios: Iterable[Anuncio], data_coleta: str) -> int:
        rows = [
            (filme_id, formato, condicao, a.loja, a.titulo, a.preco, a.frete, a.url, a.vendedor, data_coleta)
            for a in anuncios
        ]
        with self.conn:
            self.conn.executemany(
                """INSERT INTO historico_precos
                       (filme_id, formato, condicao, loja, titulo_anuncio, preco, frete, url, vendedor, data_coleta)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )
        return len(rows)

    def estatisticas(self, filme_id: int, formato: str, condicao: str, antes_de: str,
                     janela_dias: int) -> Estatisticas:
        """Mínima histórica e mediana dos últimos N dias do grupo (filme, formato, condição).

        A mediana usa o MENOR preço total de cada coleta, que representa o preço do filme naquele momento.
        Só entram coletas anteriores a `antes_de`.
        """
        grupo = (filme_id, formato, condicao)
        r = self.conn.execute(
            """SELECT MIN(preco + COALESCE(frete, 0)) AS m, COUNT(DISTINCT data_coleta) AS n
               FROM historico_precos
               WHERE filme_id = ? AND formato = ? AND condicao = ? AND data_coleta < ?""",
            (*grupo, antes_de),
        ).fetchone()
        inicio = (datetime.fromisoformat(antes_de) - timedelta(days=janela_dias)).isoformat(timespec="seconds")
        minimos = [x["m"] for x in self.conn.execute(
            """SELECT MIN(preco + COALESCE(frete, 0)) AS m FROM historico_precos
               WHERE filme_id = ? AND formato = ? AND condicao = ? AND data_coleta >= ? AND data_coleta < ?
               GROUP BY data_coleta""",
            (*grupo, inicio, antes_de),
        )]
        return Estatisticas(
            minimo=r["m"], mediana=statistics.median(minimos) if minimos else None,
            amostras=len(minimos), coletas=r["n"],
        )

    def historico(self, termo: str, limite: int = 30) -> List[sqlite3.Row]:
        from .catalog import chave_filme
        return self.conn.execute(
            """SELECT c.titulo_ptbr, c.titulo_original, h.formato, h.condicao, h.loja, h.titulo_anuncio,
                      h.preco, h.frete, h.preco + COALESCE(h.frete, 0) AS total, h.url, h.data_coleta
               FROM historico_precos h JOIN catalogo_canonico c ON c.id = h.filme_id
               WHERE c.titulo_ptbr LIKE ? OR c.titulo_original LIKE ?
                  OR h.filme_id IN (SELECT filme_id FROM aliases WHERE chave LIKE ?)
               ORDER BY h.data_coleta DESC, total ASC LIMIT ?""",
            (f"%{termo}%", f"%{termo}%", f"%{chave_filme(termo) or termo}%", limite),
        ).fetchall()

    def catalogo(self, so_4k: bool = False, termo: Optional[str] = None, limite: int = 50) -> List[sqlite3.Row]:
        filtros, params = [], []
        if so_4k:
            filtros.append("c.tem_4k_oficial = 1")
        if termo:
            filtros.append("(c.titulo_ptbr LIKE ? OR c.titulo_original LIKE ?)")
            params += [f"%{termo}%", f"%{termo}%"]
        where = ("WHERE " + " AND ".join(filtros)) if filtros else ""
        return self.conn.execute(
            f"""SELECT c.id, c.titulo_ptbr, c.titulo_original, c.ano, c.tem_4k_oficial, c.resolvido,
                       (SELECT COUNT(*) FROM historico_precos h WHERE h.filme_id = c.id) AS anuncios,
                       (SELECT MIN(h.preco + COALESCE(h.frete,0)) FROM historico_precos h
                         WHERE h.filme_id = c.id AND h.formato = '4k') AS min_4k,
                       (SELECT MIN(h.preco + COALESCE(h.frete,0)) FROM historico_precos h
                         WHERE h.filme_id = c.id AND h.formato = '1080p') AS min_1080p,
                       (SELECT GROUP_CONCAT(DISTINCT e.formato) FROM edicoes e
                         WHERE e.filme_id = c.id AND e.tem_ptbr = 1) AS ptbr
                FROM catalogo_canonico c {where}
                ORDER BY anuncios DESC, c.id LIMIT ?""",
            (*params, limite),
        ).fetchall()

    def resumo(self) -> dict:
        q = lambda sql: self.conn.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "filmes": q("SELECT COUNT(*) FROM catalogo_canonico"),
            "resolvidos": q("SELECT COUNT(*) FROM catalogo_canonico WHERE resolvido = 1"),
            "com_4k_oficial": q("SELECT COUNT(*) FROM catalogo_canonico WHERE tem_4k_oficial = 1"),
            "edicoes": q("SELECT COUNT(*) FROM edicoes"),
            "edicoes_com_idiomas": q("SELECT COUNT(*) FROM edicoes WHERE tem_ptbr IS NOT NULL"),
            "precos": q("SELECT COUNT(*) FROM historico_precos"),
        }

    # ---------- alertas ----------
    def alerta_ja_enviado(self, filme_id: int, url: str, data: str, total: float) -> bool:
        """True se já alertou este anúncio hoje, ou em qualquer dia por preço igual ou menor."""
        return self.conn.execute(
            """SELECT 1 FROM alertas_enviados
               WHERE filme_id = ? AND url = ? AND (data_alerta = ? OR preco_total <= ?)""",
            (filme_id, url, data, total),
        ).fetchone() is not None

    def registrar_alerta(self, filme_id: int, formato: str, url: str, motivos: List[str],
                         total: float, data: str) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT OR IGNORE INTO alertas_enviados
                       (filme_id, formato, url, motivos, preco_total, data_alerta, enviado_em)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (filme_id, formato, url, " | ".join(motivos), total, data,
                 datetime.now().isoformat(timespec="seconds")),
            )
