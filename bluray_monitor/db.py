"""Persistência em SQLite."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable, List, Optional, Union

from .models import Anuncio, Filme

SCHEMA = """
CREATE TABLE IF NOT EXISTS filmes_monitorados (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    titulo_pt        TEXT    NOT NULL,
    titulo_original  TEXT,
    formato          TEXT    NOT NULL CHECK (formato IN ('1080p', '4k')),
    preco_alvo       REAL    NOT NULL,
    fora_de_catalogo INTEGER NOT NULL DEFAULT 0,
    ativo            INTEGER NOT NULL DEFAULT 1,
    criado_em        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (titulo_pt, formato)
);

CREATE TABLE IF NOT EXISTS historico_precos (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    filme_id       INTEGER NOT NULL REFERENCES filmes_monitorados(id),
    loja           TEXT    NOT NULL,
    titulo_anuncio TEXT    NOT NULL,
    preco          REAL    NOT NULL,
    frete          REAL,
    url            TEXT    NOT NULL,
    condicao       TEXT,
    vendedor       TEXT,
    data_coleta    TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_historico_filme_data ON historico_precos (filme_id, data_coleta);

CREATE TABLE IF NOT EXISTS alertas_enviados (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    filme_id    INTEGER NOT NULL REFERENCES filmes_monitorados(id),
    url         TEXT    NOT NULL,
    motivos     TEXT    NOT NULL,
    preco_total REAL    NOT NULL,
    data_alerta TEXT    NOT NULL,  -- YYYY-MM-DD
    enviado_em  TEXT    NOT NULL,
    UNIQUE (filme_id, url, data_alerta)
);
"""


@dataclass
class Estatisticas:
    minimo: Optional[float]
    media: Optional[float]
    amostras: int  # número de coletas (execuções) na janela


class Database:
    def __init__(self, caminho: Union[str, Path]):
        if str(caminho) != ":memory:":
            Path(caminho).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(caminho))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ---------- filmes ----------
    def sincronizar_filmes(self, filmes: Iterable[Filme]) -> None:
        """Faz upsert da wishlist e desativa filmes que saíram dela."""
        filmes = list(filmes)
        with self.conn:
            self.conn.execute("UPDATE filmes_monitorados SET ativo = 0")
            for f in filmes:
                self.conn.execute(
                    """
                    INSERT INTO filmes_monitorados
                        (titulo_pt, titulo_original, formato, preco_alvo, fora_de_catalogo, ativo)
                    VALUES (?, ?, ?, ?, ?, 1)
                    ON CONFLICT (titulo_pt, formato) DO UPDATE SET
                        titulo_original  = excluded.titulo_original,
                        preco_alvo       = excluded.preco_alvo,
                        fora_de_catalogo = excluded.fora_de_catalogo,
                        ativo            = 1
                    """,
                    (f.titulo_pt, f.titulo_original, f.formato, f.preco_alvo, int(f.fora_de_catalogo)),
                )
                f.id = self.conn.execute(
                    "SELECT id FROM filmes_monitorados WHERE titulo_pt = ? AND formato = ?",
                    (f.titulo_pt, f.formato),
                ).fetchone()["id"]

    # ---------- histórico ----------
    def inserir_historico(self, filme_id: int, anuncios: Iterable[Anuncio], data_coleta: str) -> int:
        rows = [
            (filme_id, a.loja, a.titulo, a.preco, a.frete, a.url, a.condicao, a.vendedor, data_coleta)
            for a in anuncios
        ]
        with self.conn:
            self.conn.executemany(
                """
                INSERT INTO historico_precos
                    (filme_id, loja, titulo_anuncio, preco, frete, url, condicao, vendedor, data_coleta)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        return len(rows)

    def estatisticas(self, filme_id: int, antes_de: str, janela_dias: int) -> Estatisticas:
        """Mínima histórica e média dos últimos N dias, considerando só coletas anteriores a `antes_de`.

        A média é calculada sobre o MENOR preço total de cada coleta (execução),
        que representa "o preço do filme" naquele momento.
        """
        minimo = self.conn.execute(
            """
            SELECT MIN(preco + COALESCE(frete, 0)) AS m
            FROM historico_precos WHERE filme_id = ? AND data_coleta < ?
            """,
            (filme_id, antes_de),
        ).fetchone()["m"]

        inicio = (datetime.fromisoformat(antes_de) - timedelta(days=janela_dias)).isoformat(timespec="seconds")
        row = self.conn.execute(
            """
            SELECT AVG(m) AS media, COUNT(*) AS n FROM (
                SELECT MIN(preco + COALESCE(frete, 0)) AS m
                FROM historico_precos
                WHERE filme_id = ? AND data_coleta >= ? AND data_coleta < ?
                GROUP BY data_coleta
            )
            """,
            (filme_id, inicio, antes_de),
        ).fetchone()
        return Estatisticas(minimo=minimo, media=row["media"], amostras=row["n"])

    def historico(self, termo: str, limite: int = 30) -> List[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT f.titulo_pt, f.formato, h.loja, h.titulo_anuncio, h.preco, h.frete,
                   h.preco + COALESCE(h.frete, 0) AS total, h.url, h.data_coleta
            FROM historico_precos h JOIN filmes_monitorados f ON f.id = h.filme_id
            WHERE f.titulo_pt LIKE ? OR f.titulo_original LIKE ?
            ORDER BY h.data_coleta DESC, total ASC
            LIMIT ?
            """,
            (f"%{termo}%", f"%{termo}%", limite),
        ).fetchall()

    # ---------- alertas ----------
    def alerta_ja_enviado(self, filme_id: int, url: str, data: str) -> bool:
        return (
            self.conn.execute(
                "SELECT 1 FROM alertas_enviados WHERE filme_id = ? AND url = ? AND data_alerta = ?",
                (filme_id, url, data),
            ).fetchone()
            is not None
        )

    def registrar_alerta(self, filme_id: int, url: str, motivos: List[str], total: float, data: str) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT OR IGNORE INTO alertas_enviados
                    (filme_id, url, motivos, preco_total, data_alerta, enviado_em)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (filme_id, url, " | ".join(motivos), total, data, datetime.now().isoformat(timespec="seconds")),
            )
