"""O painel roda inteiro com dados simulados, vazio e com CRI não encontrado."""
import io
import os
import sys
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import clubefii as C  # noqa: E402
import coleta  # noqa: E402
import dados as D  # noqa: E402
import exportar as E  # noqa: E402
import fnet  # noqa: E402
from falso import SEM_FUNDOSNET, SessaoFalsa, Universo  # noqa: E402

CRIS = ["26G3806750", "26G3806752", "24C1976344", SEM_FUNDOSNET[0]]


def preparar(tmp, cods=CRIS):
    (tmp / "cris.csv").write_text("codigo_if;isin;apelido;observacao\n" + "".join(
        f"{c};;{'Apelido ' + c[-3:]};\n" for c in cods), encoding="utf-8")
    s = SessaoFalsa(Universo())
    b = coleta.Base.carregar(tmp / "data")
    coleta.rodar(b, fnet.Cliente(sessao=s, espera=0), coleta.ler_carteira(tmp / "cris.csv"), C.Clube(sessao=s, espera=0))
    b.salvar()
    os.environ.update(MONITOR_DATA_DIR=str(tmp / "data"), MONITOR_CARTEIRA=str(tmp / "cris.csv"), MONITOR_SEM_AUTO="1")
    return b


def rodar_app():
    at = AppTest.from_file(str(RAIZ / "app.py"), default_timeout=120)
    at.run()
    return at


def textos(at) -> str:
    return " ".join(m.value for m in at.markdown) + " ".join(str(c.value) for c in at.caption)


def test_painel_com_dados(tmp_path):
    preparar(tmp_path)
    at = rodar_app()
    assert not at.exception, at.exception
    tx = textos(at)                                             # página Hoje
    assert "série inadimplente" in tx and "inadimplência" in tx                     # alertas do CRI da OPEA
    assert "abaixo do mínimo" not in tx and "3 de 4 CRIs no Fundos.NET" in tx
    assert "?cri=" in tx                                                            # links para a ficha
    for pag in ["CRIs", "Ficha do CRI", "Consultar", "Fontes e dados"]:
        at.session_state["pag"] = pag
        at.run()
        assert not at.exception, (pag, at.exception)
        if pag == "Fontes e dados":
            tx = textos(at)
            assert "BRVERTCRIEC4" in tx and "não encontrado no Fundos.NET" in tx
    at.session_state["pag"] = "Ficha do CRI"
    at.session_state["ficha_cri"] = "24C1976344"                # ficha de um CRI: tudo dele, sem totais
    at.run()
    assert not at.exception, at.exception
    tx = textos(at)
    assert "Apelido 344" in tx and "série inadimplente" in tx and "Histórico mensal" in tx and "Cadastro" in tx


def test_painel_vazio(tmp_path):
    (tmp_path / "cris.csv").write_text("codigo_if;isin;apelido;observacao\n", encoding="utf-8")
    os.environ.update(MONITOR_DATA_DIR=str(tmp_path / "data"), MONITOR_CARTEIRA=str(tmp_path / "cris.csv"),
                      MONITOR_SEM_AUTO="1")
    at = rodar_app()
    assert not at.exception, at.exception


def test_tabelas_e_download(tmp_path):
    b = preparar(tmp_path)
    cart = coleta.ler_carteira(tmp_path / "cris.csv")
    cr = D.cris(b, cart)
    inf = D.informes(b)
    pn = D.painel(cr, inf)
    opea = pn[pn["codigo_if"] == "24C1976344"].iloc[0]
    assert "série inadimplente" in opea["sinal"] and "vencidos" in opea["sinal"]
    pag = D.pagamentos(inf, cr)
    assert len(pag) == 3 * 6 and (pag["total"] > 0).all()
    xls = pd.read_excel(io.BytesIO(E.excel([("Pagamentos", pag, "x"), ("Carteira", pn, "y")])), sheet_name=None)
    assert list(xls)[0] == "Leia-me" and len(xls["Pagamentos"]) == 18
    m = pd.read_excel(io.BytesIO(E.modelo_carteira(cart)), sheet_name=None)
    assert m["CRIs"]["Código IF"].tolist() == CRIS


def test_consulta_avulsa():
    s = SessaoFalsa(Universo())
    r = D.consultar("26G3806752", fnet.Cliente(sessao=s, espera=0), C.Clube(sessao=s, espera=0))
    assert r["isin"] == "BRVERTCRIED2" and r["achado"]["id_fnet"] == "27375"
    assert r["informe"]["classe"] == "Subordinada" and len(r["documentos"]) > 5
    with pytest.raises(C.ClubeErro):
        D.consultar("99Z9999999", fnet.Cliente(sessao=s, espera=0), C.Clube(sessao=s, espera=0))


def test_painel_sem_nenhum_cri(tmp_path):
    """Planilha de CRIs vazia (só o cabeçalho): o painel abre e pede os códigos."""
    (tmp_path / "cris.csv").write_text("codigo_if;isin;apelido;observacao\n", encoding="utf-8")
    os.environ.update(MONITOR_DATA_DIR=str(tmp_path / "data"), MONITOR_CARTEIRA=str(tmp_path / "cris.csv"),
                      MONITOR_SEM_AUTO="1")
    at = AppTest.from_file(str(RAIZ / "app.py"), default_timeout=120).run()
    assert not at.exception, at.exception
    for pag in ("CRIs", "Ficha do CRI", "Consultar", "Fontes e dados"):
        at.session_state["pag"] = pag
        at.run()
        assert not at.exception, (pag, at.exception)


def test_painel_antes_da_primeira_coleta(tmp_path):
    """CRIs na planilha, mas a coleta ainda não rodou (nenhum dado): todas as seções abrem."""
    (tmp_path / "cris.csv").write_text("codigo_if;isin;apelido;observacao\n26G3806750;;Teste;\n22L1211468;;;\n",
                                       encoding="utf-8")
    os.environ.update(MONITOR_DATA_DIR=str(tmp_path / "data"), MONITOR_CARTEIRA=str(tmp_path / "cris.csv"),
                      MONITOR_SEM_AUTO="1")
    at = AppTest.from_file(str(RAIZ / "app.py"), default_timeout=120).run()
    assert not at.exception, at.exception
    for pag in ("CRIs", "Ficha do CRI", "Consultar", "Fontes e dados"):
        at.session_state["pag"] = pag
        at.run()
        assert not at.exception, (pag, at.exception)
