from pathlib import Path

import pytest

from bluray_monitor.alerts import formatar_mensagem, motivos_alerta
from bluray_monitor.collectors.amazon import AmazonColetor, _valor_perto
from bluray_monitor.collectors.base import parse_preco
from bluray_monitor.config import Settings, carregar
from bluray_monitor.db import Database, Estatisticas
from bluray_monitor.filters import corresponde_ao_filme, formato_compativel, motivo_descarte
from bluray_monitor.models import Anuncio, Filme

RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture
def s():
    return Settings()


@pytest.fixture
def cidade():
    return Filme("Cidade de Deus", "1080p", 70, titulo_original="City of God",
                 fora_de_catalogo=True, excluir=["cidade dos homens"])


@pytest.fixture
def iluminado():
    return Filme("O Iluminado", "4k", 120, titulo_original="The Shining")


def anuncio(titulo, **kw):
    kw.setdefault("preco", 50.0)
    kw.setdefault("url", "https://x/" + titulo)
    return Anuncio(loja="Teste", titulo=titulo, **kw)


# ---------- preços ----------
@pytest.mark.parametrize("txt,valor", [
    ("R$ 1.234,56", 1234.56), ("R$ 89,90", 89.90), ("$1,234.56", 1234.56),
    ("US$ 24.99", 24.99), ("R$ 1.299", 1299.0), ("R$\xa049,00", 49.0), (None, None), ("grátis", None),
])
def test_parse_preco(txt, valor):
    assert parse_preco(txt) == valor


def test_valor_perto_import_fees():
    t = "$18.47 Shipping & Import Fees Deposit to Brazil"
    assert _valor_perto(t, r"Shipping\s*&\s*Import Fees") == 18.47


def test_resolver_url_amazon():
    assert AmazonColetor.resolver_url("b07xyz1234") == ("https://www.amazon.com.br/dp/B07XYZ1234", False)
    assert AmazonColetor.resolver_url("global:B07XYZ1234") == ("https://www.amazon.com/dp/B07XYZ1234", True)


# ---------- filtros ----------
@pytest.mark.parametrize("titulo", [
    "Blu-ray Cidade de Deus Personalizado",
    "Cidade De Deus Bluray BD-R Dublado",
    "Cidade de Deus blu ray BDR",
    "Cidade de Deus Blu-ray com Menu Oficial",
    "Cidade de Deus Blu-ray box azul",
    "Cidade de Deus Blu-ray capa printada",
])
def test_descarta_pirataria(titulo, cidade, s):
    assert motivo_descarte(anuncio(titulo), cidade, s).startswith("termo suspeito")


def test_descarta_vendedor_blacklist(cidade, s):
    a = anuncio("Blu-ray Cidade de Deus", vendedor="4kultrahd")
    assert "blacklist" in motivo_descarte(a, cidade, s)


def test_descarta_novo_muitas_unidades_fora_catalogo(cidade, s):
    a = anuncio("Blu-ray Cidade de Deus Lacrado", condicao="novo", quantidade_disponivel=50)
    assert "fora de catálogo" in motivo_descarte(a, cidade, s)
    a.quantidade_disponivel = 3
    assert motivo_descarte(a, cidade, s) is None


def test_novo_muitas_unidades_ok_quando_em_catalogo(iluminado, s):
    a = anuncio("O Iluminado 4K Ultra HD + Blu-ray", condicao="novo", quantidade_disponivel=50)
    assert motivo_descarte(a, iluminado, s) is None


def test_aceita_original(cidade, s):
    assert motivo_descarte(anuncio("Blu-ray Cidade De Deus - Fernando Meirelles - Lacrado"), cidade, s) is None
    assert motivo_descarte(anuncio("City of God Blu-ray importado"), cidade, s) is None


def test_exclusoes_e_titulo(cidade, s):
    assert "excluído" in motivo_descarte(anuncio("Blu-ray Cidade dos Homens + Cidade de Deus"), cidade, s)
    assert "título" in motivo_descarte(anuncio("Blu-ray Tropa de Elite"), cidade, s)


def test_formato():
    assert formato_compativel("O Iluminado 4K UHD", "4k")
    assert not formato_compativel("O Iluminado Blu-ray", "4k")
    assert formato_compativel("Cidade de Deus Blu-ray", "1080p")
    assert formato_compativel("Cidade de Deus DVD + Blu-ray", "1080p")
    assert not formato_compativel("Cidade de Deus DVD", "1080p")


def test_cadastrado_pula_titulo(cidade, s):
    a = anuncio("Produto qualquer", cadastrado=True)
    assert motivo_descarte(a, cidade, s) is None
    a.titulo = "Produto qualquer personalizado"
    assert motivo_descarte(a, cidade, s) is not None


def test_millennium_alias():
    f = Filme("Millennium: Os Homens que Não Amavam as Mulheres", "1080p", 60,
              aliases=["Os Homens que Não Amavam as Mulheres"])
    assert corresponde_ao_filme("Blu-ray Os Homens Que Não Amavam As Mulheres Fincher", f)


# ---------- alertas ----------
def test_motivos(cidade, s):
    vazio = Estatisticas(None, None, 0)
    assert len(motivos_alerta(70, cidade, vazio, s)) == 1
    assert motivos_alerta(71, cidade, vazio, s) == []

    st = Estatisticas(minimo=90, media=120, amostras=5)
    m = motivos_alerta(90, cidade, st, s)
    assert any("mínima" in x for x in m) and any("média" in x for x in m)
    assert motivos_alerta(97, cidade, Estatisticas(90, 120, 5), s) == []  # 19% abaixo da média
    assert motivos_alerta(96, cidade, Estatisticas(90, 120, 2), s) == []  # poucas amostras


def test_mensagem_escapa_html(cidade):
    msg = formatar_mensagem(cidade, anuncio("Cidade <de> Deus & cia", frete=0.0), ["x"])
    assert "&lt;de&gt;" in msg and "frete grátis" in msg


# ---------- banco ----------
def test_db_estatisticas_e_alertas(cidade):
    db = Database(":memory:")
    db.sincronizar_filmes([cidade])
    assert cidade.id
    db.inserir_historico(cidade.id, [anuncio("a", preco=100, frete=10), anuncio("b", preco=90)], "2026-12-01T10:00:00")
    db.inserir_historico(cidade.id, [anuncio("c", preco=80, frete=20)], "2026-12-02T10:00:00")
    db.inserir_historico(cidade.id, [anuncio("d", preco=10)], "2026-10-01T10:00:00")  # fora da janela

    st = db.estatisticas(cidade.id, "2026-12-03T10:00:00", 30)
    assert st.minimo == 10
    assert st.amostras == 2 and st.media == pytest.approx(95)

    assert not db.alerta_ja_enviado(cidade.id, "u", "2026-12-03")
    db.registrar_alerta(cidade.id, "u", ["x"], 50, "2026-12-03")
    assert db.alerta_ja_enviado(cidade.id, "u", "2026-12-03")
    assert not db.alerta_ja_enviado(cidade.id, "u", "2026-12-04")


def test_wishlist_carrega():
    cfg = carregar(RAIZ / "wishlist.yaml")
    assert len(cfg.filmes) == 5
    assert {f.formato for f in cfg.filmes} == {"1080p", "4k"}
    assert "4KULTRAHD" in cfg.settings.vendedores_blacklist
