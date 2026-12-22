"""Visual compartilhado do monitor (cores claro/escuro, CSS, tabelas com ordenar/filtrar, gráficos, formatos).
Vem do Monitor de FIIs. Chame aplicar() no começo de cada rodada do painel."""
from __future__ import annotations

import html as _html
import itertools
from datetime import datetime

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# Ordenar (clique no título) e filtrar (caixa sob o título) nas tabelas do painel, no navegador, sem recarregar.
_JS_TABELAS = r"""
<script>
(function () {
  if (window.__tbFII2) { window.__tbFII2(); return; }
  const norm = s => (s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
  const numero = s => (s === undefined || s === null || s === "") ? NaN : Number(s);
  function filtro(txt) {
    const m = txt.trim().match(/^(>=|<=|>|<|=)\s*(-?[\d.]*,?\d+)\s*%?$/);
    if (m) return { op: m[1], v: parseFloat(m[2].replace(/\./g, "").replace(",", ".")) };
    return { txt: norm(txt) };
  }
  const partes = s => (s || "").split(/,\s+(?=[^,]*·)|\s*;\s*/).map(x => x.trim()).filter(x => x && x !== "—");
  function passa(td, f) {
    if (f.opt !== undefined) {                                  // opção escolhida na lista da coluna
      if (!f.opt) return true;
      const v = td.textContent.trim();
      return v === f.opt || partes(v).includes(f.opt);
    }
    if (f.txt !== undefined) return !f.txt || norm(td.textContent).includes(f.txt);
    let x = numero(td.dataset.v);
    if (isNaN(x)) return false;
    if (td.textContent.trim().endsWith("%")) x = x * 100;      // coluna em %: ">5" = mais de 5%
    return f.op === ">" ? x > f.v : f.op === "<" ? x < f.v : f.op === ">=" ? x >= f.v : f.op === "<=" ? x <= f.v : x === f.v;
  }
  function aplicar(tb) {
    const fs = [...tb.tHead.rows[1].cells].map(c => {
      const sel = c.querySelector("select");
      if (sel) { sel.classList.toggle("ativo", !!sel.value); return { opt: sel.value }; }
      const inp = c.querySelector("input");
      return inp ? filtro(inp.value) : { txt: "" };
    });
    let n = 0, t = 0;
    for (const tr of tb.tBodies[0].rows) {
      t++;
      const ok = fs.every((f, i) => !tr.cells[i] || passa(tr.cells[i], f));
      tr.style.display = ok ? "" : "none";
      if (ok) n++;
    }
    const cont = tb.closest(".tb-wrap").nextElementSibling;
    if (cont && cont.classList.contains("tb-cont"))
      cont.textContent = n < t ? n + " de " + t + " linhas (filtro ativo)" : "";
  }
  function ordenar(tb, i, th) {
    const dir = th.classList.contains("asc") ? "desc" : th.classList.contains("desc") ? "" : "asc";
    [...tb.tHead.rows[0].cells].forEach(c => c.classList.remove("asc", "desc"));
    if (dir) th.classList.add(dir);
    const corpo = tb.tBodies[0];
    const rows = [...corpo.rows];
    rows.sort((a, b) => {
      if (!dir) return a.dataset.i - b.dataset.i;               // terceiro clique: volta à ordem original
      const va = a.cells[i] ? a.cells[i].dataset.v || "" : "", vb = b.cells[i] ? b.cells[i].dataset.v || "" : "";
      const na = numero(va), nb = numero(vb);
      let r;
      if (va === "" || vb === "") r = (va === "") - (vb === "");          // vazios sempre no fim
      else if (!isNaN(na) && !isNaN(nb)) r = na - nb;
      else if (!isNaN(na)) r = -1;
      else if (!isNaN(nb)) r = 1;
      else r = va.localeCompare(vb, "pt-BR", { numeric: true });
      return (va === "" || vb === "") ? r : (dir === "asc" ? r : -r);
    });
    rows.forEach(r => corpo.appendChild(r));
  }
  function preparar(tb) {
    // o Streamlit pode reaproveitar a mesma tabela ao trocar de seção: refaz os filtros se o conteúdo mudou
    const assin = [...tb.tHead.rows[0].cells].map(c => c.textContent).join("|") + "#" + tb.tBodies[0].rows.length +
                  "#" + tb.tBodies[0].textContent.length;
    if (tb.dataset.ok === assin) return;
    [...tb.tHead.rows].slice(1).forEach(r => r.remove());
    [...tb.tHead.rows[0].cells].forEach(c => c.classList.remove("asc", "desc"));
    tb.dataset.ok = assin;
    [...tb.tBodies[0].rows].forEach((r, k) => { r.dataset.i = k; r.style.display = ""; });
    const titulos = [...tb.tHead.rows[0].cells];
    const linhas = [...tb.tBodies[0].rows];
    const comFiltro = linhas.length >= 6;                       // tabela pequena não precisa de filtro
    const fr = comFiltro ? tb.tHead.insertRow() : null;
    if (fr) fr.className = "filtros";
    titulos.forEach((th, i) => {
      th.title = "Ordenar";
      if (!th.__ord) { th.__ord = true; th.addEventListener("click", () => ordenar(tb, i, th)); }
      if (!fr) return;
      const c = document.createElement("th");
      // valores da coluna: lista de opções quando são poucos e curtos; senão caixa de texto com sugestões
      const cel = linhas.map(r => r.cells[i]).filter(Boolean);
      const numerica = cel.filter(td => td.dataset.v !== undefined && td.dataset.v !== "" &&
                                         !isNaN(Number(td.dataset.v))).length > cel.length / 2;
      const chave = {};                                          // ordem das opções: pelo valor bruto (datas certas)
      cel.forEach(td => { const ps = partes(td.textContent.trim());
                          ps.forEach(v => { if (!(v in chave)) chave[v] = ps.length === 1 && td.dataset.v ? td.dataset.v : v; }); });
      const vals = Object.keys(chave);
      const curtos = vals.length && vals.every(v => v.length <= 70);
      if (vals.length <= 1 && !numerica) { fr.appendChild(c); return; }   // coluna só de links: sem filtro
      if (!numerica && curtos && vals.length >= 2 && vals.length <= 60) {
        const sel = document.createElement("select");
        sel.appendChild(new Option("todos", ""));
        vals.sort((a, b) => String(chave[a]).localeCompare(String(chave[b]), "pt-BR", { numeric: true }))
            .forEach(v => sel.appendChild(new Option(v, v)));
        sel.addEventListener("change", () => aplicar(tb));
        c.appendChild(sel);
      } else {
        const inp = document.createElement("input");
        inp.placeholder = numerica ? "ex.: >5" : "filtrar";
        inp.title = numerica ? "Número: >0,5  \u003c10%  =0" : "Texto";
        if (!numerica && curtos && vals.length) {
          const dl = document.createElement("datalist");
          dl.id = "dl" + Math.random().toString(36).slice(2);
          vals.slice(0, 400).forEach(v => { const o = document.createElement("option"); o.value = v; dl.appendChild(o); });
          c.appendChild(dl);
          inp.setAttribute("list", dl.id);
        }
        inp.addEventListener("input", () => aplicar(tb));
        c.appendChild(inp);
      }
      fr.appendChild(c);
    });
  }
  const rodar = () => document.querySelectorAll("table.tb.ord").forEach(preparar);
  window.__tbFII2 = rodar;
  rodar();
  new MutationObserver(() => { clearTimeout(window.__tbFIIt); window.__tbFIIt = setTimeout(rodar, 120); })
    .observe(document.body, { childList: true, subtree: true });
})();
</script>
"""


