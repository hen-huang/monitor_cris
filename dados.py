"""Tabelas do painel de CRIs, a partir da base da coleta (data/*.csv)."""
from __future__ import annotations

import copy
import re
from datetime import date

import numpy as np
import pandas as pd

import coleta
import cri as R
import fnet

NUM_INF = ["valor_integralizado", "qtd_certificados", "saldo", "pu", "rendimentos", "amortizacoes", "rentabilidade",
           "subord_minima", "subord_atual", "sobrecolateral", "emissao_saldo", "emissao_rendimentos",
           "emissao_amortizacoes", "cred_vencer_em_dia", "cred_vencer_com_atraso", "cred_vencidos", "pdd", "caixa",
           "parcelas_em_atraso", "venc_1_30", "venc_31_60", "venc_61_90", "venc_91_180", "venc_181_360",
           "venc_360_mais", "inadimplencia", "inadimplencia_90", "cobertura", "vlr_informado", "subordinacao"]
LIMITE_INAD = 0.05            # inadimplência (vencidos/créditos) que acende o alerta
CLUBE = "https://www.clubefii.com.br/cri/"


def hoje() -> date:
    return coleta.agora().date()


def link_clube(cod: str) -> str:
    return CLUBE + cod


def cris(base: coleta.Base, cart: pd.DataFrame) -> pd.DataFrame:
    """Carteira com o que o fluxo encontrou (ISIN no Clube FII, certificado no Fundos.NET)."""
    c = cart.merge(base.cris.drop(columns=["isin"], errors="ignore").rename(columns={}), on="codigo_if", how="left")
    c["isin"] = np.where(cart["isin"].values != "", cart["isin"].values,
                         cart["codigo_if"].map(base.cris.set_index("codigo_if")["isin"]).fillna("").values
                         if not base.cris.empty else "")
    for col in ("id_fnet", "nome_fnet", "situacao", "emissao", "serie_clube", "isin_planilha", "isin_clube",
                "status_clube", "id_por_isin", "via_isin", "id_por_if", "isin_informe", "conferencia",
                "conferencia_status"):
        c[col] = c[col].fillna("") if col in c.columns else ""
    # o ISIN oficial é o do informe mensal da série (planilha e Clube FII podem estar desatualizados)
    inf = base.informes
    if not inf.empty and "codigo_if" in inf.columns:
        ult = inf.sort_values("competencia").drop_duplicates("codigo_if", keep="last").set_index("codigo_if")["isin"]
        oficial = c["codigo_if"].map(ult).fillna("")
        c["isin"] = np.where(oficial != "", oficial, c["isin"])
    c["securitizadora"] = c["nome_fnet"].str.extract(r"^(.+?) CR[IA] ")[0].fillna("")
    ap, cod = c["apelido"].fillna("").astype(str), c["codigo_if"].fillna("").astype(str)
    c["rotulo"] = np.where(ap != "", ap + " · " + cod, cod)
    c["link_clube"] = c["codigo_if"].map(link_clube)
    return c


def informes(base: coleta.Base) -> pd.DataFrame:
    i = base.informes.copy()
    if i.empty:
        return i.assign(competencia=pd.Series(dtype="datetime64[ns]"))
    for c in NUM_INF:
        i[c] = pd.to_numeric(i[c], errors="coerce")
    i["competencia"] = pd.to_datetime(i["competencia"], errors="coerce")
    i["mes"] = i["competencia"].dt.to_period("M").dt.to_timestamp()
    i["folga_subord"] = i["subord_atual"] - i["subord_minima"]
    i["vencimento"] = pd.to_datetime(i["vencimento"], errors="coerce")
    i["link"] = i["doc_id"].map(fnet.link)
    # o mesmo mês pode vir em mais de uma versão: fica a mais recente
    i["versao_n"] = pd.to_numeric(i["versao"], errors="coerce").fillna(1)
    i = i.sort_values(["isin", "mes", "versao_n", "doc_id"]).drop_duplicates(["isin", "mes"], keep="last")
    return i.reset_index(drop=True)


