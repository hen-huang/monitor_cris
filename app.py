"""Monitor de CRIs: painel público. Fluxo de dados: código IF (CETIP) → Clube FII (ISIN) → Fundos.NET.

Os dados vêm de data/ (coleta automática no GitHub) e o painel completa sozinho, ao vivo, com o que entrou no
Fundos.NET depois. A aba "Consultar um CRI" faz o fluxo inteiro na hora para qualquer código IF.
"""
from __future__ import annotations

import hashlib
import logging
import os
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

import clubefii as C  # noqa: E402
import coleta  # noqa: E402
import dados as D  # noqa: E402
import exportar as E  # noqa: E402
import fnet  # noqa: E402
import ui  # noqa: E402
from ui import (esc, fdata, fmes, grafico, mi, muted, num, panel_title, pct, reais, tiles)  # noqa: E402

st.set_page_config(page_title="Monitor de CRIs", page_icon="▮", layout="wide", initial_sidebar_state="collapsed")
logging.getLogger("streamlit.dataframe_util").setLevel(logging.ERROR)
ui.aplicar()

DATA = Path(os.environ.get("MONITOR_DATA_DIR", RAIZ / "data"))
CARTEIRA = Path(os.environ.get("MONITOR_CARTEIRA") or coleta.carteira_padrao())
REPO = "hen-huang/monitor_cris"
VIVO_MIN = int(os.environ.get("MONITOR_AO_VIVO_MIN", "30"))


def _assinatura() -> str:
    partes = []
    for p in [DATA / "status.json", CARTEIRA, DATA / "documentos.csv", DATA / "informes.csv", DATA / "cris.csv"]:
        try:
            partes.append(f"{p.name}:{p.stat().st_mtime_ns}:{p.stat().st_size}")
        except OSError:
            partes.append(f"{p.name}:-")
    return "|".join(partes)


@st.cache_data(ttl=300, show_spinner=False)
def carregar(_assin: str):
    return coleta.Base.carregar(DATA), coleta.ler_carteira(CARTEIRA)


# ───────────────────────────── busca ao vivo (em segundo plano) ─────────────────────────────
@st.cache_resource
def _vivo() -> dict:
    return {"base": None, "fim": "", "rodando": False, "inicio": 0.0, "erro": "", "resumo": None,
            "trava": threading.Lock()}


def disparar_busca(base_atual, cart_atual, forcar=False):
    v = _vivo()
    with v["trava"]:
        if v["rodando"] or (not forcar and time.time() - v["inicio"] < VIVO_MIN * 60):
            return
        v["rodando"], v["inicio"], v["erro"] = True, time.time(), ""

    def rodar():
        try:
            nova, resumo = D.atualizar_ao_vivo(base_atual, cart_atual)
            v["base"], v["resumo"], v["fim"] = nova, resumo, resumo["fim"]
        except Exception as e:  # noqa: BLE001
            v["erro"] = f"{type(e).__name__}: {e}"[:300]
        finally:
            v["rodando"] = False
    threading.Thread(target=rodar, daemon=True).start()


base, cart = carregar(_assinatura())
SNAP_FIM = base.status.get("fim", "")
viva = _vivo()
usando_vivo = viva["base"] is not None and viva["fim"] >= SNAP_FIM
if usando_vivo:
    base = viva["base"]
if not os.environ.get("MONITOR_SEM_AUTO") and not cart.empty:
    disparar_busca(base, cart)
REF = D.hoje()
AGORA = coleta.agora()


@st.cache_data(max_entries=3, show_spinner="Montando as tabelas…")
def derivar(_base, _cart, chave: str, ref):
    cr = D.cris(_base, _cart)
    inf = D.informes(_base)
    docs = D.documentos(_base, cr)
    pn = D.painel(cr, inf)
    avs = D.avisos(_base, docs)
    ass = D.assembleias(_base, docs, ref)
    return dict(cr=cr, inf=inf, docs=docs, pn=pn, avs=avs, ass=ass, pag=D.pagamentos(inf, cr),
                alertas=D.alertas(pn, avs, ass, ref))


_CHAVE = "|".join([_assinatura(), f"{viva['fim']}:{viva['inicio']}" if usando_vivo else "disco",
                   hashlib.sha1(cart.to_csv().encode()).hexdigest(), str(REF)])
