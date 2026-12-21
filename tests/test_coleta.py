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
    # VERT: o valor informado é o total da série
    assert x["base_valor"] == "total" and x["saldo"] == 99_000_000 and abs(x["pu"] - 990) < 1e-9
    total = 99_000_000 + 49_500_000
    assert abs(x["subordinacao"] - 49_500_000 / total) < 1e-9 and linhas[1]["subordinacao"] == 0
    assert abs(x["cobertura"] - (145_015_000 + 12_000_000) / total) < 1e-9
    assert abs(x["inadimplencia"] - 15_000 / 145_015_000) < 1e-12
    assert x["subord_atual"] == 0.18 and x["consistencia"] == ""          # o índice informado fica guardado


def test_parser_valor_unitario_e_inconsistente():
    """OPEA/RB informam o PU no campo do valor da série; há informes cujos números não fecham (BSEC)."""
    opea = dict(EMISSOES[0], sec="OPEA")
    x = R.informe_cri_xml(informe_xml(opea, mes_atras(1), 1), 1)[0]
    assert x["base_valor"] == "PU" and abs(x["saldo"] - 99_000_000) < 1 and abs(x["pu"] - 990) < 1e-6
    ruim = R.informe_cri_xml(informe_xml(EMISSOES[0], mes_atras(1), 1, passivo=2e11), 1)
    r = ruim[0]
    assert r["saldo"] and r["subordinacao"] is not None                      # sem referência: decide pela série
    xml = informe_xml(EMISSOES[0], mes_atras(1), 1).replace("140000000.00</CreditosAVencerSem", "1000000.00</CreditosAVencerSem") \
        .replace("5000000.00</CreditosAVencerCom", "0</CreditosAVencerCom").replace("<Outros>12000000.00", "<Outros>0")
    r = R.informe_cri_xml(xml, 1)[0]
    assert "não fecham" in r["consistencia"] and r["subordinacao"] is None and r["cobertura"] is None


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


def test_serie_dentro_da_faixa_do_certificado():
    """Série 505 da emissão 1: o Fundos.NET só mostra o certificado "Série(s):503 (+3)" com o ISIN da 503.
    O título do Clube FII vem com entidades HTML (Emiss&#xE3;o), como no site."""
    s = SessaoFalsa(Universo())
    d = C.Clube(sessao=s, espera=0).isin("21B0656307")
    assert d["isin"] == "BRFSECCRIDO8" and d["emissao"] == "1" and d["serie"] == "505"
    assert "Emissão" in d["titulo"]
    a = coleta.achar_no_fundosnet(fnet.Cliente(sessao=s, espera=0), d["isin"], "21B0656307", "1", "505")
    assert a["id_fnet"] == "5811" and "confirmado no informe" in a["situacao"]
    assert coleta._cobre_serie("X Série(s):503 (+3) Y", "506") and not coleta._cobre_serie("Série(s):503 (+3)", "507")
    assert coleta._cobre_serie("Série:2 Y", "2") and coleta._cobre_serie("Série(s):1 (+1)", "Única") is None


def test_emissao_refeita_do_titulo_guardado(tmp_path):
    """Rodada anterior guardou o título com entidades e sem emissão: a próxima rodada completa e acha a série."""
    s = SessaoFalsa(Universo())
    b = coleta.Base.carregar(tmp_path / "data")
    b.cris = pd.DataFrame([{c: "" for c in coleta.COLS_CRIS} | {
        "codigo_if": "26G3806752", "isin": "BRVERTCRIED2", "situacao": "não encontrado no Fundos.NET",
        "titulo_clube": "26G3806752 - Informa&#xE7;&#xF5;es do CRI - Emiss&#xE3;o 177, S&#xE9;rie 2 | Clube FII"}])
    cart = pd.DataFrame({"codigo_if": ["26G3806752"], "isin": [""], "apelido": [""], "observacao": [""]})
    coleta.resolver(cart, b, fnet.Cliente(sessao=s, espera=0), C.Clube(sessao=s, espera=0), [])
    r = b.cris.set_index("codigo_if").loc["26G3806752"]
    assert r["emissao"] == "177" and r["id_fnet"] == "27375"


def test_cri_novo_numa_carteira_com_historico(tmp_path):
    """CRI incluído depois: ainda não tem documentos guardados (a data da última entrega vinha NaN)."""
    s = SessaoFalsa(Universo())
    b = coleta.Base.carregar(tmp_path / "data")
    um = pd.DataFrame({"codigo_if": ["26G3806750"], "isin": [""], "apelido": [""], "observacao": [""]})
    coleta.rodar(b, fnet.Cliente(sessao=s, espera=0), um, C.Clube(sessao=s, espera=0))
    b.salvar()
    b = coleta.Base.carregar(tmp_path / "data")
    dois = pd.DataFrame({"codigo_if": ["26G3806750", "24C1976344"], "isin": ["", ""], "apelido": ["", ""],
                         "observacao": ["", ""]})
    coleta.rodar(b, fnet.Cliente(sessao=s, espera=0), dois, C.Clube(sessao=s, espera=0))
    assert not [f for f in b.status["falhas"] if f["etapa"].startswith("documentos")], b.status["falhas"]
    assert (b.documentos["id_fnet"].astype(str) == "30001").any()


def test_xml_com_bom():
    """Informe mensal servido com BOM (marca invisível no começo do arquivo) também é lido."""
    from falso import Resposta

    class S(SessaoFalsa):
        def get(self, url, params=None, timeout=None, **kw):
            return Resposta(200, b"\xef\xbb\xbf" + informe_xml(EMISSOES[0], mes_atras(1), 1).encode())
    x = fnet.Cliente(sessao=S(Universo()), espera=0).xml(123)
    assert x.startswith("<") and len(R.informe_cri_xml(x, "123", "1")) == 2
