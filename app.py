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
    adt = D.aditamentos(_base, cr)
    return dict(cr=cr, inf=inf, docs=docs, pn=pn, avs=avs, ass=ass, adt=adt, pag=D.pagamentos(inf, cr),
                alertas=D.alertas(pn, avs, ass, ref, adt))


_CHAVE = "|".join([_assinatura(), f"{viva['fim']}:{viva['inicio']}" if usando_vivo else "disco",
                   hashlib.sha1(cart.to_csv().encode()).hexdigest(), str(REF)])
_T = derivar(base, cart, _CHAVE, REF)
cr, inf, docs, pn, avs, ass, pag, ALERTAS = (_T["cr"], _T["inf"], _T["docs"], _T["pn"], _T["avs"], _T["ass"],
                                             _T["pag"], _T["alertas"])
adt = _T["adt"]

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
    st.info("Nenhum CRI cadastrado: inclua códigos CETIP na planilha config/cris.xlsx.")

# ───────────────────────────── navegação ─────────────────────────────
PAGINAS = ["Hoje", "CRIs", "Ficha do CRI", "Consultar", "Fontes e dados"]
COD_OK = set(cr["codigo_if"])
qp_cri = st.query_params.get("cri", "")
if "pag" not in st.session_state:
    st.session_state["pag"] = "Ficha do CRI" if qp_cri in COD_OK else "Hoje"
if qp_cri in COD_OK and "ficha_cri" not in st.session_state:
    st.session_state["ficha_cri"] = qp_cri
if st.session_state.get("pag") is None:
    st.session_state["pag"] = st.session_state.get("pag_ant", "Hoje")
PAG = st.segmented_control("Seção", PAGINAS, key="pag", label_visibility="collapsed") or "Hoje"
st.session_state["pag_ant"] = PAG
INFO_DL = {"Dados de": fdata(quando, hora=True) if quando else "—", "Gerado em": AGORA.strftime("%d/%m/%Y %H:%M"),
           "Fontes": "Clube FII e Fundos.NET"}


def tabela(df, links=None, vinc=None, **kw):
    """links: {coluna com o endereço: texto do link}. vinc: {coluna: endereços} (o texto da coluna vira o link)."""
    df, mapa = df.copy(), {}
    for col, rot in (links or {}).items():
        df["_u_" + col] = df[col]
        df[col] = rot
        mapa[col] = "_u_" + col
    for col, urls in (vinc or {}).items():
        df["_u_" + col] = list(urls)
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


def ficha_link(cods) -> str:
    """Link para a ficha (o primeiro CRI de uma lista "a, b")."""
    c = str(cods or "").split(",")[0].strip()
    return f"?cri={c}" if c in COD_OK else ""


def cods_de(rotulos: str) -> str:
    """Códigos CETIP a partir do texto "Nome · COD, Nome · COD"."""
    return ", ".join(x.rsplit(" · ", 1)[-1].strip() for x in str(rotulos or "").split(", ") if x.strip())


SIT_COR = lambda v: ui.NEG if any(k in str(v).lower() for k in ("inadimpl", "atraso")) else ui.INK
ASS_COR = lambda v: ui.NEG if v in ("vencimento antecipado", "inadimplência") else (
    ui.WARN if v in ("waiver / anuência", "assembleia") else ui.INK)
SEC = (pn["emissora"].fillna("").where(pn["emissora"].fillna("") != "", pn["securitizadora"]).map(D.curto)
       if not pn.empty else pd.Series(dtype=str))
ROT = dict(zip(cr["codigo_if"], cr["rotulo"]))
prox_ass = ass[ass["situacao"] == "a realizar"].sort_values("data") if not ass.empty else ass