_T = derivar(base, cart, _CHAVE, REF)
cr, inf, docs, pn, avs, ass, pag, ALERTAS = (_T["cr"], _T["inf"], _T["docs"], _T["pn"], _T["avs"], _T["ass"],
                                             _T["pag"], _T["alertas"])

# ───────────────────────────── cabeçalho ─────────────────────────────
c1, c2 = st.columns([3, 2])
with c1:
    st.markdown('<div class="hd-title">Monitor de CRIs</div>', unsafe_allow_html=True)
with c2:
    quando = (viva["fim"] if usando_vivo else "") or SNAP_FIM
    st.markdown(f'<div class="hd-stamp">Coleta: {esc(fdata(quando, hora=True) if quando else "—")}'
                + (f" · ao vivo às {viva['fim'][-5:]}" if usando_vivo else "")
                + (" · atualizando…" if viva["rodando"] else "")
                + f" · {int((cr['id_fnet'] != '').sum())} de {len(cr)} CRIs no Fundos.NET</div>",
                unsafe_allow_html=True)
    b1, b2 = st.columns(2)
    with b1:
        if st.button("Buscar novidades agora", width="stretch", disabled=viva["rodando"] or cart.empty):
            disparar_busca(base, cart, forcar=True)
            st.rerun()
    with b2:
        with st.popover("Fonte e atualização", width="stretch"):
            st.markdown(
                "- **Fluxo de cada CRI**: código IF (CETIP) → página do CRI no **Clube FII** (dá o ISIN) → "
                "**Fundos.NET**, modo certificados (documentos e informe mensal estruturado).\n"
                "- **Coleta programada no GitHub** nos dias úteis às 6h e de 2 em 2 horas das 16h30 às 0h30; "
                "também logo depois de uma mudança na carteira.\n"
                f"- **Com o painel aberto**, busca no Fundos.NET a cada {VIVO_MIN} minutos (e no botão).\n"
                "- Histórico: **6 meses**.\n"
                "- Subordinação é calculada pelos saldos das séries; vencidos e cobertura são da emissão inteira, como a "
                "securitizadora informa no informe mensal.")


@st.fragment(run_every=20)
def _vigia():
    v = _vivo()
    if v["fim"] and not v["rodando"] and v["fim"] != st.session_state.get("vivo_visto", ""):
        st.session_state["vivo_visto"] = v["fim"]
        if v["fim"] > SNAP_FIM:
            st.rerun(scope="app")


_vigia()

if cart.empty:
    st.info("A carteira está vazia: inclua códigos IF na planilha config/cris.xlsx (aba Carteira e fontes).")

# ───────────────────────────── cartões ─────────────────────────────
novos72 = docs[docs["entrega"] >= pd.Timestamp(AGORA) - pd.Timedelta(hours=72)] if not docs.empty else docs
ult_mes = pag["mes"].max() if not pag.empty else None
pg_mes = pag[pag["mes"] == ult_mes] if ult_mes is not None else pag
n_alerta = sum(1 for a in ALERTAS if a[0] == "neg")
tiles([
    ("CRIs na carteira", str(len(cr)), f"{int((cr['id_fnet'] != '').sum())} achados no Fundos.NET", None),
    ("Alertas", str(n_alerta), "atraso, créditos vencidos, vencimento antecipado", ui.NEG if n_alerta else None),
    ("Documentos (72 h)", str(len(novos72)), "", None),
    ("Assembleias a realizar", str(int((ass["situacao"] == "a realizar").sum())) if not ass.empty else "0", "", None),
    ("Pagamentos " + (fmes(ult_mes) if ult_mes is not None else ""), mi(pg_mes["total"].sum()) if len(pg_mes) else "—",
     "juros + amortização das séries", None),
])

abas = st.tabs(["Hoje", "Carteira", "Pagamentos", "Crédito e subordinação", "Documentos", "Assembleias",
                "Avisos e fatos", "Consultar um CRI", "Carteira e fontes", "Baixar dados"])
A_HOJE, A_CART, A_PAG, A_CRED, A_DOCS, A_ASS, A_AVS, A_CONS, A_FONTES, A_BAIXAR = abas
INFO_DL = {"Dados de": fdata(quando, hora=True) if quando else "—", "Gerado em": AGORA.strftime("%d/%m/%Y %H:%M"),
           "Fluxo": "IF (CETIP) → Clube FII (ISIN) → Fundos.NET"}