def aplicar():
    """Define as cores do tema (claro/escuro) e injeta o CSS e o script das tabelas. Uma vez por rodada."""
    global DARK, BRAND, NAVY, CYAN, SKY, INK, MUTED, LINE, SURFACE, CARD, POS, NEG, WARN, SERIES, FONT, _BASE, _AX
    try:
        DARK = st.context.theme.type == "dark"
    except Exception:  # noqa: BLE001
        DARK = False
    BRAND = "#0A4263"
    if DARK:
        NAVY, CYAN, SKY = "#8CC8E8", "#3DB8E8", "#70B4CD"
        INK, MUTED = "#D8DEE4", "#8C98A4"
        LINE, SURFACE, CARD = "#2A3A48", "#16222D", "#111B24"
        POS, NEG, WARN = "#3CC487", "#F06A74", "#E0A33A"
    else:
        NAVY, CYAN, SKY = "#0A4263", "#00A0D7", "#70B4CD"
        INK, MUTED = "#474644", "#7A8794"
        LINE, SURFACE, CARD = "#DCE5EC", "#F3F7FA", "#FFFFFF"
        POS, NEG, WARN = "#138A55", "#C8323E", "#B7791F"
    SERIES = [NAVY, CYAN, WARN, SKY, "#7A5C99", POS, NEG, INK]
    FONT = "'Source Sans Pro', 'Helvetica Neue', Arial, sans-serif"

    st.markdown(f"""
    <style>
    /* a barra do topo (navegação e menu do Streamlit) fica só para ela: o conteúdo começa abaixo, sem sobrepor */
    .block-container {{ padding: 4.3rem 1.6rem 2rem 1.6rem; max-width: 100% !important; }}
    [data-testid="stVerticalBlock"] {{ gap: 0.45rem; }}
    footer {{ visibility: hidden; }}
    header[data-testid="stHeader"] {{ background: {CARD}; border-bottom: 1px solid {LINE}; }}
    .hd-title {{ color:{NAVY}; font-weight:800; font-size:24px; line-height:1.1; letter-spacing:-.2px; }}
    .hd-sub   {{ color:{CYAN}; font-weight:700; font-size:14.5px; margin-top:2px; }}
    .hd-stamp {{ color:{MUTED}; font-size:12.5px; margin:0; text-align:right; line-height:1.45; white-space:nowrap;
                 overflow:hidden; text-overflow:ellipsis; }}
    .tw {{ margin-top:10px; }}
    .hd-stamp b {{ color:{INK}; font-weight:600; }}
    [data-testid="stPopoverBody"] {{ min-width: min(760px, 94vw); }}
    .panel-title {{ color:{NAVY}; font-weight:700; font-size:12.5px; letter-spacing:.9px; text-transform:uppercase;
                   padding-bottom:2px; margin:18px 0 6px 0; }}
    .panel-title span {{ color:{MUTED}; font-weight:600; letter-spacing:.3px; text-transform:none; margin-left:6px; }}
    .muted {{ color:{MUTED}; font-size:12.5px; line-height:1.5; }}
    .resumo {{ background:{SURFACE}; border-left:4px solid {CYAN}; border-radius:6px; padding:9px 14px;
               font-size:15px; line-height:1.6; color:{INK}; margin:6px 0 4px 0; }}
    .resumo ul {{ margin:0; padding-left:2px; list-style:none; }}
    .resumo li {{ margin:2px 0; }}
    .resumo .m {{ display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:7px; }}
    .alerta {{ background:{CARD}; border:1px solid {LINE}; border-left:3px solid {WARN}; border-radius:6px;
               padding:8px 12px; font-size:13.5px; color:{INK}; margin:0 0 6px 0; line-height:1.45; }}
    .alerta a {{ color:{CYAN}; font-weight:600; text-decoration:none; margin-left:4px; }}
    .vazio {{ color:{MUTED}; font-size:13px; padding:10px 2px; }}
    .fc-nome {{ color:{NAVY}; font-size:22px; font-weight:800; line-height:1.2; margin:8px 0 2px 0; }}
    .fc-meta {{ color:{MUTED}; font-size:13px; line-height:1.5; margin:2px 0 8px 0; }}
    .fc-meta a {{ color:{CYAN}; text-decoration:none; font-weight:600; }}
    [data-testid="stSegmentedControl"] button p {{ font-weight:600; }}
    [data-testid="stTabs"] [role="tablist"] {{ gap:2px 14px; border-bottom:1px solid {LINE}; flex-wrap:wrap; }}
    [data-testid="stTabs"] [role="tab"], [data-testid="stTabs"] [role="tab"] p {{ font-weight:600; font-size:13.5px;
        letter-spacing:0; text-transform:none; color:{MUTED}; }}
    [data-testid="stTabs"] [role="tab"][aria-selected="true"], [data-testid="stTabs"] [role="tab"][aria-selected="true"] p
        {{ color:{NAVY} !important; }}
    .tw {{ container-type:inline-size; width:100%; }}
    .tiles {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(150px, 1fr)); gap:7px; margin-bottom:6px; }}
    .tiles.n3 {{ grid-template-columns:repeat(3, minmax(0, 1fr)); }}
    .tiles.n4 {{ grid-template-columns:repeat(4, minmax(0, 1fr)); }}
    .tiles.n6 {{ grid-template-columns:repeat(6, minmax(0, 1fr)); }}
    .tiles.n5 {{ grid-template-columns:repeat(5, minmax(0, 1fr)); }}
    @container (max-width: 1100px) {{ .tiles.n6 {{ grid-template-columns:repeat(3, minmax(0, 1fr)); }} }}
    @container (max-width: 760px) {{ .tiles.n6, .tiles.n5, .tiles.n4 {{ grid-template-columns:repeat(2, minmax(0, 1fr)); }} }}
    .tile {{ background:{CARD}; border:1px solid {LINE}; border-radius:8px; padding:10px 14px 11px 14px; min-width:0; }}
    .tile .l {{ color:{MUTED}; font-size:11.5px; font-weight:600; letter-spacing:.6px; text-transform:uppercase;
               line-height:1.25; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
    .tile .v {{ color:{NAVY}; font-size:23px; font-weight:700; line-height:1.3; white-space:nowrap;
               font-variant-numeric:tabular-nums; margin-top:2px; }}
    .tile .d {{ font-size:12px; font-weight:500; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
    div.tb-wrap {{ width:100%; overflow-x:auto; border:1px solid {LINE}; border-radius:8px; margin:2px 0 6px 0; }}
    div.tb-wrap table.tb {{ width:100%; border-collapse:separate; border-spacing:0; margin:0; font-size:13.5px;
                            font-variant-numeric:tabular-nums; color:{INK}; background:{CARD}; border:none; }}
    div.tb-wrap table.tb th {{ background:{SURFACE}; color:{NAVY}; font-weight:700; font-size:12px; text-align:left;
                               padding:0 12px; height:34px; white-space:nowrap; border:none;
                               border-bottom:1px solid {LINE}; letter-spacing:.2px; }}
    div.tb-wrap table.tb th:first-child, div.tb-wrap table.tb td:first-child {{ border-left:none; }}
    div.tb-wrap table.tb td {{ padding:0 12px; height:34px; white-space:nowrap; border:none; border-top:1px solid {LINE};
                               max-width:360px; overflow:hidden; text-overflow:ellipsis; }}
    div.tb-wrap table.tb tbody tr:first-child td {{ border-top:none; }}
    div.tb-wrap table.tb .r {{ text-align:right; }}
    div.tb-wrap table.tb.quebra td {{ white-space:normal; max-width:520px; line-height:1.4; padding:7px 12px; height:auto; }}
    div.tb-wrap table.tb.quebra td.r {{ white-space:nowrap; }}
    div.tb-wrap table.tb tbody tr:hover td {{ background:{SURFACE}; }}
    div.tb-wrap table.tb tr.grupo td {{ background:{SURFACE}; color:{NAVY}; font-weight:800; font-size:12.5px;
                                        letter-spacing:.8px; text-transform:uppercase; height:28px; }}
    div.tb-wrap table.tb a {{ color:{CYAN}; text-decoration:none; font-weight:600; }}
    div.tb-wrap table.tb a[target="_self"] {{ color:{NAVY}; }}
    div.tb-wrap table.tb a[target="_self"]:hover {{ color:{CYAN}; text-decoration:underline; }}
    div.tb-wrap table.tb tr.dest td {{ font-weight:700; }}
    div.tb-wrap table.tb.ord thead tr:first-child th {{ cursor:pointer; user-select:none; }}
    div.tb-wrap table.tb.ord thead tr:first-child th:hover {{ text-decoration:underline; }}
    div.tb-wrap table.tb th.asc::after {{ content:" ▲"; font-size:10px; }}
    div.tb-wrap table.tb th.desc::after {{ content:" ▼"; font-size:10px; }}
    div.tb-wrap table.tb tr.filtros th {{ background:{CARD}; padding:0 8px 2px 8px; height:auto; }}
    div.tb-wrap table.tb tr.filtros input {{ width:100%; min-width:40px; box-sizing:border-box; border:none;
        border-bottom:1px solid transparent; border-radius:0; padding:3px 4px; font-size:12px; font-weight:400;
        background:transparent; color:{INK}; outline:none; }}
    div.tb-wrap table.tb tr.filtros input::placeholder {{ color:{MUTED}; opacity:.45; }}
    div.tb-wrap table.tb tr.filtros select {{ width:100%; min-width:60px; border:none; border-bottom:1px solid transparent;
        background:transparent; color:{MUTED}; font-size:12px; padding:3px 2px; outline:none; cursor:pointer; }}
    div.tb-wrap table.tb tr.filtros select.ativo {{ color:{INK}; font-weight:600; border-bottom-color:{CYAN}; }}
    div.tb-wrap table.tb tr.filtros select option {{ color:{INK}; font-weight:400; }}
    div.tb-wrap table.tb tr.filtros input:focus {{ border-bottom-color:{CYAN}; }}
    div.tb-wrap table.tb tr.filtros input:not(:placeholder-shown) {{ border-bottom-color:{CYAN}; font-weight:600; }}
    .tb-cont {{ font-size:12px; color:{MUTED}; margin:-3px 0 6px 2px; min-height:2px; }}
    .nt {{ border-bottom:1px solid {LINE}; padding:7px 2px; font-size:14.5px; line-height:1.4; }}
    .nt a {{ color:{INK}; text-decoration:none; font-weight:600; }}
    .nt a:hover {{ color:{CYAN}; }}
    .nt .f {{ color:{MUTED}; font-size:12.5px; }}
    .chip {{ display:inline-block; background:{SURFACE}; border:1px solid {LINE}; border-radius:12px; padding:1px 9px;
             margin:0 5px 5px 0; font-size:12.5px; color:{INK}; }}
    .chip b {{ color:{NAVY}; }}
    .rs {{ margin:2px 0 4px 0; padding-left:2px; list-style:none; }}
    .rs li {{ margin:3px 0; font-size:14px; line-height:1.45; color:{INK}; }}
    .rs li .t {{ color:{NAVY}; font-weight:700; font-size:12px; letter-spacing:.4px; text-transform:uppercase; margin-right:6px; }}
    .adt {{ background:{CARD}; border:1px solid {LINE}; border-left:3px solid {LINE}; border-radius:8px;
            padding:9px 14px 8px 14px; margin:0 0 7px 0; }}
    .adt.rel {{ border-left-color:{WARN}; }}
    .adt .h {{ display:flex; flex-wrap:wrap; align-items:center; gap:3px 10px; font-size:12.5px; color:{MUTED}; }}
    .adt .h b {{ color:{NAVY}; font-size:14.5px; font-weight:700; }}
    .adt .h .chip {{ margin:0; font-size:11.5px; padding:0 8px; }}
    .adt .h a {{ margin-left:auto; color:{CYAN}; font-weight:600; text-decoration:none; white-space:nowrap; }}
    .adt .mot {{ font-size:14px; color:{INK}; margin:5px 0 1px 0; line-height:1.45; }}
    .adt ul {{ margin:3px 0 1px 0; padding-left:18px; }}
    .adt li {{ font-size:13.5px; line-height:1.45; color:{INK}; margin:1px 0; }}
    .adt li::marker {{ color:{MUTED}; }}
    .trecho {{ border-left:3px solid {LINE}; padding:4px 10px; margin:3px 0 6px 0; font-size:13.5px; color:{INK}; }}
    </style>
    """, unsafe_allow_html=True)

    st.html(_JS_TABELAS, unsafe_allow_javascript=True)
    _BASE = dict(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", separators=",.",
                 font=dict(family=FONT, size=13.5, color=INK), margin=dict(t=36, b=32, l=10, r=10),
                 hoverlabel=dict(bgcolor=CARD, bordercolor=LINE, font=dict(family=FONT, size=13.5, color=INK)),
                 legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1,
                             bgcolor="rgba(0,0,0,0)"))
    _AX = dict(gridcolor=LINE, zerolinecolor=LINE, linecolor=LINE, automargin=True)