# dados completos de cada CRI (vão para o download)
T_CRIS = pd.DataFrame({
    "CRI": pn["rotulo"], "Código CETIP": pn["codigo_if"], "ISIN": pn["isin"], "Securitizadora": SEC,
    "Emissão/Série": pn["emissao"].fillna("").astype(str).str.cat(
        pn["serie"].fillna(pn["serie_clube"]).fillna("").astype(str), sep=" / ").replace(" / ", ""),
    "Classe": pn["classe"], "Lastro": pn["lastro"], "Taxa": pn["taxa"], "Vencimento": pn["vencimento"],
    "Situação": pn["inf_situacao"], "Saldo da série": pn["saldo"], "PU": pn["pu"], "Juros no mês": pn["rendimentos"],
    "Amort. no mês": pn["amortizacoes"], "Subordinação": pn["subordinacao"], "Δ subord.": pn["var_subord"],
    "Vencidos": pn["inadimplencia"], "Vencidos >90d": pn["inadimplencia_90"],
    "Δ vencidos": pn["var_inad"], "Cobertura": pn["cobertura"], "Rating": pn["rating"], "Competência": pn["competencia"],
    "Atenção": pn["sinal"], "Informe": pn["inf_link"]}) if not pn.empty else pd.DataFrame()

# ───────────────────────────── Hoje ─────────────────────────────
if PAG == "Hoje":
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
            tabela(t, fmts={"Data": lambda v: fdata(v, hora=True)}, links={"Edital": "abrir"},
                   vinc={"CRI": t["CRI"].map(lambda v: ficha_link(cods_de(v)))}, quebra=True)
    with h2:
        novos72 = docs[docs["entrega"] >= pd.Timestamp(AGORA) - pd.Timedelta(hours=72)] if not docs.empty else docs
        panel_title("Documentos das últimas 72 horas", f"{len(novos72)}" if len(novos72) else "")
        if novos72.empty:
            vazio("Nenhum documento novo.")
        else:
            t = novos72[["entrega", "cris", "tipo", "link"]].copy()
            t["tipo"] = pd.Series(np.where(novos72["tipo"].fillna("") != "", novos72["tipo"], novos72["categoria"]),
                                  index=t.index).str.replace(r"^Informe Mensal de CR[IA]$", "Informe mensal", regex=True)
            t.columns = ["Entregue", "CRI", "Documento", "Link"]
            t = t.head(20)
            tabela(t, fmts={"Entregue": lambda v: fdata(v, hora=True)}, links={"Link": "abrir"},
                   vinc={"CRI": t["CRI"].map(lambda v: ficha_link(cods_de(v)))}, quebra=True)

# ───────────────────────────── CRIs ─────────────────────────────
elif PAG == "CRIs":
    if T_CRIS.empty:
        vazio("Sem dados ainda.")
    else:
        ult_adt = {}
        for _, a in adt.iterrows():
            for c in str(a["codigos"]).split(", "):
                ult_adt.setdefault(c, a["entrega"])
        prox = {}
        for _, a in prox_ass.iterrows():
            for c in cods_de(a["cris"]).split(", "):
                prox.setdefault(c, a["data"])
        t = pd.DataFrame({"CRI": T_CRIS["CRI"], "Securitizadora": T_CRIS["Securitizadora"],
                          "Classe": T_CRIS["Classe"], "Situação": T_CRIS["Situação"],
                          "Saldo": T_CRIS["Saldo da série"], "PU": T_CRIS["PU"],
                          "Pago no mês": T_CRIS["Juros no mês"].fillna(0) + T_CRIS["Amort. no mês"].fillna(0),
                          "Informe": T_CRIS["Competência"], "Vencidos": T_CRIS["Vencidos"],
                          "Δ vencidos": T_CRIS["Δ vencidos"], "Subordinação": T_CRIS["Subordinação"],
                          "Próx. assembleia": T_CRIS["Código CETIP"].map(prox),
                          "Últ. aditamento": T_CRIS["Código CETIP"].map(ult_adt), "Atenção": T_CRIS["Atenção"],
                          "_cod": T_CRIS["Código CETIP"]})
        t = pd.concat([t[t["Saldo"].notna()], t[t["Saldo"].isna()]])
        urls = t.pop("_cod").map(ficha_link)
        tabela(t, fmts={"Saldo": mi, "PU": lambda v: num(v, 2), "Pago no mês": mi, "Informe": fmes,
                        "Vencidos": lambda v: pct(v, 1), "Δ vencidos": lambda v: pct(v, 1, True),
                        "Subordinação": lambda v: pct(v, 1), "Próx. assembleia": fdata, "Últ. aditamento": fdata},
               cores={"Situação": SIT_COR, "Δ vencidos": lambda v: ui.cor_sinal(v, inverter=True),
                      "Vencidos": lambda v: ui.NEG if not ui.vazio(v) and v >= D.LIMITE_INAD else ui.INK,
                      "Atenção": lambda v: ui.NEG if v else ui.MUTED},
               vinc={"CRI": urls},
               direita=["Saldo", "PU", "Pago no mês", "Vencidos", "Δ vencidos", "Subordinação"])
        baixar([("CRIs", T_CRIS, "Último informe mensal de cada CRI")], "cris", "cris")

