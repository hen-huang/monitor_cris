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
quando = (viva["fim"] if usando_vivo else "") or SNAP_FIM
n_fnet = int((cr["id_fnet"] != "").sum())
c1, c2, c3 = st.columns([5, 4, 1.1], vertical_alignment="center")
with c1:
    st.markdown('<div class="hd-title">Monitor de CRIs</div>', unsafe_allow_html=True)
with c2:
    st.markdown(f'<div class="hd-stamp">Atualizado em <b>{esc(fdata(quando, hora=True) if quando else "—")}</b>'
                + (" · atualizando…" if viva["rodando"] else "")
                + f"<br>{n_fnet} de {len(cr)} CRIs no Fundos.NET</div>", unsafe_allow_html=True)
with c3:
    if st.button("Atualizar", icon=":material/refresh:", width="stretch", disabled=viva["rodando"] or cart.empty,
                 help="Buscar novidades no Fundos.NET agora"):
        disparar_busca(base, cart, forcar=True)
        st.rerun()


@st.fragment(run_every=20)
def _vigia():
    v = _vivo()
    if v["fim"] and not v["rodando"] and v["fim"] != st.session_state.get("vivo_visto", ""):
        st.session_state["vivo_visto"] = v["fim"]
        if v["fim"] > SNAP_FIM:
            st.rerun(scope="app")


_vigia()

if cart.empty:
    st.info("Carteira vazia: inclua códigos CETIP na planilha config/cris.xlsx.")

# ───────────────────────────── cartões ─────────────────────────────
novos72 = docs[docs["entrega"] >= pd.Timestamp(AGORA) - pd.Timedelta(hours=72)] if not docs.empty else docs
ult_mes = pag["mes"].max() if not pag.empty else None
pg_mes = pag[pag["mes"] == ult_mes] if ult_mes is not None else pag
n_alerta = sum(1 for a in ALERTAS if a[0] == "neg")
prox_ass = ass[ass["situacao"] == "a realizar"].sort_values("data") if not ass.empty else ass
tiles([
    ("CRIs", str(len(cr)), f"{n_fnet} no Fundos.NET", None),
    ("Alertas", str(n_alerta), "risco de crédito" if n_alerta else "nenhum", ui.NEG if n_alerta else None),
    ("Assembleias", str(len(prox_ass)),
     f"próxima em {prox_ass['data'].iloc[0]:%d/%m}" if len(prox_ass) else "nenhuma marcada", None),
    ("Pago em " + (fmes(ult_mes) if ult_mes is not None else "—"), mi(pg_mes["total"].sum()) if len(pg_mes) else "—",
     "juros + amortização", None),
])

abas = st.tabs(["Hoje", "Carteira", "Pagamentos", "Crédito", "Documentos", "Assembleias", "Consultar",
                "Fontes e dados"])
A_HOJE, A_CART, A_PAG, A_CRED, A_DOCS, A_ASS, A_CONS, A_FONTES = abas
INFO_DL = {"Dados de": fdata(quando, hora=True) if quando else "—", "Gerado em": AGORA.strftime("%d/%m/%Y %H:%M"),
           "Fontes": "Clube FII e Fundos.NET"}


def tabela(df, links=None, **kw):
    """links: {coluna com o endereço: texto do link}."""
    df, mapa = df.copy(), {}
    for col, rot in (links or {}).items():
        df["_u_" + col] = df[col]
        df[col] = rot
        mapa[col] = "_u_" + col
    ui.tabela(df, links=mapa, **kw)


def vazio(t: str):
    st.markdown(f'<div class="vazio">{esc(t)}</div>', unsafe_allow_html=True)