def tabela(df, links=None, **kw):
    """Tabela do painel. links: {coluna com o endereço: texto do link} (o endereço vira um link com esse texto)."""
    df, mapa = df.copy(), {}
    for col, rot in (links or {}).items():
        df["_u_" + col] = df[col]
        df[col] = rot
        mapa[col] = "_u_" + col
    ui.tabela(df, links=mapa, **kw)


def baixar(itens, arquivo: str, key: str):
    """itens: [(nome, df, descrição)]"""
    carimbo = AGORA.strftime("%Y%m%d_%H%M")
    b1, b2, _ = st.columns([1.3, 1.3, 5])
    with b1:
        st.download_button("Baixar em Excel", data=lambda: E.excel(itens, INFO_DL), file_name=f"{arquivo}_{carimbo}.xlsx",
                           mime=E.XLSX, key=f"bx_{key}_x", on_click="ignore", icon=":material/download:",
                           width="stretch")
    with b2:
        st.download_button("Baixar em CSV", data=lambda: E.csv_bytes(itens[0][1]) if len(itens) == 1 else
                           E.zip_csv(itens, INFO_DL), file_name=f"{arquivo}_{carimbo}." + ("csv" if len(itens) == 1
                                                                                          else "zip"),
                           mime="text/csv" if len(itens) == 1 else "application/zip", key=f"bx_{key}_c",
                           on_click="ignore", icon=":material/download:", width="stretch")


# tabela da carteira (usada em mais de uma aba)
T_CART = pd.DataFrame({
    "CRI": pn["rotulo"], "ISIN": pn["isin"], "Securitizadora": pn["emissora"].fillna(pn["securitizadora"]),
    "Emissão/Série": pn["emissao"].fillna("").astype(str).str.cat(
        pn["serie"].fillna(pn["serie_clube"]).fillna("").astype(str), sep=" / ").replace(" / ", ""),
    "Classe": pn["classe"], "Lastro": pn["lastro"], "Taxa": pn["taxa"], "Vencimento": pn["vencimento"],
    "Situação": pn["inf_situacao"], "Saldo da série": pn["saldo"], "PU": pn["pu"], "Juros no mês": pn["rendimentos"],
    "Amort. no mês": pn["amortizacoes"], "Subordinação": pn["subordinacao"], "Δ subord.": pn["var_subord"],
    "Vencidos": pn["inadimplencia"], "Vencidos >90d": pn["inadimplencia_90"],
    "Δ vencidos": pn["var_inad"], "Cobertura": pn["cobertura"], "Rating": pn["rating"], "Competência": pn["competencia"],
    "Atenção": pn["sinal"], "Informe": pn["inf_link"], "Clube FII": pn["link_clube"]}) if not pn.empty else pd.DataFrame()
FMT_CART = {"Vencimento": fdata, "Saldo da série": mi, "PU": lambda v: num(v, 2), "Juros no mês": mi, "Amort. no mês": mi,
            "Subordinação": lambda v: pct(v, 1), "Δ subord.": lambda v: pct(v, 1, True), "Vencidos": lambda v: pct(v, 2),
            "Vencidos >90d": lambda v: pct(v, 2), "Δ vencidos": lambda v: pct(v, 2, True),
            "Cobertura": lambda v: num(v, 2) + "x" if not ui.vazio(v) else "—", "Competência": fmes}
COR_CART = {"Δ subord.": lambda v: ui.cor_sinal(v), "Δ vencidos": lambda v: ui.cor_sinal(v, inverter=True),
            "Atenção": lambda v: ui.NEG if v else ui.MUTED,
            "Situação": lambda v: ui.NEG if any(k in str(v).lower() for k in ("inadimpl", "atraso")) else ui.INK}

