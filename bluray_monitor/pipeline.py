"""Uma execução: coleta -> filtro -> catálogo canônico -> histórico -> ofertas no Telegram."""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional, Sequence, Tuple

from .alerts import Oferta, Telegram, brl, formato_alvo_permite, mensagens_resumo, motivos_alerta
from .catalog import chave_filme, detectar_formato
from .catalog.normalize import selo_oficial, titulo_exibicao
from . import painel
from .catalog.resolver import Resolver
from .collectors import AmazonColetor, Cambio, Coletor, EnjoeiColetor, MercadoLivreColetor, Navegador
from .config import Config, Settings
from .db import Database
from .filters import motivo_descarte, motivo_descarte_geral
from .models import Anuncio, Filme

log = logging.getLogger(__name__)

LOJAS = ("amazon", "mercadolivre", "enjoei")  # Amazon primeiro: é a evidência de 4K oficial


def montar_coletores(s: Settings, lojas: Sequence[str], nav: Navegador) -> Dict[str, Coletor]:
    c: Dict[str, Coletor] = {}
    if "amazon" in lojas:
        c["amazon"] = AmazonColetor(s, nav, Cambio(s.cambio_usd_brl_fallback))
    if "mercadolivre" in lojas:
        c["mercadolivre"] = MercadoLivreColetor(s)
    if "enjoei" in lojas:
        c["enjoei"] = EnjoeiColetor(s, nav)
    return c


def _condicao(a: Anuncio) -> str:
    return "usado" if (a.condicao or "novo") not in ("novo", "new") else "novo"


def _idiomas(row) -> Optional[str]:
    if not row:
        return None
    partes = []
    if row["dublagens"]:
        partes.append(f"dublado: {row['dublagens']}")
    if row["legendas"]:
        partes.append(f"legendas: {row['legendas']}")
    if not partes and row["idioma"]:
        partes.append(f"idioma: {row['idioma']}")
    return " · ".join(partes) or None


def _rodizio_titulos(c: Coletor, nome: str, db: Database, s, resumo) -> List[Anuncio]:
    """Busca pelo nome os filmes do catálogo há mais tempo sem busca nesta loja.

    A varredura genérica só alcança as primeiras páginas de cada loja; o rodízio garante que todo
    filme do catálogo (inclusive os do --seed-tmdb) seja procurado de tempos em tempos.
    """
    n = s.buscas_por_titulo.get(nome, 0)
    out: List[Anuncio] = []
    feitas = 0
    for r in db.proximos_para_buscar(nome, n) if n else []:
        try:
            achados = c.buscar_titulo(r["titulo_ptbr"])
        except Exception:  # noqa: BLE001
            log.exception("[%s] falha na busca por '%s'", nome, r["titulo_ptbr"])
            continue
        if achados is None:  # bloqueio (CAPTCHA/403): tenta de novo na próxima execução
            log.warning("[%s] rodízio interrompido (loja bloqueou)", nome)
            break
        db.marcar_buscado(r["id"], nome)
        out += achados
        feitas += 1
        c.pausa()
    resumo["buscas_titulo"] += feitas
    if n:
        log.info("[%s] rodízio de títulos: %d buscas, %d anúncios", nome, feitas, len(out))
    return out


def _peso(motivos: List[str], total: float, teto: Optional[float]) -> float:
    """Mais motivos primeiro; depois, o quanto está abaixo do teto do formato (comparável entre 4K e 1080p)."""
    return len(motivos) * 10 + (1 - total / teto if teto else 0)


def _intercalar(ofertas: List[Oferta], limite: int) -> List[Oferta]:
    """Alterna 4K e Blu-ray, para os Blu-rays de R$ 15 não ocuparem todas as vagas."""
    filas = {f: sorted((o for o in ofertas if o.formato == f), key=lambda o: o.peso, reverse=True)
             for f in ("4k", "1080p")}
    out: List[Oferta] = []
    while len(out) < limite and any(filas.values()):
        for f in ("4k", "1080p"):
            if filas[f] and len(out) < limite:
                out.append(filas[f].pop(0))
    return out


