"""Fluxo IF -> Clube FII -> Fundos.NET, informe mensal de CRI e avisos, com os sites simulados."""
import sys
from pathlib import Path

import pandas as pd
import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import clubefii as C  # noqa: E402
import coleta  # noqa: E402
import cri as R  # noqa: E402
import fnet  # noqa: E402
from falso import EMISSOES, SEM_FUNDOSNET, SessaoFalsa, Universo, informe_xml, mes_atras  # noqa: E402


def carteira(cods):
    return pd.DataFrame({"codigo_if": cods, "isin": "", "apelido": "", "observacao": ""})


def clientes(s):
    return fnet.Cliente(sessao=s, espera=0), C.Clube(sessao=s, espera=0)


TODOS = ["26G3806750", "26G3806752", "24C1976344"]


@pytest.fixture(scope="module")
def cheia(tmp_path_factory):
    s = SessaoFalsa(Universo())
    b = coleta.Base.carregar(tmp_path_factory.mktemp("cri") / "data")
    cli, clube = clientes(s)
    r = coleta.rodar(b, cli, carteira(TODOS), clube)
    b.salvar()
    return b, r, s


def test_clube_fii_le_isin_da_pagina_real():
    html = ('<title>26G3806750 - Informações do CRI - Emissão 177, Série 1 | Clube FII</title>'
            '<meta name="description" content="CRI 26G3806750, emissão 177, série 1, ISIN: BRVERTCRIEC4 - Info">')
    d = C.ler_pagina(html, "https://www.clubefii.com.br/cri/26G3806750/isin-BRVERTCRIEC4")
    assert d == {"isin": "BRVERTCRIEC4", "titulo": "26G3806750 - Informações do CRI - Emissão 177, Série 1 | Clube FII",
                 "emissao": "177", "serie": "1"}
    assert C.ler_pagina(html)["isin"] == "BRVERTCRIEC4"            # sem o redirecionamento
    assert C.codigo_if(" 26g3806750 ") == "26G3806750" and not C.if_valido("XPTO")


def test_fluxo_completo(cheia):
    b, r, s = cheia
    assert r["cris_encontrados"] == 2 and r["cris_sem_fundosnet"] == []      # 3 CRIs em 2 certificados
    c = b.cris.set_index("codigo_if")
    assert c.at["26G3806750", "isin"] == "BRVERTCRIEC4" and c.at["26G3806750", "id_fnet"] == "27375"
    assert c.at["26G3806750", "situacao"] == "achado pelo ISIN"
    # 2ª série: o nome do certificado só tem o ISIN da 1ª -> busca pela emissão, confirmada no informe
    assert c.at["26G3806752", "id_fnet"] == "27375" and "emissão" in c.at["26G3806752", "situacao"]
    assert c.at["24C1976344", "id_fnet"] == "30001"
    assert "12585" not in set(b.cris["id_fnet"])                             # a outra emissão 177 não entra
    assert s.chamadas.count("clube") == 3                                    # um acesso ao Clube FII por CRI


def test_documentos_e_janela_de_6_meses(cheia):
    b, r, s = cheia
    assert set(b.documentos["id_fnet"]) == {"27375", "30001"}
    assert (pd.to_datetime(b.documentos["data_entrega"]) >= coleta.agora() - pd.Timedelta(days=186)).all()
    assert "Termo de Securitização" not in set(b.documentos["categoria"])     # entregue há 400 dias


def test_informe_mensal_por_serie(cheia):
    b, r, s = cheia
    i = b.informes
    assert set(i["isin"]) == {"BRVERTCRIEC4", "BRVERTCRIED2", "BRRBRACRIN72"}  # só as séries da carteira
    assert "BRIMWLCRIK05" not in set(i["isin"])
    u = i[i["isin"] == "BRRBRACRIN72"].sort_values("competencia").iloc[-1]
    assert u["situacao"] == "Inadimplente" and float(u["subord_atual"]) < float(u["subord_minima"])
    assert float(u["inadimplencia"]) > 0.01 and float(u["inadimplencia_90"]) > 0
    sub = i[i["isin"] == "BRVERTCRIED2"].iloc[0]
    assert sub["classe"] == "Subordinada" and sub["codigo_if"] == "26G3806752" and float(sub["pu"]) > 0