# ───────────────────────────── Hoje ─────────────────────────────
with A_HOJE:
    if ALERTAS:
        panel_title("Pede atenção")
        cores = {"neg": ui.NEG, "warn": ui.WARN, "info": ui.CYAN}
        st.markdown("".join(f'<div class="alerta" style="border-left:4px solid {cores[n]}">{t}'
                            + (f' · <a href="{esc(l)}" target="_blank">abrir</a>' if l else "") + "</div>"
                            for n, t, l in ALERTAS[:40]), unsafe_allow_html=True)
    else:
        muted("Nada pedindo atenção: nenhuma série em atraso ou inadimplente, créditos vencidos abaixo de "
              f"{D.LIMITE_INAD:.0%}, situação inadimplente ou aviso de vencimento antecipado/inadimplência.")
    panel_title("Entregues nas últimas 72 horas")
    if novos72.empty:
        muted("Nenhum documento novo dos CRIs da carteira nas últimas 72 horas.")
    else:
        t = novos72[["entrega", "cris", "categoria", "tipo", "especie", "ref", "link"]].copy()
        t.columns = ["Entregue em", "CRI", "Categoria", "Tipo", "Espécie", "Referência", "Documento"]
        tabela(t, fmts={"Entregue em": lambda v: fdata(v, hora=True)}, links={"Documento": "abrir"}, quebra=True)

# ───────────────────────────── Carteira ─────────────────────────────
with A_CART:
    panel_title("CRIs da carteira: último informe mensal")
    if T_CART.empty:
        muted("Sem dados ainda.")
    else:
        tabela(T_CART, fmts=FMT_CART, cores=COR_CART, links={"Informe": "abrir", "Clube FII": "abrir"},
               direita=["Saldo da série", "PU", "Juros no mês", "Amort. no mês", "Subordinação", "Δ subord.",
                        "Vencidos", "Vencidos >90d", "Δ vencidos", "Cobertura"])
        muted("Saldo, PU, juros e amortização: da série, como no informe mensal. Subordinação: saldo das classes "
              "abaixo da série ÷ saldo de todas as séries (calculada; o índice que cada securitizadora informa não "
              "segue um padrão, e está no Baixar dados). Vencidos: créditos vencidos e não pagos ÷ (a vencer + "
              "vencidos), da emissão inteira; >90d só os vencidos há mais de 90 dias. Cobertura (indicativa): "
              "(créditos + caixa) ÷ saldo de todas as séries. Δ: contra o mês anterior.")
        baixar([("Carteira de CRIs", T_CART, "Último informe mensal de cada CRI")], "carteira_cris", "cart")

# ───────────────────────────── Pagamentos ─────────────────────────────
with A_PAG:
    panel_title("Juros e amortização pagos por mês (informe mensal)")
    if pag.empty:
        muted("Sem informes mensais ainda.")
    else:
        g = pag.pivot_table(index="rotulo", columns="mes", values="total", aggfunc="sum").sort_index(axis=1)
        g.columns = [fmes(c) for c in g.columns]
        t = g.reset_index().rename(columns={"rotulo": "CRI"})
        tabela(t, fmts={c: mi for c in t.columns if c != "CRI"}, direita=[c for c in t.columns if c != "CRI"])
        muted("Juros + amortização da série no mês, em R$ milhões. Abaixo, o detalhe com o valor por certificado.")
        d = pag.copy()
        t2 = d[["mes", "rotulo", "rendimentos", "amortizacoes", "juros_por_cert", "amort_por_cert", "pu", "saldo",
                "link"]].copy()
        t2.columns = ["Mês", "CRI", "Juros (R$)", "Amortização (R$)", "Juros por cert. (R$)", "Amort. por cert. (R$)",
                      "PU no fim do mês", "Saldo da série", "Informe"]
        tabela(t2, fmts={"Mês": fmes, "Juros (R$)": lambda v: num(v, 0), "Amortização (R$)": lambda v: num(v, 0),
                         "Juros por cert. (R$)": lambda v: num(v, 2), "Amort. por cert. (R$)": lambda v: num(v, 2),
                         "PU no fim do mês": lambda v: num(v, 2), "Saldo da série": mi}, links={"Informe": "abrir"},
               direita=["Juros (R$)", "Amortização (R$)", "Juros por cert. (R$)", "Amort. por cert. (R$)",
                        "PU no fim do mês", "Saldo da série"])
        baixar([("Pagamentos", t2, "Juros e amortização por mês e CRI")], "pagamentos_cris", "pag")