def executar(cfg: Config, db: Database, lojas: Sequence[str] = LOJAS, dry_run: bool = False,
             descoberta: Optional[bool] = None) -> Dict[str, int]:
    s = cfg.settings
    data_coleta = datetime.now().isoformat(timespec="seconds")
    hoje = data_coleta[:10]
    resolver = Resolver(db, s.max_resolucoes_externas)
    resumo = defaultdict(int)

    # prioridades (opcionais) viram filmes do catálogo canônico
    prioridades: List[Tuple[Filme, int]] = []
    for f in cfg.filmes:
        fid = resolver.resolver(f.titulo_pt)
        if fid is None:
            continue
        for nome in [f.titulo_original, *f.aliases]:
            if nome:
                resolver._alias(chave_filme(nome), fid)
        prioridades.append((f, fid))
    db.definir_prioridades((fid, f.preco_alvo, f.fora_de_catalogo) for f, fid in prioridades)

    nav = Navegador(s)
    coletores = montar_coletores(s, lojas, nav)
    brutos: List[Tuple[Anuncio, Optional[int]]] = []
    grupos: Dict[Tuple[int, str, str], List[Anuncio]] = defaultdict(list)
    try:
        # ---------- coleta ----------
        for nome in LOJAS:
            c = coletores.get(nome)
            if not c:
                continue
            for f, fid in prioridades:
                try:
                    aceitos = [a for a in c.coletar(f) if not motivo_descarte(a, f, s)]
                    c.enriquecer(aceitos)
                    brutos += [(a, fid) for a in aceitos]
                except Exception:  # noqa: BLE001
                    log.exception("[%s] falha na prioridade %s", nome, f)
            if s.descoberta_ativa if descoberta is None else descoberta:
                try:
                    achados = c.descobrir()
                except Exception:  # noqa: BLE001
                    log.exception("[%s] falha na varredura", nome)
                    achados = []
                for a in achados:
                    motivo = motivo_descarte_geral(a, s)
                    if motivo:
                        resumo["descartados"] += 1
                        log.debug("[%s] descartado (%s): %s", nome, motivo, a.titulo)
                    else:
                        brutos.append((a, None))
                log.info("[%s] varredura: %d anúncios", nome, len(achados))
                achados = _rodizio_titulos(c, nome, db, s, resumo)
                for a in achados:
                    motivo = motivo_descarte_geral(a, s)
                    if motivo:
                        resumo["descartados"] += 1
                        log.debug("[%s] descartado (%s): %s", nome, motivo, a.titulo)
                    else:
                        brutos.append((a, None))

        # ---------- catálogo canônico + regra antipirataria do 4K ----------
        trava_4k = s.bloquear_4k_nao_oficial and db.catalogo_4k_pronto(s.min_catalogo_4k_para_bloquear)
        if s.bloquear_4k_nao_oficial and not trava_4k:
            log.warning("trava de 4K falso desligada: catálogo de 4K oficiais ainda vazio "
                        "(rode: python -m bluray_monitor.catalog.sync --seed-4k)")
        vistos = set()
        a_verificar = defaultdict(list)
        amazon_bloqueada = False
        for a, fid in brutos:
            if a.url in vistos:
                continue
            vistos.add(a.url)
            fmt = detectar_formato(a.titulo) or "1080p"
            if fid is None:
                fid = resolver.resolver(a.titulo)
                if fid is None:
                    resumo["descartados"] += 1
                    continue
            if a.loja.startswith("Amazon"):
                ref = a.extra.get("asin") or a.url
                db.registrar_edicao(fid, a.loja, ref, a.url, fmt, a.titulo)
                db.marcar_4k(fid, a.loja) if fmt == "4k" else db.marcar_bluray(fid)
            elif (fmt == "4k" and trava_4k and a.loja not in s.lojas_sem_bloqueio_4k
                  and not selo_oficial(a.titulo) and not db.filme(fid).tem_4k_oficial):
                a_verificar[fid].append(a)
                continue
            grupos[(fid, fmt, _condicao(a))].append(a)

        # ---------- 4K fora do catálogo: confere na Amazon antes de descartar ----------
        # o catálogo de 4K não é completo; "não está no catálogo" não prova que é BD-R
        amazon = coletores.get("amazon")
        verificados = 0
        for fid, anuncios in a_verificar.items():
            ok = db.verificacao_4k(fid)
            if ok is None and amazon and not amazon_bloqueada and verificados < s.verificacoes_4k_por_execucao:
                f = db.filme(fid)
                verificados += 1
                ok = amazon.verificar_4k([f.titulo_original, f.titulo_ptbr] + [titulo_exibicao(x.titulo) for x in anuncios[:1]])
                if ok is None:
                    amazon_bloqueada = True
                else:
                    db.salvar_verificacao_4k(fid, ok)
            if ok:
                for a in anuncios:
                    grupos[(fid, "4k", _condicao(a))].append(a)
            elif ok is False and not db.filme(fid).resolvido:
                # título que não virou filme do TMDb (coleções, "duna + duna 2"...): a checagem pelo nome
                # não é confiável; grava o preço, mas sem alerta (o painel mostra "4K?")
                for a in anuncios:
                    grupos[(fid, "4k", _condicao(a))].append(a)
                resumo["4k_nao_confirmado"] += len(anuncios)
            elif ok is False:
                for a in anuncios:
                    resumo["4k_falso"] += 1
                    log.info("[%s] descartado (4K sem lançamento oficial = provável BD-R): %s", a.loja, a.titulo)
            else:
                resumo["4k_pendente"] += len(anuncios)
                for a in anuncios:
                    log.info("[%s] 4K ainda não verificado, fica para a próxima: %s", a.loja, a.titulo)

        # ---------- idiomas das edições (poucas por execução) ----------
        if amazon and s.detalhes_por_execucao:
            for e in db.edicoes_sem_detalhe(s.detalhes_por_execucao):
                d = amazon.detalhar(e["url"])
                if d is None:
                    break
                db.salvar_detalhe_edicao(e["id"], d)
                resumo["edicoes_detalhadas"] += 1
                amazon.pausa()
    finally:
        nav.fechar()

    # provisórios de execuções anteriores, com o que sobrou do orçamento de consultas
    if resolver.orcamento:
        resumo["provisorios_resolvidos"] = resolver.resolver_provisorios(resolver.orcamento)

    # ---------- histórico + ofertas ----------
    melhor_4k: Dict[int, float] = {}
    for (fid, fmt, _), anuncios in grupos.items():
        if fmt == "4k":
            melhor_4k[fid] = min([melhor_4k.get(fid, float("inf"))] + [a.total for a in anuncios])

    ofertas: List[Oferta] = []
    for (fid, fmt, cond), anuncios in grupos.items():
        anuncios.sort(key=lambda a: a.total)
        stats = db.estatisticas(fid, fmt, cond, data_coleta, s.janela_media_dias)
        if not dry_run:
            db.inserir_historico(fid, fmt, cond, anuncios, data_coleta)
        resumo["anuncios_validos"] += len(anuncios)
        melhor = anuncios[0]
        filme = db.filme(fid)
        motivos = motivos_alerta(melhor.total, fmt, stats, s, filme.preco_alvo if filme.prioridade else None)
        if not motivos:
            continue
        if fmt == "4k" and trava_4k and not filme.tem_4k_oficial and not selo_oficial(melhor.titulo) \
                and melhor.loja not in s.lojas_sem_bloqueio_4k:
            continue  # 4K não confirmado: fica no histórico/painel, mas não vira alerta
        if not formato_alvo_permite(fmt, filme, db.ptbr_por_formato(fid), melhor_4k.get(fid), melhor.total, s):
            continue
        if db.alerta_ja_enviado(fid, melhor.url, hoje, melhor.total):
            continue
        ofertas.append(Oferta(filme, fmt, cond, melhor, motivos, _idiomas(db.idiomas(fid, fmt)),
                              peso=_peso(motivos, melhor.total, s.teto_barato.get(fmt))))

    ofertas = _intercalar(ofertas, s.max_ofertas_por_execucao)
    resumo["filmes"] = len({k[0] for k in grupos})
    resumo["ofertas"] = len(ofertas)

    if ofertas:
        telegram = Telegram()
        enviado = True
        for msg in mensagens_resumo(ofertas):
            if dry_run or not telegram.configurado:
                print("\n" + msg)
                enviado = False
            else:
                enviado = telegram.enviar(msg) and enviado
        if enviado:
            for o in ofertas:
                db.registrar_alerta(o.filme.id, o.formato, o.anuncio.url, o.motivos, o.anuncio.total, hoje)
        for o in ofertas[:5]:
            log.info("oferta: %s %s %s (%s)", o.filme.nome, o.formato, brl(o.anuncio.total), o.anuncio.loja)

    if not dry_run and db.caminho:
        try:
            log.info("painel atualizado: %s", painel.gerar(db, s, db.caminho.with_name("painel.html")))
        except Exception:  # o painel nunca pode derrubar a coleta
            log.exception("falha ao gerar o painel")

    log.info("execução concluída: %s", dict(resumo))
    return dict(resumo)