def corta(t, n=180) -> str:
    t = " ".join(str(t or "").split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def baixar(itens, arquivo: str, key: str):
    """Botões discretos de Excel e CSV abaixo da tabela. itens: [(nome, df, descrição)]."""
    carimbo = AGORA.strftime("%Y%m%d_%H%M")
    b1, b2, _ = st.columns([1, 1, 8])
    with b1:
        st.download_button("Excel", data=lambda: E.excel(itens, INFO_DL), file_name=f"{arquivo}_{carimbo}.xlsx",
                           mime=E.XLSX, key=f"bx_{key}_x", on_click="ignore", icon=":material/download:",
                           type="tertiary")
    with b2:
        st.download_button("CSV", data=lambda: E.csv_bytes(itens[0][1]) if len(itens) == 1 else
                           E.zip_csv(itens, INFO_DL),
                           file_name=f"{arquivo}_{carimbo}." + ("csv" if len(itens) == 1 else "zip"),
                           mime="text/csv" if len(itens) == 1 else "application/zip", key=f"bx_{key}_c",
                           on_click="ignore", icon=":material/download:", type="tertiary")


SIT_COR = lambda v: ui.NEG if any(k in str(v).lower() for k in ("inadimpl", "atraso")) else ui.INK
SEC = (pn["emissora"].fillna("").where(pn["emissora"].fillna("") != "", pn["securitizadora"]).map(D.curto)
       if not pn.empty else pd.Series(dtype=str))

# tabela completa da carteira (vai para o download)
T_CART = pd.DataFrame({
    "CRI": pn["rotulo"], "ISIN": pn["isin"], "Securitizadora": SEC,
    "Emissão/Série": pn["emissao"].fillna("").astype(str).str.cat(
        pn["serie"].fillna(pn["serie_clube"]).fillna("").astype(str), sep=" / ").replace(" / ", ""),
    "Classe": pn["classe"], "Lastro": pn["lastro"], "Taxa": pn["taxa"], "Vencimento": pn["vencimento"],
    "Situação": pn["inf_situacao"], "Saldo da série": pn["saldo"], "PU": pn["pu"], "Juros no mês": pn["rendimentos"],
    "Amort. no mês": pn["amortizacoes"], "Subordinação": pn["subordinacao"], "Δ subord.": pn["var_subord"],
    "Vencidos": pn["inadimplencia"], "Vencidos >90d": pn["inadimplencia_90"],
    "Δ vencidos": pn["var_inad"], "Cobertura": pn["cobertura"], "Rating": pn["rating"], "Competência": pn["competencia"],
    "Atenção": pn["sinal"], "Informe": pn["inf_link"]}) if not pn.empty else pd.DataFrame()

# ───────────────────────────── Hoje ─────────────────────────────
with A_HOJE:
    panel_title("Alertas", f"{len(ALERTAS)}" if ALERTAS else "")
    if ALERTAS:
        cores = {"neg": ui.NEG, "warn": ui.WARN}
        st.markdown("".join(f'<div class="alerta" style="border-left-color:{cores.get(n, ui.CYAN)}">{t}'
                            + (f'<a href="{esc(l)}" target="_blank">abrir ↗</a>' if l else "") + "</div>"
                            for n, t, l in ALERTAS[:25]), unsafe_allow_html=True)
    else:
        vazio("Nada pedindo atenção.")
    h1, h2 = st.columns(2, gap="large")
    with h1:
        panel_title("Próximas assembleias", f"{len(prox_ass)}" if len(prox_ass) else "")
        if prox_ass.empty:
            vazio("Nenhuma assembleia marcada.")
        else:
            t = prox_ass[["data", "cris", "tipo", "link_edital"]].copy()
            t.columns = ["Data", "CRI", "Tipo", "Edital"]
            tabela(t, fmts={"Data": lambda v: fdata(v, hora=True)}, links={"Edital": "abrir"}, quebra=True)
    with h2:
        panel_title("Documentos das últimas 72 horas", f"{len(novos72)}" if len(novos72) else "")
        if novos72.empty:
            vazio("Nenhum documento novo.")
        else:
            t = novos72[["entrega", "cris", "tipo", "link"]].copy()
            t["tipo"] = pd.Series(np.where(novos72["tipo"].fillna("") != "", novos72["tipo"], novos72["categoria"]),
                                  index=t.index).str.replace(r"^Informe Mensal de CR[IA]$", "Informe mensal", regex=True)
            t.columns = ["Entregue", "CRI", "Documento", "Link"]
            tabela(t.head(15), fmts={"Entregue": lambda v: fdata(v, hora=True)}, links={"Link": "abrir"}, quebra=True)

# ───────────────────────────── Carteira ─────────────────────────────
with A_CART:
    if T_CART.empty:
        vazio("Sem dados ainda.")
    else:
        panel_title("Último informe mensal", fmes(pn["competencia"].max()) if pn["competencia"].notna().any() else "")
        t = pd.DataFrame({"CRI": T_CART["CRI"], "Securitizadora": T_CART["Securitizadora"], "Classe": T_CART["Classe"],
                          "Taxa": T_CART["Taxa"], "Vencimento": T_CART["Vencimento"], "Situação": T_CART["Situação"],
                          "Saldo": T_CART["Saldo da série"], "PU": T_CART["PU"],
                          "Pago no mês": T_CART["Juros no mês"].fillna(0) + T_CART["Amort. no mês"].fillna(0),
                          "Subordinação": T_CART["Subordinação"], "Vencidos": T_CART["Vencidos"],
                          "Δ vencidos": T_CART["Δ vencidos"], "Informe": T_CART["Informe"]})
        t = pd.concat([t[t["Saldo"].notna()], t[t["Saldo"].isna()]])
        tabela(t, fmts={"Vencimento": fdata, "Saldo": mi, "PU": lambda v: num(v, 2), "Pago no mês": mi,
                        "Subordinação": lambda v: pct(v, 1), "Vencidos": lambda v: pct(v, 1),
                        "Δ vencidos": lambda v: pct(v, 1, True)},
               cores={"Situação": SIT_COR, "Δ vencidos": lambda v: ui.cor_sinal(v, inverter=True),
                      "Vencidos": lambda v: ui.NEG if not ui.vazio(v) and v >= D.LIMITE_INAD else ui.INK},
               links={"Informe": "abrir"},
               direita=["Saldo", "PU", "Pago no mês", "Subordinação", "Vencidos", "Δ vencidos"])
        baixar([("Carteira de CRIs", T_CART, "Último informe mensal de cada CRI")], "carteira_cris", "cart")

# ───────────────────────────── Pagamentos ─────────────────────────────
with A_PAG:
    if pag.empty:
        vazio("Sem informes mensais ainda.")
    else:
        por_mes = pag.groupby("mes")["total"].sum().sort_index()
        fig = go.Figure(go.Bar(x=[fmes(m) for m in por_mes.index], y=por_mes.values, marker_color=ui.NAVY,
                               text=[mi(v) for v in por_mes.values], textposition="outside", cliponaxis=False,
                               hovertemplate="%{x}: %{text}<extra></extra>"))
        fig.update_yaxes(showticklabels=False, showgrid=False)
        fig.update_xaxes(type="category")
        grafico(fig, "Juros + amortização da carteira por mês", 230)
        panel_title("Por CRI")
        g = pag.pivot_table(index="rotulo", columns="mes", values="total", aggfunc="sum").sort_index(axis=1)
        g.columns = [fmes(c) for c in g.columns]
        t = g.reset_index().rename(columns={"rotulo": "CRI"})
        tabela(t, fmts={c: mi for c in t.columns if c != "CRI"}, direita=[c for c in t.columns if c != "CRI"])
        t2 = pag[["mes", "rotulo", "rendimentos", "amortizacoes", "juros_por_cert", "amort_por_cert", "pu", "saldo",
                  "link"]].copy()
        t2.columns = ["Mês", "CRI", "Juros (R$)", "Amortização (R$)", "Juros por cert. (R$)", "Amort. por cert. (R$)",
                      "PU no fim do mês", "Saldo da série", "Informe"]
        with st.expander("Detalhe por série e mês"):
            tabela(t2, fmts={"Mês": fmes, "Juros (R$)": lambda v: num(v, 0), "Amortização (R$)": lambda v: num(v, 0),
                             "Juros por cert. (R$)": lambda v: num(v, 2), "Amort. por cert. (R$)": lambda v: num(v, 2),
                             "PU no fim do mês": lambda v: num(v, 2), "Saldo da série": mi}, links={"Informe": "abrir"},
                   direita=["Juros (R$)", "Amortização (R$)", "Juros por cert. (R$)", "Amort. por cert. (R$)",
                            "PU no fim do mês", "Saldo da série"])
        baixar([("Pagamentos", t2, "Juros e amortização por mês e CRI")], "pagamentos_cris", "pag")

# ───────────────────────────── Crédito ─────────────────────────────
with A_CRED:
    if inf.empty or pn.empty:
        vazio("Sem informes mensais ainda.")
    else:
        opcoes = pn.loc[pn["isin"].isin(inf["isin"]), ["isin", "rotulo"]]
        sel = st.selectbox("CRI", list(opcoes["isin"]), format_func=dict(zip(opcoes["isin"], opcoes["rotulo"])).get,
                           key="cred_cri", label_visibility="collapsed")
        h = inf[inf["isin"] == sel].sort_values("mes")
        u = h.iloc[-1]
        tiles([("Vencidos", pct(u["inadimplencia"], 1), f"há mais de 90 dias: {pct(u['inadimplencia_90'], 1)}",
                ui.NEG if (u["inadimplencia"] or 0) >= D.LIMITE_INAD else None),
               ("Subordinação", pct(u["subordinacao"], 1), "", None),
               ("Cobertura", (num(u["cobertura"], 2) + "x") if pd.notna(u["cobertura"]) else "—", "", None),
               ("Saldo da série", mi(u["saldo"]), f"PU {num(u['pu'], 2)}", None),
               ("Situação", u["situacao"] or "—", f"informe de {fmes(u['mes'])}", SIT_COR(u["situacao"]))])
        k1, k2 = st.columns(2, gap="large")
        with k1:
            fig = go.Figure()
            fig.add_scatter(x=h["mes"], y=h["inadimplencia"], name="Vencidos", mode="lines+markers",
                            line=dict(color=ui.NEG, width=2.5))
            fig.add_scatter(x=h["mes"], y=h["inadimplencia_90"], name="Mais de 90 dias", mode="lines+markers",
                            line=dict(color=ui.WARN, width=2, dash="dot"))
            topo = max(0.02, float(np.nanmax(h[["inadimplencia", "inadimplencia_90"]].to_numpy(dtype=float),
                                             initial=0)) * 1.25)
            fig.update_yaxes(range=[0, topo])
            grafico(fig, "Créditos vencidos", 280, y_fmt=".1%")
        with k2:
            fig = go.Figure()
            fig.add_scatter(x=h["mes"], y=h["subordinacao"], name="Subordinação", mode="lines+markers",
                            line=dict(color=ui.NAVY, width=2.5), showlegend=False)
            topo = max(0.05, float(np.nanmax(h["subordinacao"].to_numpy(dtype=float), initial=0)) * 1.25)
            fig.update_yaxes(range=[0, topo])
            grafico(fig, "Subordinação", 280, y_fmt=".0%")
        panel_title("Vencidos por prazo", f"informe de {fmes(u['mes'])}")
        faixas = [("1 a 30 dias", "venc_1_30"), ("31 a 60", "venc_31_60"), ("61 a 90", "venc_61_90"),
                  ("91 a 180", "venc_91_180"), ("181 a 360", "venc_181_360"), ("Mais de 360", "venc_360_mais")]
        fx = pd.DataFrame([{f: u[c] for f, c in faixas}])
        tabela(fx, fmts={f: mi for f, _ in faixas}, direita=[f for f, _ in faixas])
        panel_title("Histórico")
        t = h[["mes", "saldo", "pu", "rendimentos", "amortizacoes", "inadimplencia", "inadimplencia_90",
               "subordinacao", "situacao", "link"]].copy().sort_values("mes", ascending=False)
        t.columns = ["Mês", "Saldo", "PU", "Juros", "Amortização", "Vencidos", "Mais de 90 dias", "Subordinação",
                     "Situação", "Informe"]
        tabela(t, fmts={"Mês": fmes, "Saldo": mi, "PU": lambda v: num(v, 2), "Juros": mi, "Amortização": mi,
                        "Vencidos": lambda v: pct(v, 1), "Mais de 90 dias": lambda v: pct(v, 1),
                        "Subordinação": lambda v: pct(v, 1)}, cores={"Situação": SIT_COR}, links={"Informe": "abrir"},
               direita=["Saldo", "PU", "Juros", "Amortização", "Vencidos", "Mais de 90 dias", "Subordinação"])
        if str(u.get("consistencia") or "") not in ("", "nan"):
            st.warning("Os valores deste informe não fecham entre si; confira no documento.")
        muted(f"Lastro: {esc(u['lastro'] or '—')} · Agente fiduciário: {esc(u['agente_fiduciario'] or '—')}")

# ───────────────────────────── Documentos ─────────────────────────────
with A_DOCS:
    if not avs.empty:
        panel_title("Avisos e fatos relevantes")
        t = avs[["entrega", "cris", "categoria", "assunto", "trecho", "link"]].copy()
        t["trecho"] = t["trecho"].map(lambda v: corta(v, 200))
        t.columns = ["Entregue", "CRI", "Tipo", "Assunto", "Trecho", "Link"]
        tabela(t, fmts={"Entregue": fdata}, links={"Link": "abrir"},
               cores={"Assunto": lambda v: ui.NEG if v in ("vencimento antecipado", "inadimplência") else
                      (ui.WARN if v in ("waiver / anuência", "assembleia") else ui.INK)}, quebra=True)
        baixar([("Avisos e fatos", avs, "Avisos aos investidores, fatos relevantes e comunicados")], "avisos_cris",
               "avs")
    panel_title("Todos os documentos")
    if docs.empty:
        vazio("Sem documentos ainda.")
    else:
        f1, f2, f3, f4 = st.columns([3, 3, 2, 3])
        with f1:
            s_cri = st.multiselect("CRI", sorted(set(", ".join(docs["cris"]).split(", "))), key="doc_cri",
                                   placeholder="Todos os CRIs", label_visibility="collapsed")
        with f2:
            s_cat = st.multiselect("Categoria", sorted(docs["categoria"].unique()), key="doc_cat",
                                   placeholder="Todas as categorias", label_visibility="collapsed")
        with f3:
            per = st.selectbox("Período", ["6 meses", "90 dias", "30 dias", "7 dias"], key="doc_per",
                               label_visibility="collapsed")
        with f4:
            busca = st.text_input("Buscar", key="doc_busca", placeholder="Buscar", label_visibility="collapsed")
        d = docs.copy()
        if s_cri:
            d = d[d["cris"].apply(lambda s: any(c in s.split(", ") for c in s_cri))]
        if s_cat:
            d = d[d["categoria"].isin(s_cat)]
        dias = {"90 dias": 90, "30 dias": 30, "7 dias": 7}.get(per)
        if dias:
            d = d[d["entrega"] >= pd.Timestamp(AGORA) - pd.Timedelta(days=dias)]
        if busca:
            alvo = (d["categoria"] + " " + d["tipo"] + " " + d["especie"] + " " + d["cris"]).str.lower()
            d = d[alvo.str.contains(busca.lower(), regex=False)]
        t = d[["entrega", "cris", "categoria", "tipo", "especie", "ref", "link"]].copy()
        t.columns = ["Entregue", "CRI", "Categoria", "Tipo", "Espécie", "Referência", "Documento"]
        st.dataframe(t, hide_index=True, width="stretch", height=min(600, 38 + 35 * max(len(t), 1)),
                     column_config={"Entregue": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm"),
                                    "Documento": st.column_config.LinkColumn(display_text="abrir")})
        muted(f"{len(t)} documento(s)")
        baixar([("Documentos", t, "Documentos dos CRIs no Fundos.NET")], "documentos_cris", "doc")

# ───────────────────────────── Assembleias ─────────────────────────────
with A_ASS:
    if ass.empty:
        vazio("Nenhuma assembleia nos últimos 6 meses.")
    else:
        t = ass[["data", "cris", "tipo", "situacao", "ordem_do_dia", "link_edital", "link_ata"]].copy()
        t["ordem_do_dia"] = t["ordem_do_dia"].map(lambda v: corta(v, 220))
        t.columns = ["Data", "CRI", "Tipo", "Situação", "Ordem do dia", "Edital", "Ata"]
        tabela(t, fmts={"Data": lambda v: fdata(v, hora=True)}, links={"Edital": "abrir", "Ata": "abrir"},
               cores={"Situação": lambda v: ui.WARN if v == "a realizar" else ui.MUTED}, quebra=True)
        baixar([("Assembleias", ass, "Assembleias especiais de investidores")], "assembleias_cris", "ass")

# ───────────────────────────── Consultar ─────────────────────────────
with A_CONS:
    q1, q2, _ = st.columns([3, 1, 4], vertical_alignment="bottom")
    with q1:
        cod = st.text_input("Código CETIP", key="cons_if", placeholder="ex.: 26G3806750")
    with q2:
        ir = st.button("Consultar", key="cons_ir", type="primary", width="stretch")
    if ir and cod:
        if not C.if_valido(cod):
            st.warning("Código inválido.")
        else:
            with st.spinner("Consultando…"):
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
            st.markdown(f"**{esc(res['if'])}** · ISIN {esc(res['isin'])} · [{esc(res['titulo'])}]({res['url']})  \n"
                        + (f"{esc(a['nome_fnet'])}" if a else "Sem certificado no Fundos.NET."))
            i = res.get("informe")
            if i:
                tiles([("Situação", i["situacao"] or "—", f"informe de {i['competencia'][:7]}", SIT_COR(i["situacao"])),
                       ("Saldo da série", mi(i["saldo"]), f"PU {num(i['pu'], 2)}", None),
                       ("Pago no mês", mi((i["rendimentos"] or 0) + (i["amortizacoes"] or 0)), "", None),
                       ("Subordinação", pct(i["subordinacao"], 1), "", None),
                       ("Vencidos", pct(i["inadimplencia"], 1), f"há mais de 90 dias: {pct(i['inadimplencia_90'], 1)}",
                        None)])
                muted(f"Taxa {esc(i['taxa'])} · vencimento {esc(fdata(i['vencimento']))} · lastro {esc(i['lastro'])} · "
                      f"<a href='{res['informe_link']}' target='_blank'>informe mensal</a>")
            dd = res.get("documentos")
            if dd is not None and not dd.empty:
                t = dd[["data_entrega", "categoria", "tipo", "especie", "data_referencia", "link"]].copy()
                t.columns = ["Entregue", "Categoria", "Tipo", "Espécie", "Referência", "Documento"]
                st.dataframe(t, hide_index=True, width="stretch", height=min(500, 38 + 35 * len(t)),
                             column_config={"Documento": st.column_config.LinkColumn(display_text="abrir")})

# ───────────────────────────── Fontes e dados ─────────────────────────────
with A_FONTES:
    itens = [("Carteira de CRIs", T_CART, "Último informe de cada CRI"),
             ("Informes mensais", inf.drop(columns=["versao_n"], errors="ignore"), "Informe mensal por série e mês"),
             ("Pagamentos", pag, "Juros e amortização por mês"),
             ("Documentos", docs.drop(columns=["destaque"], errors="ignore"), "Documentos no Fundos.NET"),
             ("Assembleias", ass, "Assembleias e ordem do dia"), ("Avisos e fatos", avs, "Avisos lidos"),
             ("Conferência", cr, "ISIN × CETIP por CRI")]
    carimbo = AGORA.strftime("%Y%m%d_%H%M")
    panel_title("Baixar")
    d1, d2, d3, _ = st.columns([1.3, 1.3, 1.6, 3])
    with d1:
        st.download_button("Tudo em Excel", data=lambda: E.excel(itens, INFO_DL),
                           file_name=f"monitor_cris_{carimbo}.xlsx", mime=E.XLSX, key="bx_tudo_x", type="primary",
                           on_click="ignore", icon=":material/table_view:", width="stretch")
    with d2:
        st.download_button("Tudo em CSV", data=lambda: E.zip_csv(itens, INFO_DL),
                           file_name=f"monitor_cris_{carimbo}_csv.zip", mime="application/zip", key="bx_tudo_c",
                           on_click="ignore", icon=":material/folder_zip:", width="stretch")
    with d3:
        st.download_button("Planilha da carteira", data=lambda: E.modelo_carteira(cart), file_name="cris.xlsx",
                           mime=E.XLSX, key="bx_modelo", on_click="ignore", icon=":material/edit_note:",
                           width="stretch")
    n = cr["conferencia_status"].value_counts()
    panel_title("Conferência ISIN × CETIP", f"{n.get('ok', 0)} ok · {n.get('incompleta', 0)} incompleta(s) · "
                f"{n.get('atenção', 0)} com divergência")
    sem_hifen = lambda v: "" if v == "-" else v
    t = pd.DataFrame({
        "CRI": cr["rotulo"], "ISIN planilha": cr["isin_planilha"],
        "ISIN Clube FII": cr["isin_clube"].where(cr["isin_clube"] != "", cr["status_clube"].where(
            cr["status_clube"].isin(["", "ok"]), "— " + cr["status_clube"])),
        "ISIN informe": cr["isin_informe"], "Pelo ISIN": cr["id_por_isin"].map(sem_hifen),
        "Pelo CETIP": cr["id_por_if"].map(sem_hifen), "Conferência": cr["conferencia_status"],
        "Observação": np.where(cr["conferencia_status"] == "ok", "", cr["conferencia"])})
    tabela(t, quebra=True, cores={"Conferência": lambda v: ui.NEG if v == "atenção" else
                                  (ui.POS if v == "ok" else ui.WARN)})
    sem = cr[cr["id_fnet"] == ""]
    if not sem.empty:
        panel_title("Sem certificado no Fundos.NET", str(len(sem)))
        tabela(pd.DataFrame({"CRI": sem["rotulo"], "Motivo": sem["situacao"]}), quebra=True)
    with st.expander("Incluir ou tirar CRIs"):
        st.markdown(f"1. Baixe a **planilha da carteira** acima.\n2. Na aba **CRIs**, uma linha por CRI: código CETIP "
                    f"obrigatório; ISIN e apelido opcionais.\n3. Salve como **cris.xlsx** e envie para a pasta "
                    f"[config](https://github.com/{REPO}/upload/main/config) do repositório.\n"
                    f"4. A coleta roda sozinha em seguida.")
    stt = base.status or {}
    if stt.get("falhas") or viva.get("erro"):
        with st.expander(f"Falhas da última coleta ({len(stt.get('falhas') or [])})"):
            if stt.get("falhas"):
                f = pd.DataFrame(stt["falhas"])
                tabela(f.rename(columns={"etapa": "Etapa", "alvo": "Alvo", "erro": "Erro"}), quebra=True)
            if viva.get("erro"):
                muted(f"Busca ao vivo: {esc(viva['erro'])}")