# ───────────────────────────── Crédito e subordinação ─────────────────────────────
with A_CRED:
    if inf.empty or pn.empty:
        muted("Sem informes mensais ainda.")
    else:
        opcoes = pn.loc[pn["isin"].isin(inf["isin"]), ["isin", "rotulo"]]
        sel = st.selectbox("CRI", list(opcoes["isin"]), format_func=dict(zip(opcoes["isin"], opcoes["rotulo"])).get,
                           key="cred_cri")
        h = inf[inf["isin"] == sel].sort_values("mes")
        u = h.iloc[-1]
        tiles([("Vencidos", pct(u["inadimplencia"], 2), f">90 dias: {pct(u['inadimplencia_90'], 2)}",
                ui.NEG if (u["inadimplencia"] or 0) >= D.LIMITE_INAD else None),
               ("Subordinação", pct(u["subordinacao"], 1), "classes abaixo ÷ total (calculada)", None),
               ("Cobertura", (num(u["cobertura"], 2) + "x") if pd.notna(u["cobertura"]) else "—",
                "(créditos + caixa) ÷ saldo, indicativa", None),
               ("Saldo da série", mi(u["saldo"]), f"PU {num(u['pu'], 2)}", None),
               ("Situação", u["situacao"] or "—", f"informe de {fmes(u['mes'])}", None)])
        k1, k2 = st.columns(2)
        with k1:
            fig = go.Figure()
            fig.add_scatter(x=h["mes"], y=h["inadimplencia"], name="Vencidos", mode="lines+markers",
                            line=dict(color=ui.NEG))
            fig.add_scatter(x=h["mes"], y=h["inadimplencia_90"], name=">90 dias", mode="lines+markers",
                            line=dict(color=ui.WARN))
            grafico(fig, "Créditos vencidos ÷ créditos totais", 290, y_fmt=".1%")
        with k2:
            fig = go.Figure()
            fig.add_scatter(x=h["mes"], y=h["subordinacao"], name="Calculada", mode="lines+markers",
                            line=dict(color=ui.NAVY))
            fig.add_scatter(x=h["mes"], y=h["subord_atual"], name="Informada", mode="lines",
                            line=dict(color=ui.MUTED, dash="dot"))
            grafico(fig, "Subordinação: calculada × informada pela securitizadora", 290, y_fmt=".0%")
        panel_title("Créditos vencidos e não pagos por prazo (último informe)")
        faixas = [("1 a 30 dias", "venc_1_30"), ("31 a 60", "venc_31_60"), ("61 a 90", "venc_61_90"),
                  ("91 a 180", "venc_91_180"), ("181 a 360", "venc_181_360"), ("mais de 360", "venc_360_mais")]
        tabela(pd.DataFrame([{"Faixa": f, "Valor": u[c]} for f, c in faixas]), fmts={"Valor": reais}, direita=["Valor"])
        t = h[["mes", "saldo", "pu", "rendimentos", "amortizacoes", "inadimplencia", "inadimplencia_90",
               "subordinacao", "subord_atual", "subord_minima", "cobertura", "pdd", "caixa", "situacao", "link"]].copy()
        t.columns = ["Competência", "Saldo da série", "PU", "Juros no mês", "Amort. no mês", "Vencidos", "Vencidos >90d",
                     "Subordinação", "Subord. informada", "Mínima informada", "Cobertura", "Provisão (PDD)", "Caixa",
                     "Situação", "Informe"]
        panel_title("Histórico do CRI (6 meses)")
        tabela(t, fmts={"Competência": fmes, "Saldo da série": mi, "PU": lambda v: num(v, 2), "Juros no mês": mi,
                        "Amort. no mês": mi, "Vencidos": lambda v: pct(v, 2), "Vencidos >90d": lambda v: pct(v, 2),
                        "Subordinação": lambda v: pct(v, 1), "Subord. informada": lambda v: pct(v, 1),
                        "Mínima informada": lambda v: pct(v, 1),
                        "Cobertura": lambda v: (num(v, 2) + "x") if not ui.vazio(v) else "—",
                        "Provisão (PDD)": mi, "Caixa": mi}, links={"Informe": "abrir"})
        if str(u.get("consistencia") or "") not in ("", "nan"):
            st.warning(f"Os valores deste informe não fecham entre si ({esc(u['consistencia'])}). Saldo e PU estão como "
                       "a securitizadora informou; subordinação e cobertura não foram calculadas. Confira no informe.")
        muted(f"Lastro: {esc(u['lastro'] or '—')} · Concentração: {esc(u['concentracao'] or '—')} · Agente "
              f"fiduciário: {esc(u['agente_fiduciario'] or '—')}. Os números de crédito são da emissão inteira. "
              f"Valor da série informado como {'valor unitário (PU)' if u.get('base_valor') == 'PU' else 'total da série'}.")