def test_avisos_e_editais(cheia):
    b, r, s = cheia
    a = b.avisos
    fato = a[a["categoria"] == "Fato Relevante"].iloc[0]
    assert fato["assunto"] == "inadimplência" and "nao pagamento" in fato["trecho"]
    assert set(a.loc[a["categoria"] == "Aviso aos Investidores", "assunto"]) == {"pagamento"}
    assert b.editais["ordem_do_dia"].str.contains("waiver").all() and len(b.editais) == 2


def test_parser_com_xml_real():
    xml = informe_xml(EMISSOES[0], mes_atras(1), 1)
    linhas = R.informe_cri_xml(xml, 1)
    assert [x["codigo_if"] for x in linhas] == ["26G3806750", "26G3806752"]
    x = linhas[0]
    assert x["taxa"] == "CDI + 1,50%" and x["vencimento"] == "2031-05-20" and x["lastro"] == "CCB"
    assert abs(x["cobertura"] - (145_015_000 + 12_000_000) / 150_000_000) < 1e-9


def test_segunda_rodada_nao_repete(cheia, tmp_path):
    b, r, s = cheia
    n_clube, n_dl = s.chamadas.count("clube"), s.chamadas.count("downloadDocumento")
    r2 = coleta.rodar(b, *clientes(s)[:1], carteira(TODOS), clientes(s)[1])
    assert s.chamadas.count("clube") == n_clube                               # ISIN guardado: não volta ao Clube
    assert s.chamadas.count("downloadDocumento") == n_dl                      # nada novo para ler
    assert r2["documentos_novos"] == 0 and r2["n_falhas"] == 0


def test_falhas_viram_status(tmp_path):
    s = SessaoFalsa(Universo())
    b = coleta.Base.carregar(tmp_path)
    cli, clube = clientes(s)
    r = coleta.rodar(b, cli, carteira(["26G3806750", "XPTO", SEM_FUNDOSNET[0], "99Z9999999"]), clube)
    etapas = {(f["etapa"], f["alvo"]) for f in r["falhas"]}
    assert ("clube_fii", "XPTO") in etapas and ("clube_fii", "99Z9999999") in etapas
    assert ("fundosnet_busca", SEM_FUNDOSNET[0]) in etapas
    assert r["cris_encontrados"] == 1
    s2 = SessaoFalsa(Universo(), falhas={"clube": True})
    cli2, clube2 = clientes(s2)
    r2 = coleta.rodar(coleta.Base.carregar(tmp_path / "b"), cli2, carteira(["26G3806750"]), clube2)
    assert r2["falhas"][0]["etapa"] == "clube_fii" and r2["cris_encontrados"] == 0


def test_isin_da_planilha_dispensa_o_clube(tmp_path):
    s = SessaoFalsa(Universo())
    cart = carteira(["24C1976344"]).assign(isin="BRRBRACRIN72")
    cli, clube = clientes(s)
    coleta.rodar(coleta.Base.carregar(tmp_path), cli, cart, clube)
    assert s.chamadas.count("clube") == 0


def test_planilha_da_carteira(tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "CRIs"
    ws.append(["Código IF", "ISIN (opcional)", "Apelido (opcional)", "Observação (opcional)"])
    ws.append([" 26g3806750", None, "Solfácil sênior", None])
    ws.append([None, None, None, None])
    ws.append(["26G3806750", "", "repetido", ""])
    wb.save(tmp_path / "cris.xlsx")
    c = coleta.ler_carteira(tmp_path / "cris.xlsx")
    assert c["codigo_if"].tolist() == ["26G3806750"] and c["apelido"].iloc[0] == "Solfácil sênior"


def test_linha_de_comando(tmp_path, monkeypatch):
    s = SessaoFalsa(Universo())
    (tmp_path / "cris.csv").write_text("codigo_if;isin;apelido;observacao\n24C1976344;;;\n", encoding="utf-8")
    orig_f, orig_c = coleta.fnet.Cliente, coleta.C.Clube
    monkeypatch.setattr(coleta.fnet, "Cliente", lambda *a, **k: orig_f(sessao=s, espera=0))
    monkeypatch.setattr(coleta.C, "Clube", lambda *a, **k: orig_c(sessao=s, espera=0))
    assert coleta.main(["--dados", str(tmp_path / "data"), "--carteira", str(tmp_path / "cris.csv")]) == 0
    b = coleta.Base.carregar(tmp_path / "data")
    assert b.status["cris_encontrados"] == 1 and len(b.informes) == 6
