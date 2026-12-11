from pathlib import Path

import pytest

from bluray_monitor.alerts import Oferta, formato_alvo_permite, mensagens_resumo, motivos_alerta
from bluray_monitor.catalog import chave_filme, detectar_formato, eh_nao_filme, titulo_exibicao
from bluray_monitor.catalog.resolver import Resolver
from bluray_monitor.collectors.amazon import AmazonColetor, _valor_perto, parse_detalhes
from bluray_monitor.collectors.base import parse_preco
from bluray_monitor.config import Settings, carregar
from bluray_monitor.db import Database, Estatisticas, FilmeCanonico
from bluray_monitor.filters import (
    corresponde_ao_filme, formato_compativel, motivo_descarte, motivo_descarte_geral,
)
from bluray_monitor.models import Anuncio, Filme

RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture
def s():
    return Settings()


@pytest.fixture
def cidade():
    return Filme("Cidade de Deus", "1080p", 70, titulo_original="City of God",
                 fora_de_catalogo=True, excluir=["cidade dos homens"])


def anuncio(titulo, **kw):
    kw.setdefault("preco", 50.0)
    kw.setdefault("url", "https://x/" + titulo)
    kw.setdefault("loja", "Teste")
    return Anuncio(titulo=titulo, **kw)


def canonico(**kw):
    base = dict(id=1, titulo_ptbr="X", titulo_original=None, ano=None, tem_4k_oficial=False,
                resolvido=True, prioridade=False, preco_alvo=None, fora_de_catalogo=False)
    base.update(kw)
    return FilmeCanonico(**base)


# ---------- preços ----------
@pytest.mark.parametrize("txt,valor", [
    ("R$ 1.234,56", 1234.56), ("R$ 89,90", 89.90), ("$1,234.56", 1234.56),
    ("US$ 24.99", 24.99), ("R$ 1.299", 1299.0), ("R$\xa049,00", 49.0), (None, None), ("grátis", None),
])
def test_parse_preco(txt, valor):
    assert parse_preco(txt) == valor


def test_valor_perto_import_fees():
    assert _valor_perto("$18.47 Shipping & Import Fees Deposit to Brazil", r"Shipping\s*&\s*Import Fees") == 18.47


def test_resolver_url_amazon():
    assert AmazonColetor.resolver_url("b07xyz1234") == ("https://www.amazon.com.br/dp/B07XYZ1234", False)
    assert AmazonColetor.resolver_url("global:B07XYZ1234") == ("https://www.amazon.com/dp/B07XYZ1234", True)


def test_parse_detalhes_idiomas():
    d = parse_detalhes(["Idioma ‏ : ‎ Inglês", "Dublado: ‏ : ‎ Alemão, Português",
                        "Legendas: : Espanhol", "Número de discos : 2", "Descontinuado pelo fabricante : Sim"])
    assert d == {"idioma": "Inglês", "dublagens": "Alemão, Português", "legendas": "Espanhol",
                 "discos": 2, "descontinuado": 1, "tem_ptbr": 1}
    assert parse_detalhes(["Subtitles: : French", "Language : English"])["tem_ptbr"] == 0
    assert "tem_ptbr" not in parse_detalhes(["Estúdio : Warner"])


# ---------- normalização / catálogo ----------
@pytest.mark.parametrize("titulo,chave", [
    ("Blu-ray Cidade De Deus - Lacrado Dublado", "cidade deus"),
    ("Anúncio patrocinado – O Iluminado 4K Ultra HD + Blu-ray (2 discos) Edição Especial", "iluminado"),
    ("Blade Runner: The Final Cut (4k UHD BD) [Blu-ray]", "blade runner final cut"),
    ("Steelbook Duna Parte 2 4K UHD Importado 2024", "duna parte 2"),
])
def test_chave_filme(titulo, chave):
    assert chave_filme(titulo) == chave


def test_titulo_exibicao_mantem_acentos():
    assert titulo_exibicao("Blu-ray Estrada para Perdição Lacrado") == "Estrada para Perdição"


def test_detectar_formato_e_nao_filme():
    assert detectar_formato("O Iluminado 4K UHD") == "4k"
    assert detectar_formato("Cidade de Deus Blu-ray") == "1080p"
    assert detectar_formato("Cidade de Deus DVD") is None
    assert eh_nao_filme("Smart TV 4K 55 polegadas")
    assert eh_nao_filme("Jogo PS4 Blu-ray") and not eh_nao_filme("Jogos Vorazes Blu-ray")