# ───────────────────────────── Documentos ─────────────────────────────
with A_DOCS:
    if docs.empty:
        muted("Sem documentos ainda.")
    else:
        f1, f2, f3, f4 = st.columns([3, 3, 2, 3])
        with f1:
            s_cri = st.multiselect("CRI", sorted(set(", ".join(docs["cris"]).split(", "))), key="doc_cri",
                                   placeholder="todos")
        with f2:
            s_cat = st.multiselect("Categoria", sorted(docs["categoria"].unique()), key="doc_cat", placeholder="todas")
        with f3:
            per = st.selectbox("Período", ["6 meses", "90 dias", "30 dias", "7 dias"], key="doc_per")
        with f4:
            busca = st.text_input("Buscar", key="doc_busca", placeholder="ex.: assembleia, aditamento")
        d = docs.copy()
        if s_cri:
            d = d[d["cris"].apply(lambda s: any(c in s.split(", ") for c in s_cri))]
        if s_cat:
            d = d[d["categoria"].isin(s_cat)]
        dias = {"90 dias": 90, "30 dias": 30, "7 dias": 7}.get(per)
        if dias:
            d = d[d["entrega"] >= pd.Timestamp(AGORA) - pd.Timedelta(days=dias)]
        if busca:
            alvo = (d["categoria"] + " " + d["tipo"] + " " + d["especie"] + " " + d["nome_fnet"]).str.lower()
            d = d[alvo.str.contains(busca.lower(), regex=False)]
        t = d[["entrega", "cris", "categoria", "tipo", "especie", "ref", "nome_fnet", "link"]].copy()
        t.columns = ["Entregue em", "CRI", "Categoria", "Tipo", "Espécie", "Referência", "Certificado no Fundos.NET",
                     "Documento"]
        muted(f"{len(t)} documento(s).")
        st.dataframe(t, hide_index=True, width="stretch", height=min(640, 38 + 35 * len(t)),
                     column_config={"Entregue em": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm"),
                                    "Documento": st.column_config.LinkColumn(display_text="abrir")})
        baixar([("Documentos", t, "Documentos dos CRIs no Fundos.NET")], "documentos_cris", "doc")

# ───────────────────────────── Assembleias ─────────────────────────────
with A_ASS:
    if ass.empty:
        muted("Nenhuma assembleia dos CRIs da carteira nos últimos 6 meses.")
    else:
        t = ass[["data", "cris", "tipo", "situacao", "ordem_do_dia", "documentos", "link_edital", "link_ata"]].copy()
        t.columns = ["Data", "CRI", "Tipo", "Situação", "Ordem do dia", "Documentos", "Edital", "Ata"]
        tabela(t, fmts={"Data": lambda v: fdata(v, hora=True)}, links={"Edital": "edital", "Ata": "ata"},
               cores={"Situação": lambda v: ui.WARN if v == "a realizar" else ui.INK}, quebra=True)
        baixar([("Assembleias", t, "Assembleias especiais de investidores")], "assembleias_cris", "ass")

# ───────────────────────────── Avisos e fatos ─────────────────────────────
with A_AVS:
    if avs.empty:
        muted("Nenhum aviso, fato relevante ou comunicado lido ainda.")
    else:
        assuntos = sorted(avs["assunto"].unique())
        s_as = st.multiselect("Assunto", assuntos, key="avs_as", placeholder="todos")
        a = avs[avs["assunto"].isin(s_as)] if s_as else avs
        t = a[["entrega", "cris", "categoria", "assunto", "trecho", "link"]].copy()
        t.columns = ["Entregue em", "CRI", "Categoria", "Assunto", "Trecho", "Documento"]
        tabela(t, fmts={"Entregue em": lambda v: fdata(v, hora=True)}, links={"Documento": "abrir"},
               cores={"Assunto": lambda v: ui.NEG if v in ("vencimento antecipado", "inadimplência") else
                      (ui.WARN if v in ("waiver / anuência", "assembleia") else ui.INK)}, quebra=True)
        muted("Assunto identificado no texto do PDF (vencimento antecipado, inadimplência, assembleia, pagamento "
              "extraordinário, waiver, rating, substituição de prestador, pagamento, aditamento). Confira no PDF.")
        baixar([("Avisos e fatos", t, "Avisos aos investidores, fatos relevantes e comunicados")], "avisos_cris",
               "avs")