DARK = False
BRAND = NAVY = "#0A4263"
CYAN, SKY, INK, MUTED = "#00A0D7", "#70B4CD", "#474644", "#7A8794"
LINE, SURFACE, CARD = "#DCE5EC", "#F3F7FA", "#FFFFFF"
POS, NEG, WARN = "#138A55", "#C8323E", "#B7791F"
SERIES = [NAVY, CYAN, WARN, SKY, "#7A5C99", POS, NEG, INK]
FONT = "sans-serif"
_BASE: dict = {}
_AX: dict = {}



# ───────────────────────────── formatos ─────────────────────────────
def vazio(v) -> bool:
    try:
        return v is None or (isinstance(v, float) and np.isnan(v)) or (v is pd.NaT) or (pd.isna(v) is True)
    except (TypeError, ValueError):
        return False


def num(v, casas=2) -> str:
    if vazio(v):
        return "—"
    return f"{v:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def pct(v, casas=2, sinal=False) -> str:
    if vazio(v):
        return "—"
    s = num(v * 100, casas) + "%"
    return ("+" + s) if sinal and v > 0 else s


def reais(v, casas=2) -> str:
    return "—" if vazio(v) else "R$ " + num(v, casas)


def mi(v) -> str:
    """Dinheiro compacto: R$ 12,3 mi · R$ 850 mil · R$ 4.200 · zero vira —."""
    if vazio(v) or v == 0:
        return "—"
    a = abs(v)
    if a >= 1e6:
        return "R$ " + num(v / 1e6, 1) + " mi"
    if a >= 1e3:
        return "R$ " + num(v / 1e3, 0) + " mil"
    return "R$ " + num(v, 0)