def test_descarte_geral(s):
    assert motivo_descarte_geral(anuncio("Interestelar Blu-ray Lacrado"), s) is None
    assert "termo suspeito" in motivo_descarte_geral(anuncio("Interestelar BD-R 4K"), s)
    assert "não é filme" in motivo_descarte_geral(anuncio("Projetor 4K Full HD"), s)
    assert "formato" in motivo_descarte_geral(anuncio("Interestelar DVD"), s)


class FakeExterno:
    def __init__(self, tabela):
        self.tabela = tabela
        self.chamadas = 0

    def __call__(self, titulo):
        self.chamadas += 1
        return self.tabela.get(titulo)


def test_resolver_agrupa_e_mapeia_pt_en():
    db = Database(":memory:")
    r = Resolver(db)
    fake = FakeExterno({"Cidade de Deus": {"tmdb_id": 598, "titulo_ptbr": "Cidade de Deus",
                                           "titulo_original": "Cidade de Deus", "ano": 2002}})
    r.consultar_externo = fake
    a = r.resolver("Blu-ray Cidade de Deus Lacrado")
    b = r.resolver("CIDADE DE DEUS [Blu-ray] dublado")  # mesma chave: sem consulta externa
    assert a == b and fake.chamadas == 1
    c = r.resolver("Blu-ray Cidade de Deuss")  # erro de digitação: rapidfuzz
    assert c == a and fake.chamadas == 1
    assert db.filme(a).ano == 2002 and db.filme(a).resolvido


def test_resolver_nao_mistura_sequencias():
    db = Database(":memory:")
    r = Resolver(db)
    r.consultar_externo = lambda t: None
    assert r.resolver("Toy Story 2 Blu-ray") != r.resolver("Toy Story 3 Blu-ray")


def test_resolver_provisorio_e_mescla():
    db = Database(":memory:")
    r = Resolver(db)
    r.consultar_externo = lambda t: None
    prov = r.resolver("Sangue Negro Blu-ray")
    assert not db.filme(prov).resolvido
    db.inserir_historico(prov, "1080p", "usado", [anuncio("x", preco=30)], "2026-12-01T10:00:00")
    r.consultar_externo = lambda t: {"tmdb_id": 7345, "titulo_ptbr": "Sangue Negro",
                                     "titulo_original": "There Will Be Blood"}
    assert r.resolver_provisorios(10) == 1
    novo = r.resolver("There Will Be Blood Blu-ray")
    assert db.filme(novo).tmdb_id == 7345
    assert db.estatisticas(novo, "1080p", "usado", "2026-12-02T00:00:00", 30).minimo == 30


# ---------- prioridades (filtro clássico) ----------
@pytest.mark.parametrize("titulo", [
    "Blu-ray Cidade de Deus Personalizado", "Cidade De Deus Bluray BD-R Dublado",
    "Cidade de Deus blu ray BDR", "Cidade de Deus Blu-ray com Menu Oficial",
    "Cidade de Deus Blu-ray box azul", "Cidade de Deus Blu-ray capa printada",
])
def test_descarta_pirataria(titulo, cidade, s):
    assert motivo_descarte(anuncio(titulo), cidade, s).startswith("termo suspeito")


def test_descarta_vendedor_blacklist_e_estoque(cidade, s):
    assert "blacklist" in motivo_descarte(anuncio("Blu-ray Cidade de Deus", vendedor="4kultrahd"), cidade, s)
    a = anuncio("Blu-ray Cidade de Deus Lacrado", condicao="novo", quantidade_disponivel=50)
    assert "fora de catálogo" in motivo_descarte(a, cidade, s)


def test_formato_e_titulo(cidade, s):
    assert formato_compativel("Cidade de Deus DVD + Blu-ray", "1080p")
    assert not formato_compativel("Cidade de Deus DVD", "1080p")
    assert "excluído" in motivo_descarte(anuncio("Blu-ray Cidade dos Homens + Cidade de Deus"), cidade, s)
    assert corresponde_ao_filme("City of God Blu-ray importado", cidade)