def painel(cr: pd.DataFrame, inf: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por CRI da carteira com o último informe e a variação contra o mês anterior."""
    # sem informe nenhum ainda (primeira coleta): as mesmas colunas, vazias
    ult = inf.sort_values("mes").groupby("isin").tail(1).set_index("isin") if not inf.empty else pd.DataFrame()
    ant = inf.sort_values("mes").groupby("isin").nth(-2).set_index("isin") if len(inf) > 1 else pd.DataFrame()
    out = cr.copy()
    cols = ["competencia", "emissora", "classe", "serie", "lastro", "taxa", "vencimento", "situacao", "saldo", "pu",
            "rendimentos", "amortizacoes", "rentabilidade", "subord_minima", "subord_atual", "folga_subord",
            "inadimplencia", "inadimplencia_90", "cobertura", "rating", "concentracao", "agente_fiduciario",
            "valor_integralizado", "link", "codigo_if", "subordinacao", "consistencia", "base_valor", "qtd_certificados"]
    for c in cols:
        out["inf_" + c if c in ("situacao", "codigo_if", "link") else c] = out["isin"].map(ult[c]) if c in ult else np.nan
    if not ant.empty:
        out["inad_ant"] = out["isin"].map(ant["inadimplencia"])
        out["subord_ant"] = out["isin"].map(ant["subordinacao"])
        out["pu_ant"] = out["isin"].map(ant["pu"])
    else:
        out["inad_ant"] = out["subord_ant"] = out["pu_ant"] = np.nan
    out["var_inad"] = out["inadimplencia"] - out["inad_ant"]
    out["var_subord"] = out["subordinacao"] - out["subord_ant"]
    out["prazo_anos"] = (pd.to_datetime(out["vencimento"]) - pd.Timestamp(hoje())).dt.days / 365.25
    out["sinal"] = [sinal(r) for _, r in out.iterrows()]
    for c in NUM_INF:
        if c not in out:
            out[c] = np.nan
    return out


def sinal(r) -> str:
    """Resumo do que pede atenção num CRI (para a carteira e a aba Hoje).
    Só o que o informe diz de forma comparável entre securitizadoras: situação da série e créditos vencidos.
    Subordinação mínima e cobertura não acendem alerta (cada securitizadora preenche de um jeito)."""
    s = []
    sit = str(r.get("inf_situacao", "") or "").lower()
    if "inadimpl" in sit:
        s.append("série inadimplente")
    elif "atraso" in sit:
        s.append("série em atraso")
    if pd.notna(r.get("inadimplencia")) and r.get("inadimplencia") >= LIMITE_INAD:
        s.append(f"créditos vencidos {r['inadimplencia'] * 100:.1f}% do lastro".replace(".", ","))
    if pd.notna(r.get("var_inad")) and r.get("var_inad") > 0.01:
        s.append("vencidos subindo")
    if pd.notna(r.get("var_subord")) and r.get("var_subord") < -0.02:
        s.append("subordinação caindo")
    if r.get("qtd_certificados") == 0:
        s.append("série sem certificados em circulação")
    if str(r.get("consistencia", "") or "") not in ("", "nan"):
        s.append("valores do informe não fecham (confira o PDF)")
    if not r.get("id_fnet"):
        s.append("não encontrado no Fundos.NET")
    return "; ".join(s)


def documentos(base: coleta.Base, cr: pd.DataFrame) -> pd.DataFrame:
    d = base.documentos.copy()
    if d.empty:
        return d.assign(entrega=pd.Series(dtype="datetime64[ns]"), cris="", link="")
    d["entrega"] = pd.to_datetime(d["data_entrega"], errors="coerce")
    pares = coleta.certificados(cr).merge(cr[["codigo_if", "rotulo"]], on="codigo_if")
    por_id = pares.groupby("id")["rotulo"].agg(lambda s: ", ".join(sorted(set(s))))
    d["cris"] = d["id_fnet"].map(por_id).fillna("")
    d = d[d["cris"] != ""]
    d["link"] = d["id"].map(fnet.link)
    d["destaque"] = (d["alta_prioridade"] == "1") | d["categoria"].isin(["Fato Relevante"])
    d["ref"] = d["data_referencia"]
    return d.sort_values("entrega", ascending=False).reset_index(drop=True)


def avisos(base: coleta.Base, docs: pd.DataFrame) -> pd.DataFrame:
    a = base.avisos.copy()
    if a.empty or docs.empty:
        return pd.DataFrame(columns=["entrega", "cris", "categoria", "assunto", "trecho", "link", "alerta"])
    a = a.merge(docs[["id", "cris", "entrega", "link"]], left_on="doc_id", right_on="id", how="inner")
    a["alerta"] = a["assunto"].isin(R.ALERTA) | (a["categoria"] == "Fato Relevante")
    return a.sort_values("entrega", ascending=False).reset_index(drop=True)


def aditamentos(base: coleta.Base, cr: pd.DataFrame) -> pd.DataFrame:
    """Aditamentos ao termo de securitização (histórico inteiro), com o resumo e os CRIs de cada certificado."""
    cols = ["entrega", "cris", "codigos", "ordinal", "aprovacao", "motivo", "alteracoes", "assuntos", "relevante", "link",
            "paginas", "lido"]
    a = base.aditamentos.copy() if base.aditamentos is not None else pd.DataFrame()
    if a.empty or cr.empty:
        return pd.DataFrame(columns=cols)
    pares = coleta.certificados(cr).merge(cr[["codigo_if", "rotulo"]], on="codigo_if")
    a["cris"] = a["id_fnet"].map(pares.groupby("id")["rotulo"].agg(lambda s: ", ".join(sorted(set(s))))).fillna("")
    a["codigos"] = a["id_fnet"].map(pares.groupby("id")["codigo_if"].agg(lambda s: ", ".join(sorted(set(s))))).fillna("")
    a = a[a["cris"] != ""].copy()
    a["entrega"] = pd.to_datetime(a["data_entrega"], errors="coerce")
    a["link"] = a["doc_id"].map(fnet.link)
    for c in cols:
        if c not in a:
            a[c] = ""
    a["_n"] = pd.to_numeric(a["ordinal"].fillna("").str.extract(r"(\d+)")[0], errors="coerce").fillna(0)
    return a.sort_values(["entrega", "_n"], ascending=False).drop(columns="_n").reset_index(drop=True)


def assembleias(base: coleta.Base, docs: pd.DataFrame, ref: date | None = None) -> pd.DataFrame:
    ref = ref or hoje()
    cols = ["data", "cris", "tipo", "documentos", "situacao", "ordem_do_dia", "link_edital", "link_ata", "link"]
    if docs.empty:
        return pd.DataFrame(columns=cols)
    a = docs[docs["categoria"].isin(coleta.CAT_ASSEMBLEIA)].copy()
    if a.empty:
        return pd.DataFrame(columns=cols)
    ed = base.editais.set_index("doc_id")["ordem_do_dia"].to_dict() if not base.editais.empty else {}
    a["data"] = pd.to_datetime(a["data_referencia"], format="%d/%m/%Y %H:%M", errors="coerce").fillna(
        pd.to_datetime(a["data_referencia"], format="%d/%m/%Y", errors="coerce"))
    a["chave"] = a["id_fnet"] + "|" + a["data_referencia"].str[:10]
    linhas = []
    for _, g in a.sort_values("entrega").groupby("chave", sort=False):
        p = g.iloc[-1]
        esp = list(dict.fromkeys(e for e in g["especie"] if e))
        tem_ata = any(re.search(r"Ata|Sum[aá]rio|Mapa", e) for e in esp)
        if pd.isna(p["data"]):
            sit = "sem data"
        elif p["data"].date() >= ref and not tem_ata:
            sit = "a realizar"
        else:
            sit = "realizada" if tem_ata else "sem ata ainda"

        def link_de(rx, g=g):
            m = g[g["especie"].str.contains(rx, na=False)]
            return m.iloc[-1]["link"] if not m.empty else ""
        ordem = next((ed[i] for i in reversed(list(g["id"])) if ed.get(i)), "")
        linhas.append({"data": p["data"], "cris": p["cris"], "tipo": p["tipo"] or "Assembleia",
                       "documentos": " · ".join(esp), "situacao": sit, "ordem_do_dia": ordem,
                       "link_edital": link_de("Edital|Proposta|Consulta"), "link_ata": link_de("Ata|Sum[aá]rio"),
                       "link": p["link"]})
    return pd.DataFrame(linhas, columns=cols).sort_values("data", ascending=False, na_position="last") \
        .reset_index(drop=True)


def pagamentos(inf: pd.DataFrame, cr: pd.DataFrame) -> pd.DataFrame:
    """Juros e amortização pagos por mês em cada CRI (do informe mensal), com PU no fim do mês."""
    if inf.empty:
        return pd.DataFrame(columns=["mes", "rotulo", "isin", "rendimentos", "amortizacoes", "total", "pu", "saldo",
                                     "qtd_certificados", "juros_por_cert", "amort_por_cert"])
    rot = cr[cr["isin"] != ""].drop_duplicates("isin").set_index("isin")["rotulo"]
    p = inf[inf["isin"].isin(rot.index)].copy()
    p["rotulo"] = p["isin"].map(rot)
    p["total"] = p["rendimentos"].fillna(0) + p["amortizacoes"].fillna(0)
    p["juros_por_cert"] = p["rendimentos"] / p["qtd_certificados"]
    p["amort_por_cert"] = p["amortizacoes"] / p["qtd_certificados"]
    return p[["mes", "rotulo", "isin", "rendimentos", "amortizacoes", "total", "pu", "saldo", "qtd_certificados",
              "juros_por_cert", "amort_por_cert", "link"]].sort_values(["mes", "rotulo"], ascending=[False, True]) \
        .reset_index(drop=True)


def alertas(pn: pd.DataFrame, avs: pd.DataFrame, ass: pd.DataFrame, ref: date | None = None,
            adt: pd.DataFrame | None = None) -> list[tuple]:
    """(nível, texto, link) da aba Hoje: só risco de crédito, avisos relevantes dos últimos 30 dias e divergência
    na conferência ISIN × CETIP. Assembleias e cadastro têm lugar próprio no painel."""
    ref = ref or hoje()
    out = []
    com = (pn[(pn["sinal"] != "") & (pn["id_fnet"].fillna("") != "")] if {"id_fnet", "sinal"} <= set(pn.columns)
           else pn.iloc[0:0])
    for _, r in com.iterrows():
        nivel = "neg" if any(k in r["sinal"] for k in ("inadimplente", "em atraso", "vencidos")) else "warn"
        out.append((nivel, f"<b>{r['rotulo']}</b> · {r['sinal']}", r.get("inf_link", "") or r.get("link_clube", "")))
    if "conferencia_status" in pn:
        for _, r in pn[pn["conferencia_status"] == "atenção"].iterrows():
            out.append(("warn", f"<b>{r['rotulo']}</b> · divergência ISIN × CETIP: {r['conferencia']}", ""))
    if not avs.empty:
        rec = avs[avs["alerta"] & (avs["entrega"] >= pd.Timestamp(ref) - pd.Timedelta(days=30))]
        for _, a in rec.iterrows():
            out.append(("neg" if a["assunto"] in ("vencimento antecipado", "inadimplência") else "warn",
                        f"<b>{a['cris']}</b> · {a['categoria']} de {a['entrega']:%d/%m}"
                        + ("" if a["assunto"] in ("outros", "PDF sem texto") else f" sobre <b>{a['assunto']}</b>"),
                        a["link"]))
    if adt is not None and not adt.empty:
        rec = adt[adt["entrega"] >= pd.Timestamp(ref) - pd.Timedelta(days=30)]
        for _, a in rec.iterrows():
            tema = ", ".join(str(a["assuntos"]).split("; ")[:2]) if a["assuntos"] else ""
            out.append(("warn" if a["relevante"] == "1" else "info",
                        f"<b>{a['cris']}</b> · {a['ordinal'] or 'aditamento'} ao termo em {a['entrega']:%d/%m}"
                        + (f" sobre <b>{tema}</b>" if tema else ""), a["link"]))
    ordem = {"neg": 0, "warn": 1}
    return sorted(out, key=lambda a: ordem.get(a[0], 2))


_RX_SEC = __import__("re").compile(
    r"\b(COMPANHIA|CIA\.?)\s+(BRASILEIRA\s+)?DE\s+SECURITIZA\S*|\bSECUR\S*|\bS\.?\s?/?A\.?$|(?<![.\w])SEC\b|\bS\.A\.",
    __import__("re").I)


def curto(nome: str) -> str:
    """Nome curto da securitizadora: "HABITASEC SECURITIZADORA S.A." -> "Habitasec"."""
    n = _RX_SEC.sub(" ", str(nome or "")).strip(" .-,")
    n = __import__("re").split(r"\s+(?:DE|DO|DA|DOS|DAS)\s+", " ".join(n.split()), flags=__import__("re").I)[0]
    return n.title() if n else ""


# ------------------------------------------------------------------ ao vivo e consulta avulsa
def atualizar_ao_vivo(base: coleta.Base, cart: pd.DataFrame, cliente: fnet.Cliente | None = None):
    nova = coleta.Base(pasta=base.pasta)
    for nome in coleta.Base.ARQUIVOS:
        setattr(nova, nome, getattr(base, nome).copy())
    nova.status = copy.deepcopy(base.status)
    resumo = coleta.rodar(nova, cliente or fnet.Cliente(tentativas=2, timeout=(10, 30)), cart, None, leve=True)
    nova.status = {**(base.status or {}), "ao_vivo": resumo}
    return nova, resumo


def consultar(cod: str, cliente: fnet.Cliente | None = None, clube=None) -> dict:
    """Consulta avulsa de um CRI pelo IF, ao vivo: Clube FII -> Fundos.NET -> documentos e último informe."""
    import clubefii as C
    cliente = cliente or fnet.Cliente(tentativas=2, timeout=(10, 30))
    clube = clube or C.Clube()
    d = clube.isin(cod)
    achado = coleta.achar_no_fundosnet(cliente, d["isin"], d["if"], d["emissao"], d["serie"])
    res = {**d, "achado": achado, "documentos": pd.DataFrame(), "informe": None}
    if not achado:
        return res
    docs = cliente.listar_certificado(int(achado["id_fnet"]), max_paginas=3)
    res["documentos"] = pd.DataFrame([{**coleta._doc(x, achado["id_fnet"]), "link": fnet.link(x["id"])} for x in docs])
    inf = next((x for x in docs if "Informe Mensal" in (x.get("tipoDocumento") or "")), None)
    if inf:
        linhas = R.informe_cri_xml(cliente.xml(inf["id"]), inf["id"])
        res["informe"] = next((x for x in linhas if x["isin"] == d["isin"] or x["codigo_if"] == d["if"]), None)
        res["informe_link"] = fnet.link(inf["id"])
    return res
