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
    assert d == {"isin": "BRVERTCRIEC4", "isin_invalido": "", "titulo": "26G3806750 - Informações do CRI - Emissão 177, Série 1 | Clube FII",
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
    assert "BRIMWLCRIK08" not in set(i["isin"])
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


def test_consulta_dobrada_isin_e_cetip(tmp_path):
    """ISIN da planilha e do Clube FII conferidos entre si; certificado pelo ISIN e pelo CETIP; informe confirma."""
    s = SessaoFalsa(Universo())
    cart = carteira(["24C1976344", "26G3806752"]).assign(isin=["BRRBRACRIN72", ""])
    cli, clube = clientes(s)
    b = coleta.Base.carregar(tmp_path)
    coleta.rodar(b, cli, cart, clube)
    assert s.chamadas.count("clube") == 2                     # o Clube FII é consultado mesmo com ISIN na planilha
    r = b.cris.set_index("codigo_if")
    a = r.loc["24C1976344"]
    assert a["isin_planilha"] == a["isin_clube"] == a["isin_informe"] == "BRRBRACRIN72"
    assert a["conferencia_status"] == "ok" and "planilha = Clube FII" in a["conferencia"]
    assert "confirma CETIP + ISIN" in a["conferencia"] and a["id_por_isin"] == "30001" and a["id_por_if"] == "-"
    v = r.loc["26G3806752"]                                   # 2ª série: certificado pela emissão, confirmado no informe
    assert v["id_fnet"] == "27375" and v["conferencia_status"] == "ok" and "ISIN só do Clube FII" in v["conferencia"]
    # rodada seguinte: nada a consultar de novo
    antes = len(s.chamadas)
    coleta.rodar(b, cli, cart, clube)
    assert "clube" not in s.chamadas[antes:] and s.chamadas[antes:].count("listarFundos") == 0


def test_conferencia_aponta_divergencias(tmp_path):
    """Planilha com o ISIN de outra série: o painel mostra a divergência e o informe diz qual é o certo."""
    s = SessaoFalsa(Universo())
    cart = carteira(["26G3806752"]).assign(isin="BRVERTCRIEC4")          # ISIN da série 1 na linha da série 2
    cli, clube = clientes(s)
    b = coleta.Base.carregar(tmp_path)
    coleta.rodar(b, cli, cart, clube)
    r = b.cris.set_index("codigo_if").loc["26G3806752"]
    assert r["conferencia_status"] == "atenção"
    assert "ISIN da planilha BRVERTCRIEC4 ≠ Clube FII BRVERTCRIED2" in r["conferencia"]
    assert r["isin_informe"] == "BRVERTCRIED2" and "confirma o ISIN do Clube FII (BRVERTCRIED2)" in r["conferencia"]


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


def test_isin_digito_verificador():
    """Validação do ISIN (ISO 6166, Luhn), como no script de coleta de ISIN."""
    assert C.isin_valido("BRHBSCCRI5A1") and C.isin_valido("BRVERTCRIEC4") and C.isin_valido("BRECOACRAI74")
    assert not C.isin_valido("BRHBSCCRI5A2") and not C.isin_valido("BRVERTCRIEC") and not C.isin_valido("")
    assert C.if_valido("CRA025000MJ") and C.if_valido("25J05591264") and not C.if_padrao("25J05591264")
    d = C.ler_pagina("<title>X</title>", "https://www.clubefii.com.br/cri/X/isin-BRHBSCCRI5A2")
    assert d["isin"] == "" and d["isin_invalido"] == "BRHBSCCRI5A2"


def test_codigos_que_o_clube_nao_resolve(tmp_path):
    """404, página sem ISIN, código de CRA e código de 11 caracteres; e não repete a busca na rodada seguinte."""
    s = SessaoFalsa(Universo())
    clube = C.Clube(sessao=s, espera=0)
    with pytest.raises(C.ClubeErro, match="ISIN não informado"):
        clube.isin("20I0941573")
    with pytest.raises(C.ClubeErro, match="HTTP 404.*fora do formato"):
        clube.isin("25J05591264")
    assert clube.isin("CRA025000MJ")["isin"] == "BRECOACRAI74"
    b = coleta.Base.carregar(tmp_path / "data")
    cart = pd.DataFrame({"codigo_if": ["26G3806750", "20I0941573", "25J05591264", "CRA025000MJ"],
                         "isin": [""] * 4, "apelido": [""] * 4, "observacao": [""] * 4})
    cli = fnet.Cliente(sessao=s, espera=0)
    coleta.rodar(b, cli, cart, clube)
    sit = b.cris.set_index("codigo_if")["situacao"]
    assert sit["20I0941573"] == "Clube FII: ISIN não informado"
    assert sit["25J05591264"].startswith("Clube FII: página não encontrada")
    assert sit["CRA025000MJ"] == "não encontrado no Fundos.NET" and sit["26G3806750"] == "achado pelo ISIN"
    antes = len(s.chamadas)
    coleta.rodar(b, cli, cart, clube)                         # mesma hora: não procura de novo os que falharam
    assert s.chamadas[antes:].count("clube") == 0
    # o ISIN informado na planilha refaz o caminho na hora
    cart.loc[cart["codigo_if"] == "20I0941573", "isin"] = "BRVERTCRIEC4"
    coleta.rodar(b, cli, cart, clube)
    assert b.cris.set_index("codigo_if").loc["20I0941573", "id_fnet"] == "27375"
    # ISIN com dígito errado na planilha vira aviso, sem consulta
    cart.loc[cart["codigo_if"] == "25J05591264", "isin"] = "BRHBSCCRI5A2"
    coleta.rodar(b, cli, cart, clube, completo=True)
    assert "inválido" in b.cris.set_index("codigo_if").loc["25J05591264", "situacao"]


def test_cri_que_sai_da_carteira_sai_da_base(tmp_path):
    s = SessaoFalsa(Universo())
    b = coleta.Base.carregar(tmp_path / "data")
    dois = pd.DataFrame({"codigo_if": ["26G3806750", "24C1976344"], "isin": ["", ""], "apelido": ["", ""],
                         "observacao": ["", ""]})
    coleta.rodar(b, fnet.Cliente(sessao=s, espera=0), dois, C.Clube(sessao=s, espera=0))
    assert (b.documentos["id_fnet"] == "30001").any()
    coleta.rodar(b, fnet.Cliente(sessao=s, espera=0), dois.iloc[:1], C.Clube(sessao=s, espera=0))
    assert not (b.documentos["id_fnet"] == "30001").any() and list(b.cris["codigo_if"]) == ["26G3806750"]
    assert not (b.informes["codigo_if"] == "24C1976344").any()


def test_achado_pelo_codigo_if_e_cra(tmp_path):
    """Certificado cujo nome termina no código IF (sem ISIN no Clube FII) e um CRA por emissão e série."""
    import falso
    falso.EMISSOES.append({"id": 1502, "sec": "RBCAPITALRES", "emissao": "4", "lastro": "Recebíveis",
                           "texto": "RBCAPITALRES CRI Emissão:4 Série:55 GOIABEIRAS EMPRESA D 01/2013 13A0016692",
                           "series": [("13A0016692", "BRRBRACRI0Z5", "Única", "55")]})
    falso.EMISSOES.append({"id": 17396, "sec": "ECO SEC AGRO", "emissao": "378", "lastro": "CPR",
                           "texto": "ECO SEC AGRO CRA Emissão:378 Série(s):1 (+1) COOP. INTEGRADA 01/2025 BRECOACRAI66",
                           "series": [("CRA025000MH", "BRECOACRAI66", "Sênior", "1"),
                                      ("CRA025000MJ", "BRECOACRAI74", "Sênior", "2")]})
    try:
        s = SessaoFalsa(Universo())
        cli = fnet.Cliente(sessao=s, espera=0)
        a = coleta.achar_no_fundosnet(cli, "", "13A0016692")
        assert a["id_fnet"] == "1502" and a["situacao"] == "achado pelo código IF"
        a = coleta.achar_no_fundosnet(cli, "BRECOACRAI74", "CRA025000MJ", "378", "2")
        assert a["id_fnet"] == "17396" and "confirmado no informe" in a["situacao"]
        b = coleta.Base.carregar(tmp_path / "data")
        cart = pd.DataFrame({"codigo_if": ["13A0016692"], "isin": [""], "apelido": [""], "observacao": [""]})
        clube = C.Clube(sessao=s, espera=0)          # 13A0016692 não existe no Clube FII simulado (404)
        coleta.rodar(b, cli, cart, clube)
        r = b.cris.set_index("codigo_if").loc["13A0016692"]
        assert r["id_fnet"] == "1502" and "sem ISIN no Clube FII" in r["situacao"]
        assert (b.informes["codigo_if"] == "13A0016692").any()      # o ISIN vem do informe
        antes = len(s.chamadas)
        coleta.rodar(b, cli, cart, clube)
        assert "clube" not in s.chamadas[antes:]                    # já resolvido: não procura de novo
    finally:
        del falso.EMISSOES[-2:]


def test_cri_com_dois_cadastros_no_fundosnet(tmp_path):
    """O ISIN leva a um certificado e o CETIP a outro cadastro do mesmo CRI: os dois são acompanhados."""
    import falso
    import dados as D
    falso.EMISSOES.append({"id": 9284, "sec": "VERTCIASEC", "emissao": "177", "lastro": "CCB",
                           "texto": "VERTCIASEC CRI Emissão:177 Série:1 Lotes 12/2022 26G3806750",
                           "series": [("26G3806750", "BRVERTCRIEC4", "Sênior", "1")]})
    try:
        s = SessaoFalsa(Universo())
        cli, clube = clientes(s)
        b = coleta.Base.carregar(tmp_path)
        cart = carteira(["26G3806750"])
        coleta.rodar(b, cli, cart, clube)
        r = b.cris.set_index("codigo_if").loc["26G3806750"]
        assert r["id_por_isin"] == "27375" and r["id_por_if"] == "9284" and r["id_fnet"] == "27375"
        assert r["conferencia_status"] == "ok" and "2 certificados" in r["conferencia"]
        assert {"27375", "9284"} <= set(b.documentos["id_fnet"])                # documentos dos dois cadastros
        docs = D.documentos(b, D.cris(b, cart.assign(apelido="Solfácil")))
        assert set(docs.loc[docs["id_fnet"] == "9284", "cris"]) == {"Solfácil · 26G3806750"}
    finally:
        del falso.EMISSOES[-1]


def test_aditamentos_historico_inteiro(tmp_path):
    """Aditamentos de todo o histórico (não só dos 6 meses): texto guardado e resumo; não relê na rodada seguinte."""
    s = SessaoFalsa(Universo())
    cli, clube = clientes(s)
    b = coleta.Base.carregar(tmp_path)
    coleta.rodar(b, cli, carteira(["26G3806750"]), clube)
    a = b.aditamentos
    assert len(a) == 2 and set(a["lido"]) == {"1"} and set(a["id_fnet"]) == {"27375"}
    for doc_id in a["doc_id"]:
        assert (tmp_path / "aditamentos" / f"{doc_id}.txt").exists()
    antigo = a.sort_values("data_entrega").iloc[0]
    assert "remuneração" in antigo["assuntos"] and "vencimento e prazo" in antigo["assuntos"]
    b.salvar()
    b2 = coleta.Base.carregar(tmp_path)
    coleta.rodar(b2, cli, carteira(["26G3806750"]), clube)
    p = b2.processados
    assert set(p.loc[p["etapa"] == "aditamento", "tentativas"]) == {"1"}           # cada PDF lido uma vez só
    assert set(p.loc[p["etapa"] == "adt_historico", "tentativas"]) == {"1"}        # histórico listado uma vez
    assert len(b2.aditamentos) == 2
    assert not [f for f in b2.status["falhas"] if f["etapa"] == "aditamentos"]