# ---------- alertas ----------
def test_motivos(s):
    vazio = Estatisticas(None, None, 0, 0)
    assert len(motivos_alerta(25, "1080p", vazio, s)) == 1          # faixa de oportunidade
    assert motivos_alerta(26, "1080p", vazio, s) == []
    assert len(motivos_alerta(100, "4k", vazio, s)) == 1
    assert len(motivos_alerta(60, "1080p", vazio, s, preco_alvo=70)) == 1

    st = Estatisticas(minimo=90, mediana=120, amostras=5, coletas=5)
    m = motivos_alerta(89, "4k", st, s)
    assert any("mínima" in x for x in m) and any("mediana" in x for x in m)
    assert not any("mínima" in x for x in motivos_alerta(90, "4k", st, s))   # igualar não é nova mínima
    assert motivos_alerta(91, "1080p", Estatisticas(90, 120, 5, 5), s) == []  # 24% abaixo
    assert motivos_alerta(80, "1080p", Estatisticas(70, 120, 2, 2), s) == []  # poucas coletas


def test_teto_tecnico(s):
    com4k = canonico(tem_4k_oficial=True)
    sem4k = canonico(tem_4k_oficial=False)
    assert formato_alvo_permite("1080p", sem4k, {}, None, 30, s)
    assert formato_alvo_permite("4k", com4k, {}, 100, 100, s)
    # 4K com PT-BR existe e está barato -> 1080p não alerta
    assert not formato_alvo_permite("1080p", com4k, {"4k": True}, 90, 50, s)
    # 4K sem PT-BR conhecido -> 1080p é fallback
    assert formato_alvo_permite("1080p", com4k, {"4k": False}, 90, 50, s)
    # 4K custa mais que o dobro -> fallback
    assert formato_alvo_permite("1080p", com4k, {"4k": True}, 200, 50, s)


def test_resumo_quebra_mensagens():
    o = Oferta(canonico(titulo_ptbr="Filme <A>"), "4k", "novo", anuncio("t", frete=0.0), ["x"], "dublado: Português")
    msgs = mensagens_resumo([o] * 60)
    assert len(msgs) > 1 and all(len(m) <= 4096 for m in msgs)
    assert "&lt;A&gt;" in msgs[0] and "frete grátis" in msgs[0]


# ---------- banco ----------
def test_estatisticas_por_grupo_e_mediana():
    db = Database(":memory:")
    fid = db.criar_provisorio("Filme")
    for dia, preco in [("01", 100), ("02", 80), ("03", 90)]:
        db.inserir_historico(fid, "4k", "novo", [anuncio("a", preco=preco), anuncio("b", preco=preco + 50)],
                             f"2026-12-{dia}T10:00:00")
    db.inserir_historico(fid, "4k", "usado", [anuncio("c", preco=10)], "2026-12-02T10:00:00")
    st = db.estatisticas(fid, "4k", "novo", "2026-12-04T00:00:00", 30)
    assert st.minimo == 80 and st.mediana == 90 and st.amostras == 3 and st.coletas == 3


def test_alerta_nao_repete():
    db = Database(":memory:")
    fid = db.criar_provisorio("Filme")
    db.registrar_alerta(fid, "4k", "u", ["x"], 50, "2026-12-03")
    assert db.alerta_ja_enviado(fid, "u", "2026-12-03", 40)   # mesmo dia
    assert db.alerta_ja_enviado(fid, "u", "2026-12-05", 50)   # mesmo preço outro dia
    assert not db.alerta_ja_enviado(fid, "u", "2026-12-05", 45)  # caiu mais


def test_banco_antigo_e_preservado(tmp_path):
    import sqlite3
    antigo = tmp_path / "precos.db"
    sqlite3.connect(antigo).execute("CREATE TABLE filmes_monitorados (id INTEGER)").connection.commit()
    Database(antigo).close()
    assert (tmp_path / "precos_v1.db").exists()


def test_config_carrega():
    cfg = carregar(RAIZ / "config.yaml")
    assert cfg.filmes == [] and cfg.settings.descoberta_ativa
    assert "4KULTRAHD" in cfg.settings.vendedores_blacklist