# ───────────────────────────── Consultar um CRI ─────────────────────────────
with A_CONS:
    panel_title("Consultar qualquer CRI pelo código IF (CETIP)")
    muted("Faz o fluxo inteiro na hora: página do CRI no Clube FII (ISIN) → Fundos.NET (certificado, documentos "
          "e último informe mensal). Não muda a carteira.")
    q1, q2 = st.columns([2, 1])
    with q1:
        cod = st.text_input("Código IF", key="cons_if", placeholder="ex.: 26G3806750")
    with q2:
        st.write("")
        ir = st.button("Consultar", key="cons_ir", type="primary", width="stretch")
    if ir and cod:
        if not C.if_valido(cod):
            st.warning("Código inválido: use só letras e números, ex.: 26G3806750.")
        else:
            with st.spinner("Clube FII → Fundos.NET…"):
                try:
                    st.session_state["cons_res"] = D.consultar(cod)
                except Exception as e:  # noqa: BLE001
                    st.session_state["cons_res"] = {"erro": str(e)}
    res = st.session_state.get("cons_res")
    if res:
        if res.get("erro"):
            st.error(res["erro"])
        else:
            a = res.get("achado")
            st.markdown(f"**{esc(res['if'])}** · ISIN **{esc(res['isin'])}** (Clube FII: "
                        f"[{esc(res['titulo'])}]({res['url']}))  \n"
                        + (f"Fundos.NET: **{esc(a['nome_fnet'])}** · {esc(a['situacao'])}" if a else
                           "Não encontrado entre os certificados do Fundos.NET."))
            i = res.get("informe")
            if i:
                tiles([("Situação", i["situacao"] or "—", f"informe de {i['competencia'][:7]}", None),
                       ("Saldo da série", mi(i["saldo"]), f"PU {num(i['pu'], 2)}", None),
                       ("Juros + amort. no mês", mi((i["rendimentos"] or 0) + (i["amortizacoes"] or 0)), "", None),
                       ("Subordinação", pct(i["subordinacao"], 1), "calculada", None),
                       ("Vencidos", pct(i["inadimplencia"], 2), f">90 dias {pct(i['inadimplencia_90'], 2)}", None)])
                st.markdown(f"Taxa **{esc(i['taxa'])}** · vencimento **{esc(i['vencimento'])}** · lastro "
                            f"**{esc(i['lastro'])}** · [informe mensal]({res['informe_link']})")
            dd = res.get("documentos")
            if dd is not None and not dd.empty:
                t = dd[["data_entrega", "categoria", "tipo", "especie", "data_referencia", "link"]].copy()
                t.columns = ["Entregue em", "Categoria", "Tipo", "Espécie", "Referência", "Documento"]
                st.dataframe(t, hide_index=True, width="stretch", height=min(500, 38 + 35 * len(t)),
                             column_config={"Documento": st.column_config.LinkColumn(display_text="abrir")})