def fdata(v, hora=False) -> str:
    if vazio(v):
        return "—"
    v = pd.Timestamp(v)
    return v.strftime("%d/%m/%Y %H:%M" if hora else "%d/%m/%Y")


def fmes(v) -> str:
    if vazio(v):
        return "—"
    m = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
    v = pd.Timestamp(v)
    return f"{m[v.month - 1]}/{str(v.year)[2:]}"


def esc(t) -> str:
    return _html.escape(str(t), quote=True).replace("$", "&#36;")


def aditamento_html(r) -> str:
    """Cartão de um aditamento: ordinal, data, aprovação, temas, motivo e o que muda."""
    data = r["entrega"].strftime("%d/%m/%Y") if pd.notna(r.get("entrega")) else ""
    temas = [t for t in str(r.get("assuntos") or "").split("; ") if t]
    cab = [f"<b>{esc((r.get('ordinal') or 'Aditamento').capitalize())}</b>", f"<span>{esc(data)}</span>"]
    if r.get("aprovacao"):
        cab.append(f"<span>{esc(r['aprovacao'])}</span>")
    cab += [f'<span class="chip">{esc(t)}</span>' for t in temas[:4]]
    if r.get("link"):
        cab.append(f'<a href="{esc(r["link"])}" target="_blank">abrir ↗</a>')
    corpo = f'<div class="mot">{esc(r["motivo"])}</div>' if r.get("motivo") else ""
    alts = [a for a in str(r.get("alteracoes") or "").split("\n") if a.strip()]
    if alts:
        corpo += "<ul>" + "".join(f"<li>{esc(a)}</li>" for a in alts[:6]) + "</ul>"
    if not corpo:
        txt = "Sem resumo: abra o documento." if str(r.get("lido")) == "1" else "O texto entra numa das próximas coletas."
        corpo = f'<div class="mot" style="color:{MUTED}">{txt}</div>'
    rel = " rel" if str(r.get("relevante")) == "1" else ""
    return f'<div class="adt{rel}"><div class="h">{"".join(cab)}</div>{corpo}</div>'