def test_verificacao_4k_cache(tmp_path):
    from bluray_monitor.db import Database
    db = Database(str(tmp_path / "v.db"))
    fid = db.criar_provisorio("Força Sinistra")
    assert db.verificacao_4k(fid) is None
    db.salvar_verificacao_4k(fid, False)
    assert db.verificacao_4k(fid) is False
    assert not db.filme(fid).tem_4k_oficial
    db.salvar_verificacao_4k(fid, True)
    assert db.verificacao_4k(fid) is True
    assert db.filme(fid).tem_4k_oficial


def test_intercala_4k_e_bluray():
    from types import SimpleNamespace
    from bluray_monitor.pipeline import _intercalar
    ofs = [SimpleNamespace(formato="1080p", peso=10 + i) for i in range(10)] + \
          [SimpleNamespace(formato="4k", peso=10.1), SimpleNamespace(formato="4k", peso=10.2)]
    out = _intercalar(ofs, 5)
    assert [o.formato for o in out] == ["4k", "1080p", "4k", "1080p", "1080p"]
    assert out[1].peso == 19  # melhor Blu-ray primeiro


def test_painel_gera(tmp_path, s):
    from bluray_monitor.db import Database
    from bluray_monitor.models import Anuncio
    from bluray_monitor import painel
    db = Database(tmp_path / "p.db")
    fid = db.criar_provisorio("Matrix")
    a = Anuncio(loja="Enjoei", titulo="matrix 4k", preco=90.0, url="https://x/1", frete=10.0, condicao="usado")
    db.inserir_historico(fid, "4k", "usado", [a], "2026-12-01T10:00:00")
    db.inserir_historico(fid, "4k", "usado", [Anuncio(loja="Enjoei", titulo="matrix 4k", preco=70.0,
                                                      url="https://x/2", condicao="usado")], "2026-12-02T10:00:00")
    linhas = painel.dados(db, s)
    assert len(linhas) == 1 and linhas[0]["p"] == 70.0 and linhas[0]["mn"] == 100.0 and linhas[0]["nc"] == 2
    html = painel.gerar(db, s, tmp_path / "painel.html").read_text()
    assert "/*DADOS*/null" not in html and "Matrix" in html


def test_numero_do_titulo_nao_e_ano():
    assert chave_filme("Blade Runner 2049 [Blu-ray]") != chave_filme("Blade Runner (1982) [Blu-ray]")


CARD_SCHINDLER = """Schindler's List
4,8
4,8 de 5 estrelas
 (4,2 mil)
DVD
Preço, página do produto
R$ 85,71
R$85
,
71
Economize R$ 15,00 nas compras de 2 ou mais
Entrega R$ 12,90: sex., 25 de dez.
Adicionar ao carrinho
Blu-ray
Preço, página do produto
R$ 103,04
R$103
,
04
em até 3x de
R$ 34,36
Entrega GRÁTIS: ter., 29 de dez.
Mais opções de compra
R$ 60,00 (3 ofertas de produtos novos)
4K Ultra HD
Preço, página do produto
R$ 136,35
Entrega R$ 12,90: 28 - 29 de jan."""


def test_secoes_card_amazon():
    from bluray_monitor.collectors.amazon import formato_da_secao, secoes_card
    links = [{"txt": "DVD", "href": "https://a/dp/AAAAAAAAA1"}, {"txt": "Blu-ray", "href": "https://a/dp/AAAAAAAAA2"},
             {"txt": "4K Ultra HD", "href": "https://a/dp/AAAAAAAAA3"}]
    s = secoes_card(CARD_SCHINDLER, links)
    assert [(x["rotulo"], parse_preco(x["preco"]), x["frete"]) for x in s] == [
        ("DVD", 85.71, 12.9), ("Blu-ray", 103.04, 0.0), ("4K Ultra HD", 136.35, 12.9)]
    assert s[2]["href"].endswith("AAAAAAAAA3")
    assert [formato_da_secao(x["rotulo"], "Schindler's List", i == 0) for i, x in enumerate(s)] == [None, "1080p", "4k"]
    # título 4K com rótulo "Blu-ray": vale só para a edição principal
    assert formato_da_secao("Blu-ray", "Schindler's List (4K Ultra HD + Blu-ray)", True) == "4k"
    assert formato_da_secao("Blu-ray", "Schindler's List (4K Ultra HD + Blu-ray)", False) is None