# ───────────────────────────── Ficha do CRI ─────────────────────────────
elif PAG == "Ficha do CRI":
    opcoes = list(cr["codigo_if"])
    if not opcoes:
        vazio("Nenhum CRI cadastrado.")
    else:
        if st.session_state.get("ficha_cri") not in opcoes:
            st.session_state["ficha_cri"] = opcoes[0]
        cod = st.selectbox("CRI", opcoes, format_func=lambda c: ROT.get(c, c), key="ficha_cri",
                           label_visibility="collapsed", placeholder="Escolha o CRI")
        st.query_params["cri"] = cod
        c = cr[cr["codigo_if"] == cod].iloc[0]
        p_ = pn[pn["codigo_if"] == cod].iloc[0] if (pn["codigo_if"] == cod).any() else None
        isin = c["isin"]
        h = inf[inf["isin"] == isin].sort_values("mes") if not inf.empty else inf
        u = h.iloc[-1] if len(h) else None
        rot = c["rotulo"]
        doc_c = docs[docs["cris"].fillna("").map(lambda v: rot in v.split(", "))] if not docs.empty else docs
        avs_c = avs[avs["cris"].fillna("").map(lambda v: rot in v.split(", "))] if not avs.empty else avs
        ass_c = ass[ass["cris"].fillna("").map(lambda v: rot in v.split(", "))] if not ass.empty else ass
        adt_c = adt[adt["cris"].fillna("").map(lambda v: rot in v.split(", "))] if not adt.empty else adt

        # cabeçalho da ficha
        nome = c["apelido"] or cod
        sec = D.curto(u["emissora"]) if u is not None and u["emissora"] else c.get("securitizadora", "")
        emis = (f"Emissão {u['emissao']} · Série {u['serie']}" if u is not None and u["emissao"] else
                (f"Emissão {c['emissao']} · Série {c['serie_clube']}" if c["emissao"] else ""))
        meta = " · ".join(x for x in [cod, f"ISIN {isin}" if isin else "", sec, emis,
                                      (u["classe"] if u is not None else "")] if x)
        st.markdown(f'<div class="fc-nome">{esc(nome)}</div><div class="fc-meta">{esc(meta)}</div>',
                    unsafe_allow_html=True)
        if u is None:
            vazio(f"Sem informe mensal no Fundos.NET ({c['situacao'] or 'não encontrado'}).")
        else:
            pago = (u["rendimentos"] or 0) + (u["amortizacoes"] or 0)
            tiles([("Situação", u["situacao"] or "—", f"informe de {fmes(u['mes'])}", SIT_COR(u["situacao"])),
                   ("Saldo da série", mi(u["saldo"]), f"PU {num(u['pu'], 2)}", None),
                   ("Pago no mês", mi(pago), f"juros {mi(u['rendimentos'])} · amort. {mi(u['amortizacoes'])}", None),
                   ("Vencidos", pct(u["inadimplencia"], 1), f"há mais de 90 dias: {pct(u['inadimplencia_90'], 1)}",
                    ui.NEG if (u["inadimplencia"] or 0) >= D.LIMITE_INAD else None),
                   ("Subordinação", pct(u["subordinacao"], 1),
                    f"cobertura {num(u['cobertura'], 2)}x" if pd.notna(u["cobertura"]) else "", None)])
            st.markdown(f'<div class="fc-meta">Taxa {esc(u["taxa"] or "—")} · vencimento {esc(fdata(u["vencimento"]))}'
                        f' · lastro {esc(u["lastro"] or "—")} · agente fiduciário {esc(u["agente_fiduciario"] or "—")}'
                        f' · <a href="{u["link"]}" target="_blank">último informe ↗</a></div>', unsafe_allow_html=True)
            if p_ is not None and p_["sinal"]:
                st.markdown(f'<div class="alerta" style="border-left-color:{ui.NEG}">{esc(p_["sinal"])}</div>',
                            unsafe_allow_html=True)
            if str(u.get("consistencia") or "") not in ("", "nan"):
                st.warning("Os valores deste informe não fecham entre si; confira no documento.")
            k1, k2 = st.columns(2, gap="large")
            with k1:
                fig = go.Figure()
                fig.add_bar(x=[fmes(m) for m in h["mes"]], y=h["rendimentos"], name="Juros", marker_color=ui.NAVY)
                fig.add_bar(x=[fmes(m) for m in h["mes"]], y=h["amortizacoes"], name="Amortização",
                            marker_color=ui.CYAN)
                fig.update_layout(barmode="stack")
                fig.update_xaxes(type="category")
                grafico(fig, "Pagamentos por mês", 270)
            with k2:
                fig = go.Figure()
                fig.add_scatter(x=h["mes"], y=h["inadimplencia"], name="Vencidos", mode="lines+markers",
                                line=dict(color=ui.NEG, width=2.5))
                fig.add_scatter(x=h["mes"], y=h["inadimplencia_90"], name="Mais de 90 dias", mode="lines+markers",
                                line=dict(color=ui.WARN, width=2, dash="dot"))
                topo = max(0.02, float(np.nanmax(h[["inadimplencia", "inadimplencia_90"]].to_numpy(dtype=float),
                                                 initial=0)) * 1.25)
                fig.update_yaxes(range=[0, topo])
                grafico(fig, "Créditos vencidos (emissão)", 270, y_fmt=".1%")
            panel_title("Histórico mensal")
            t = h[["mes", "saldo", "pu", "rendimentos", "amortizacoes", "inadimplencia", "inadimplencia_90",
                   "subordinacao", "situacao", "link"]].copy().sort_values("mes", ascending=False)
            t.columns = ["Mês", "Saldo", "PU", "Juros", "Amortização", "Vencidos", "Mais de 90 dias", "Subordinação",
                         "Situação", "Informe"]
            tabela(t, fmts={"Mês": fmes, "Saldo": mi, "PU": lambda v: num(v, 2), "Juros": mi, "Amortização": mi,
                            "Vencidos": lambda v: pct(v, 1), "Mais de 90 dias": lambda v: pct(v, 1),
                            "Subordinação": lambda v: pct(v, 1)}, cores={"Situação": SIT_COR},
                   links={"Informe": "abrir"},
                   direita=["Saldo", "PU", "Juros", "Amortização", "Vencidos", "Mais de 90 dias", "Subordinação"])
            faixas = [("1 a 30 dias", "venc_1_30"), ("31 a 60", "venc_31_60"), ("61 a 90", "venc_61_90"),
                      ("91 a 180", "venc_91_180"), ("181 a 360", "venc_181_360"), ("Mais de 360", "venc_360_mais")]
            if any((u[cc] or 0) > 0 for _, cc in faixas):
                panel_title("Vencidos por prazo", f"informe de {fmes(u['mes'])}")
                tabela(pd.DataFrame([{f: u[cc] for f, cc in faixas}]), fmts={f: mi for f, _ in faixas},
                       direita=[f for f, _ in faixas])
        if not avs_c.empty:
            panel_title("Avisos e fatos relevantes", str(len(avs_c)))
            t = avs_c[["entrega", "categoria", "assunto", "trecho", "link"]].copy()
            t["trecho"] = t["trecho"].map(lambda v: corta(v, 260))
            t.columns = ["Entregue", "Tipo", "Assunto", "Trecho", "Link"]
            tabela(t, fmts={"Entregue": fdata}, links={"Link": "abrir"}, cores={"Assunto": ASS_COR}, quebra=True)
        if not adt_c.empty:
            n_rel = int((adt_c["relevante"] == "1").sum())
            panel_title("Aditamentos ao termo", f"{len(adt_c)}" + (f" · {n_rel} com mudança econômica" if n_rel else ""))
            st.markdown("".join(ui.aditamento_html(r) for _, r in adt_c.head(4).iterrows()), unsafe_allow_html=True)
            if len(adt_c) > 4:
                with st.expander(f"Anteriores ({len(adt_c) - 4})"):
                    st.markdown("".join(ui.aditamento_html(r) for _, r in adt_c.iloc[4:].iterrows()),
                                unsafe_allow_html=True)
        if not ass_c.empty:
            panel_title("Assembleias", str(len(ass_c)))
            t = ass_c[["data", "tipo", "situacao", "ordem_do_dia", "link_edital", "link_ata"]].copy()
            t["ordem_do_dia"] = t["ordem_do_dia"].map(lambda v: corta(v, 260))
            t.columns = ["Data", "Tipo", "Situação", "Ordem do dia", "Edital", "Ata"]
            tabela(t, fmts={"Data": lambda v: fdata(v, hora=True)}, links={"Edital": "abrir", "Ata": "abrir"},
                   cores={"Situação": lambda v: ui.WARN if v == "a realizar" else ui.MUTED}, quebra=True)
        panel_title("Documentos", f"{len(doc_c)} nos últimos 6 meses" if len(doc_c) else "")
        if doc_c.empty:
            vazio("Nenhum documento nos últimos 6 meses.")
        else:
            t = doc_c[["entrega", "categoria", "tipo", "especie", "ref", "link"]].copy()
            t["tipo"] = t["tipo"].str.replace(r"^Informe Mensal de CR[IA]$", "Informe mensal", regex=True)
            t.columns = ["Entregue", "Categoria", "Tipo", "Espécie", "Referência", "Documento"]
            tabela(t, fmts={"Entregue": lambda v: fdata(v, hora=True)}, links={"Documento": "abrir"})
        panel_title("Cadastro")
        sem_h = lambda v: "—" if v in ("", "-") else v
        cad = pd.DataFrame([{"ISIN planilha": c["isin_planilha"] or "—",
                             "ISIN Clube FII": c["isin_clube"] or ("— " + c["status_clube"] if c["status_clube"]
                                                                   not in ("", "ok") else "—"),
                             "ISIN no informe": c["isin_informe"] or "—", "Certificado pelo ISIN": sem_h(c["id_por_isin"]),
                             "Certificado pelo CETIP": sem_h(c["id_por_if"]), "Conferência": c["conferencia_status"] or "—",
                             "Clube FII": c["link_clube"]}])
        tabela(cad, links={"Clube FII": "abrir"},
               cores={"Conferência": lambda v: ui.NEG if v == "atenção" else (ui.POS if v == "ok" else ui.WARN)})
        if c["conferencia"]:
            muted(esc(c["conferencia"]))
        if u is not None:
            baixar([("Ficha", T_CRIS[T_CRIS["Código CETIP"] == cod], "Último informe"),
                    ("Histórico", h.drop(columns=["versao_n"], errors="ignore"), "Informe mensal por mês"),
                    ("Documentos", doc_c, "Documentos no Fundos.NET"), ("Avisos", avs_c, "Avisos lidos"),
                    ("Aditamentos", adt_c.drop(columns=["codigos"], errors="ignore"), "Aditamentos ao termo, com resumo"),
                    ("Assembleias", ass_c, "Assembleias")], f"cri_{cod}", "ficha")