def panel_title(t, extra: str = ""):
    x = f"<span>{esc(extra)}</span>" if extra else ""
    st.markdown(f'<div class="panel-title">{esc(t)}{x}</div>', unsafe_allow_html=True)


def muted(t):
    st.markdown(f'<div class="muted">{t}</div>', unsafe_allow_html=True)


def cor_sinal(v, inverter=False):
    if vazio(v) or v == 0:
        return MUTED
    return POS if (v > 0) != inverter else NEG


def tiles(celulas):
    n = len(celulas)
    cls = f"tiles n{n}" if n in (3, 4, 5, 6) else "tiles"
    h = "".join(f'<div class="tile"><div class="l" title="{esc(l)}">{esc(l)}</div><div class="v">{esc(v)}</div>'
                f'<div class="d" style="color:{c or MUTED}" title="{esc(d)}">{esc(d)}</div></div>' for l, v, d, c in celulas)
    st.markdown(f'<div class="tw"><div class="{cls}">{h}</div></div>', unsafe_allow_html=True)


_RX_DATA = __import__("re").compile(r"^(?:(\d{2})/)?(\d{2})/(\d{4})(?:\s+(\d{2}:\d{2}))?(?:\s*·.*)?$")


def _bruto(v) -> str:
    """Valor para ordenar e filtrar no navegador (número, data ISO ou texto)."""
    if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NaT:
        return ""
    if isinstance(v, (bool, np.bool_)):
        return "1" if v else "0"
    if isinstance(v, (int, float, np.integer, np.floating)):
        return repr(float(v))
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.isoformat()
    t = str(v).strip()
    m = _RX_DATA.match(t)
    if m:                                   # "31/12/2025", "31/12/2025 18:00", "11/2026" -> ISO, para ordenar certo
        d, mes, ano, hora = m.group(1), m.group(2), m.group(3), m.group(4) or ""
        return f"{ano}-{mes}-{d or '01'}" + (f"T{hora}" if hora else "")
    return t