# ───────────────────────────── Carteira e fontes ─────────────────────────────
with A_FONTES:
    panel_title("Consulta dobrada: ISIN e CETIP")
    muted("Cada CRI é conferido por dois caminhos. ISIN: o da planilha e o que o Clube FII devolve. Fundos.NET: o "
          "certificado achado pelo ISIN (ou pela emissão e série) e o achado pelo código CETIP. No fim, o informe "
          "mensal da série, que traz o CETIP e o ISIN juntos, confirma o par. Conferência ok = o informe confirma.")
    sem_hifen = lambda v: "" if v == "-" else v
    t = pd.DataFrame({
        "CRI": cr["rotulo"], "ISIN planilha": cr["isin_planilha"], "ISIN Clube FII": cr["isin_clube"].where(
            cr["isin_clube"] != "", cr["status_clube"].where(cr["status_clube"].isin(["", "ok"]), "— " + cr["status_clube"])),
        "ISIN no informe": cr["isin_informe"], "Certificado pelo ISIN": cr["id_por_isin"].map(sem_hifen),
        "Certificado pelo CETIP": cr["id_por_if"].map(sem_hifen), "Certificado usado": cr["nome_fnet"],
        "Conferência": cr["conferencia_status"], "Detalhe": cr["conferencia"], "Clube FII": cr["link_clube"]})
    tabela(t, links={"Clube FII": "abrir"}, quebra=True,
           cores={"Conferência": lambda v: ui.NEG if v == "atenção" else (ui.POS if v == "ok" else ui.WARN)})
    n = cr["conferencia_status"].value_counts()
    muted(f"Conferência: {n.get('ok', 0)} ok · {n.get('incompleta', 0)} incompleta(s) (sem informe ou sem "
          f"certificado) · {n.get('atenção', 0)} com divergência. A busca pelo CETIP só acha certificados que "
          "trazem o código no nome; nos outros, quem confirma o CETIP é o informe mensal.")
    panel_title("Incluir ou tirar CRIs")
    st.markdown(f"1. Baixe a planilha da carteira abaixo.\n2. Na aba **CRIs**, uma linha por CRI: só o **código IF** "
                f"é obrigatório.\n3. Salve como **cris.xlsx** e envie para a pasta "
                f"[config do repositório](https://github.com/{REPO}/upload/main/config) (arraste e *Commit changes*)."
                f"\n4. A coleta roda sozinha em seguida e traz 6 meses de histórico.")
    st.download_button("Baixar a planilha da carteira (cris.xlsx)", data=lambda: E.modelo_carteira(cart),
                       file_name="cris.xlsx", mime=E.XLSX, key="bx_modelo", on_click="ignore", type="primary",
                       icon=":material/edit_note:")
    panel_title("Saúde da coleta")
    stt = base.status or {}
    muted(f"Última rodada: {esc(stt.get('inicio', '—'))} → {esc(stt.get('fim', '—'))} · {stt.get('segundos', '—')} s · "
          f"documentos novos {stt.get('documentos_novos', 0)} · informes lidos {stt.get('informes_lidos', 0)} · "
          f"avisos lidos {stt.get('avisos_lidos', 0)} · chamadas ao Fundos.NET {stt.get('chamadas_fundosnet', 0)} e "
          f"ao Clube FII {stt.get('chamadas_clube', 0)}.")
    if stt.get("falhas"):
        f = pd.DataFrame(stt["falhas"])
        tabela(f.rename(columns={"etapa": "Etapa", "alvo": "Alvo", "erro": "Erro"}), quebra=True)
    if viva.get("erro"):
        muted(f"Busca ao vivo: {esc(viva['erro'])}")

# ───────────────────────────── Baixar dados ─────────────────────────────
with A_BAIXAR:
    panel_title("Baixar os dados")
    muted("Tudo o que o painel mostra. Excel: uma aba por tabela e uma aba Leia-me. CSV: separador ';' e vírgula "
          "decimal. Fontes: Clube FII (ISIN) e Fundos.NET (documentos e informe mensal).")
    itens = [("Carteira de CRIs", T_CART, "Último informe de cada CRI"),
             ("Informes mensais", inf.drop(columns=["versao_n"], errors="ignore"), "Informe mensal por série e mês"),
             ("Pagamentos", pag, "Juros e amortização por mês"),
             ("Documentos", docs.drop(columns=["destaque"], errors="ignore"), "Documentos no Fundos.NET"),
             ("Assembleias", ass, "Assembleias e ordem do dia"), ("Avisos e fatos", avs, "Avisos lidos"),
             ("Caminho dos CRIs", cr, "IF → ISIN → certificado")]
    carimbo = AGORA.strftime("%Y%m%d_%H%M")
    d1, d2 = st.columns(2)
    with d1:
        st.download_button("Excel com tudo (.xlsx)", data=lambda: E.excel(itens, INFO_DL),
                           file_name=f"monitor_cris_{carimbo}.xlsx", mime=E.XLSX, key="bx_tudo_x", type="primary",
                           on_click="ignore", icon=":material/table_view:", width="stretch")
    with d2:
        st.download_button("CSV de tudo (.zip)", data=lambda: E.zip_csv(itens, INFO_DL),
                           file_name=f"monitor_cris_{carimbo}_csv.zip", mime="application/zip", key="bx_tudo_c",
                           on_click="ignore", icon=":material/folder_zip:", width="stretch")