# ───────────────────────────── Consultar ─────────────────────────────
elif PAG == "Consultar":
    q1, q2, _ = st.columns([3, 1, 4], vertical_alignment="bottom")
    with q1:
        codq = st.text_input("Código CETIP de um CRI fora da lista", key="cons_if", placeholder="ex.: 26G3806750")
    with q2:
        ir = st.button("Consultar", key="cons_ir", type="primary", width="stretch")
    if ir and codq:
        if not C.if_valido(codq):
            st.warning("Código inválido.")
        else:
            with st.spinner("Consultando…"):
                try:
                    st.session_state["cons_res"] = D.consultar(codq)
                except Exception as e:  # noqa: BLE001
                    st.session_state["cons_res"] = {"erro": str(e)}
    res = st.session_state.get("cons_res")
    if res:
        if res.get("erro"):
            st.error(res["erro"])
        else:
            a = res.get("achado")
            st.markdown(f'<div class="fc-nome">{esc(res["if"])}</div><div class="fc-meta">ISIN {esc(res["isin"])} · '
                        f'<a href="{res["url"]}" target="_blank">{esc(res["titulo"])}</a>'
                        + (f" · {esc(a['nome_fnet'])}" if a else " · sem certificado no Fundos.NET") + "</div>",
                        unsafe_allow_html=True)
            i = res.get("informe")
            if i:
                tiles([("Situação", i["situacao"] or "—", f"informe de {i['competencia'][:7]}", SIT_COR(i["situacao"])),
                       ("Saldo da série", mi(i["saldo"]), f"PU {num(i['pu'], 2)}", None),
                       ("Pago no mês", mi((i["rendimentos"] or 0) + (i["amortizacoes"] or 0)), "", None),
                       ("Vencidos", pct(i["inadimplencia"], 1), f"há mais de 90 dias: {pct(i['inadimplencia_90'], 1)}",
                        None),
                       ("Subordinação", pct(i["subordinacao"], 1), "", None)])
                muted(f"Taxa {esc(i['taxa'])} · vencimento {esc(fdata(i['vencimento']))} · lastro {esc(i['lastro'])} · "
                      f"<a href='{res['informe_link']}' target='_blank'>informe mensal ↗</a>")
            dd = res.get("documentos")
            if dd is not None and not dd.empty:
                panel_title("Documentos", str(len(dd)))
                t = dd[["data_entrega", "categoria", "tipo", "especie", "data_referencia", "link"]].copy()
                t.columns = ["Entregue", "Categoria", "Tipo", "Espécie", "Referência", "Documento"]
                tabela(t, links={"Documento": "abrir"})

# ───────────────────────────── Fontes e dados ─────────────────────────────
else:
    itens = [("CRIs", T_CRIS, "Último informe de cada CRI"),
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
        st.download_button("Planilha de CRIs", data=lambda: E.modelo_carteira(cart), file_name="cris.xlsx",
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
    tabela(t, quebra=True, vinc={"CRI": cr["codigo_if"].map(ficha_link)},
           cores={"Conferência": lambda v: ui.NEG if v == "atenção" else (ui.POS if v == "ok" else ui.WARN)})
    sem = cr[cr["id_fnet"] == ""]
    if not sem.empty:
        panel_title("Sem certificado no Fundos.NET", str(len(sem)))
        tabela(pd.DataFrame({"CRI": sem["rotulo"], "Motivo": sem["situacao"]}), quebra=True)
    with st.expander("Incluir ou tirar CRIs"):
        st.markdown(f"1. Baixe a **planilha de CRIs** acima.\n2. Na aba **CRIs**, uma linha por CRI: código CETIP "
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