def tabela(df: pd.DataFrame, fmts=None, cores=None, links=None, quebra=False, destaque=None, grupo=None,
           direita=None):
    """Tabela compacta. links: coluna -> coluna com o endereço (vira 'abrir'); destaque: série booleana (negrito);
    grupo: coluna cujo valor, quando muda, gera uma linha de grupo (e a coluna não aparece)."""
    if df is None or df.empty:
        st.caption("sem dados")
        return
    fmts, cores, links = fmts or {}, cores or {}, links or {}
    df = df.copy()
    for k in links:
        if k not in df.columns:          # coluna só de link: texto "abrir" no fim da tabela
            df[k] = "abrir"
    ocultas = set(links.values()) | ({grupo} if grupo else set())
    cols = [c for c in df.columns if c not in ocultas]
    dir_ = set(direita or []) | {c for c in cols if c in fmts or pd.api.types.is_numeric_dtype(df[c])}
    dir_ -= set(links)
    th = "".join(f'<th class="{"r" if c in dir_ else ""}">{esc(c)}</th>' for c in cols)
    linhas, atual = [], object()
    dest = list(destaque) if destaque is not None else [False] * len(df)
    for i, (_, row) in enumerate(df.iterrows()):
        if grupo and row[grupo] != atual:
            atual = row[grupo]
            linhas.append(f'<tr class="grupo"><td colspan="{len(cols)}">{esc(atual)}</td></tr>')
        tds = []
        for c in cols:
            v = row[c]
            if c in links:
                url = row[links[c]]
                txt = (f'<a href="{esc(url)}" target="{"_self" if str(url).startswith("?") else "_blank"}" rel="noopener">{esc(v if not vazio(v) and v != "" else "abrir")}</a>'
                       if isinstance(url, str) and url else
                       (esc(v) if not vazio(v) and v not in ("", "abrir", "ver") else "—"))
                tds.append(f'<td data-v="{esc(_bruto(v))}">{txt}</td>')
                continue
            if c in fmts:
                txt = fmts[c](v)
            elif isinstance(v, (float, np.floating)):
                txt = num(v, 2)
            elif isinstance(v, pd.Timestamp):
                txt = fdata(v)
            else:
                txt = "—" if vazio(v) or v == "" else str(v)
            cor = cores[c](v) if c in cores else None
            estilo = f' style="color:{cor}"' if cor else ""
            tds.append(f'<td class="{"r" if c in dir_ else ""}"{estilo} title="{esc(txt)}" '
                       f'data-v="{esc(_bruto(v))}">{esc(txt)}</td>')
        linhas.append(f'<tr class="{"dest" if dest[i] else ""}">{"".join(tds)}</tr>')
    classes = "tb" + (" quebra" if quebra else "") + ("" if grupo else " ord")   # agrupadas por dia: sem ordenar
    st.markdown(f'<div class="tb-wrap"><table class="{classes}"><thead><tr>{th}</tr></thead>'
                f'<tbody>{"".join(linhas)}</tbody></table></div><div class="tb-cont"></div>', unsafe_allow_html=True)


_CHAVE = itertools.count()


def grafico(fig: go.Figure, titulo: str = "", altura: int = 330, y_fmt: str | None = None):
    fig.update_layout(**_BASE, height=altura)
    if titulo:      # título numa linha e legenda na linha de baixo, à esquerda: um não cobre o outro em tela estreita
        fig.update_layout(title=dict(text=titulo, font=dict(size=14, color=NAVY), x=0, xanchor="left", y=1,
                                     yanchor="top", yref="container", pad=dict(t=6)),
                          margin=dict(t=62), legend=dict(x=0, xanchor="left", y=1.0, yanchor="bottom"))
    fig.update_xaxes(**_AX)
    if any(t.x is not None and len(t.x) and pd.api.types.is_datetime64_any_dtype(pd.Series(t.x)) for t in fig.data):
        fig.update_xaxes(tickformat="%m/%Y")          # o Plotly escreve os meses em inglês
    fig.update_yaxes(**_AX, tickformat=y_fmt)
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False, "locale": "pt-BR"},
                    key=f"g{next(_CHAVE)}")


