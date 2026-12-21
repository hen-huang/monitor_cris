"""Downloads do painel de CRIs: Excel (uma aba por tabela), CSV ou ZIP. (Parte genérica do Monitor de FIIs.)

Tudo é gerado na hora, a partir dos dados do Fundos.NET já carregados no painel (inclusive a última busca ao vivo).
Nada aqui consulta a internet.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_ILEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")      # caracteres que o Excel não aceita

# colunas com fração (0,05 = 5%): no Excel ganham formato de porcentagem
PCT = {"Subord. atual", "Subord. mínima", "Folga subord.", "Vencidos", "Vencidos >90d", "Rentab. mês",
       "Δ vencidos"}
MES = {"Mês ref.", "Competência", "Trimestre"}                # datas que valem pelo mês
TEXTO_LONGO = {"Resumo", "Trecho", "Ordem do dia", "Observação", "Detalhe", "Números citados", "Endereço"}


# ------------------------------------------------------------------ formatos
def _texto(v):
    if isinstance(v, str):
        return _ILEGAL.sub("", v)[:32000]
    return v


def _tipo_data(s: pd.Series) -> str | None:
    """'mes', 'data', 'datahora' ou None."""
    v = s.dropna()
    if v.empty:
        return None
    if pd.api.types.is_datetime64_any_dtype(s):
        x = v
    elif all(isinstance(i, (datetime, date, pd.Timestamp)) for i in v.head(50)):
        x = pd.to_datetime(v, errors="coerce").dropna()
        if x.empty:
            return None
    else:
        return None
    return "datahora" if ((x.dt.hour != 0) | (x.dt.minute != 0)).any() else "data"


def _eh_texto(s: pd.Series) -> bool:
    """object (pandas 2) ou str (pandas 3)."""
    return s.dtype == object or pd.api.types.is_string_dtype(s)


def _limpo(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for c in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[c]) and getattr(out[c].dt, "tz", None) is not None:
            out[c] = out[c].dt.tz_localize(None)
        elif _eh_texto(out[c]):
            out[c] = out[c].astype(object).map(_texto)
    return out


def csv_bytes(df: pd.DataFrame) -> bytes:
    """CSV para o Excel em português: separador ';', vírgula decimal, datas dd/mm/aaaa, UTF-8 com BOM."""
    out = _limpo(df)
    for c in out.columns:
        tipo = _tipo_data(out[c])
        if tipo:
            fmt = "%m/%Y" if c in MES else ("%d/%m/%Y %H:%M" if tipo == "datahora" else "%d/%m/%Y")
            out[c] = pd.to_datetime(out[c], errors="coerce").dt.strftime(fmt).fillna("")
        elif _eh_texto(out[c]):
            out[c] = out[c].astype(object).map(lambda v: (f"{v}".replace(".", ",") if isinstance(v, float) and not np.isnan(v) else
                                           (re.sub(r"\s*\n\s*", " | ", v) if isinstance(v, str) else v)))
    return out.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")


def _nome_aba(nome: str, usados: set) -> str:
    n = re.sub(r"[\[\]\*\?/\\:]", " ", nome)[:31].strip() or "Tabela"
    base, k = n, 2
    while n in usados:
        n = f"{base[:28]} {k}"
        k += 1
    usados.add(n)
    return n


def excel(tabelas: list[tuple[str, pd.DataFrame, str]], info: dict | None = None) -> bytes:
    """Uma aba por tabela (nome, df, descrição) e uma aba 'Leia-me' com a fonte e o horário dos dados."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    info = info or {}
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        usados: set = set()
        leia = [["Monitor de FIIs: dados para download"], [],
                ["Fonte", "Fundos.NET (B3): fnet.bmfbovespa.com.br, documentos públicos entregues pelos administradores"]]
        for k, v in info.items():
            leia.append([k, v])
        leia += [[], ["Aba", "Linhas", "O que tem"]]
        abas = []
        for nome, df, desc in tabelas:
            aba = _nome_aba(nome, usados)
            abas.append((aba, df))
            leia.append([aba, len(df), desc])
        leia += [[], ["Observações"],
                 ["%", "Colunas de porcentagem estão em formato de porcentagem (o valor guardado é a fração: 0,05 = 5%)."],
                 ["Links", "A coluna Link abre o documento original no Fundos.NET."],
                 ["Resumos", "Resumo automático (trechos do próprio relatório). Confira sempre no PDF."]]
        pd.DataFrame(leia).to_excel(xw, sheet_name="Leia-me", index=False, header=False)
        ws = xw.sheets["Leia-me"]
        ws["A1"].font = Font(bold=True, size=14)
        ws.column_dimensions["A"].width = 28
        ws.column_dimensions["B"].width = 18
        ws.column_dimensions["C"].width = 90
        for aba, df in abas:
            _limpo(df).to_excel(xw, sheet_name=aba, index=False)
            _formatar(xw.sheets[aba], df, Font, PatternFill, Alignment, get_column_letter)
    return buf.getvalue()


def _formatar(ws, df, Font, PatternFill, Alignment, get_column_letter):
    ws.freeze_panes = "A2"
    if len(df.columns):
        ws.auto_filter.ref = ws.dimensions
    cab = PatternFill("solid", fgColor="0B2545")
    for cel in ws[1]:
        cel.font = Font(bold=True, color="FFFFFF")
        cel.fill = cab
        cel.alignment = Alignment(vertical="center", wrap_text=True)
    n = len(df)
    for j, col in enumerate(df.columns, start=1):
        letra = get_column_letter(j)
        s = df[col]
        tipo = _tipo_data(s)
        fmt = None
        if tipo:
            fmt = "mm/yyyy" if col in MES else ("dd/mm/yyyy hh:mm" if tipo == "datahora" else "dd/mm/yyyy")
        elif col in PCT:
            fmt = "0.00%"
        elif pd.api.types.is_float_dtype(s):
            fmt = "#,##0.00" if s.abs().max(skipna=True) >= 1000 else "0.0000"
        link = col == "Link" or col in ("Edital", "Proposta", "Ata / sumário", "Último documento")
        longo = col in TEXTO_LONGO or col == "Ordem do dia"
        for i in range(2, n + 2):
            cel = ws[f"{letra}{i}"]
            if fmt and cel.value is not None:
                cel.number_format = fmt
            if link and isinstance(cel.value, str) and cel.value.startswith("http"):
                cel.hyperlink = cel.value
                cel.style = "Hyperlink"
            if longo:
                cel.alignment = Alignment(wrap_text=True, vertical="top")
        amostra = [len(str(col))] + [len(str(v)) for v in s.head(300) if v is not None and str(v) != "nan"]
        larg = int(np.percentile(amostra, 90)) + 2 if len(amostra) > 1 else len(str(col)) + 2
        ws.column_dimensions[letra].width = max(9, min(70 if longo else 45, larg, 90))
        if tipo:
            ws.column_dimensions[letra].width = 17 if tipo == "datahora" else 12


def zip_csv(tabelas: list[tuple[str, pd.DataFrame, str]], info: dict | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        usados: set = set()
        leia = ["Monitor de FIIs: dados para download", "Fonte: Fundos.NET (B3), documentos públicos dos fundos.", ""]
        leia += [f"{k}: {v}" for k, v in (info or {}).items()]
        leia += ["", "CSV com separador ';', vírgula decimal, datas dd/mm/aaaa e UTF-8 (abre direto no Excel).",
                 "Porcentagens estão como fração (0,05 = 5%).", "", "Arquivos:"]
        for nome, df, desc in tabelas:
            arq = _arquivo(nome, usados) + ".csv"
            z.writestr(arq, csv_bytes(df))
            leia.append(f"- {arq} ({len(df)} linhas): {desc}")
        z.writestr("LEIA-ME.txt", "\n".join(leia).encode("utf-8-sig"))
    return buf.getvalue()


def _arquivo(nome: str, usados: set) -> str:
    import unicodedata
    n = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    n = re.sub(r"[^A-Za-z0-9]+", "_", n).strip("_").lower() or "tabela"
    base, k = n, 2
    while n in usados:
        n, k = f"{base}_{k}", k + 1
    usados.add(n)
    return n




def modelo_carteira(cart) -> bytes:
    """Planilha da carteira de CRIs no formato que a coleta lê (aba CRIs) e uma aba com as instruções."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "CRIs"
    ws.append(["Código IF", "ISIN (opcional)", "Apelido (opcional)", "Observação (opcional)"])
    for _, r in cart.iterrows():
        ws.append([r.get("codigo_if", ""), r.get("isin", ""), r.get("apelido", ""), r.get("observacao", "")])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0B2545")
    for col, larg in zip("ABCD", (16, 18, 36, 50)):
        ws.column_dimensions[col].width = larg
    for row in ws.iter_rows(min_row=1, max_row=300, min_col=1, max_col=2):
        for c in row:
            c.number_format = "@"
    ws.freeze_panes = "A2"
    wi = wb.create_sheet("Como usar")
    for linha in INSTRUCOES:
        wi.append([linha])
    wi["A1"].font = Font(bold=True, size=14)
    wi.column_dimensions["A"].width = 120
    for row in wi.iter_rows():
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


INSTRUCOES = [
    "Como incluir ou tirar CRIs",
    "",
    "1. Na aba CRIs, uma linha por CRI. Só o Código IF (CETIP) é obrigatório, ex.: 26G3806750.",
    "2. O ISIN é opcional: sem ele, a coleta busca no Clube FII (clubefii.com.br/cri/<código IF>).",
    "3. Apelido e Observação são livres (aparecem no painel).",
    "4. Para tirar um CRI, apague a linha.",
    "5. Salve com o nome cris.xlsx e envie para a pasta config do repositório no GitHub (Add file > Upload files"
    " > arrastar > Commit changes). A coleta roda sozinha em seguida e traz 6 meses de histórico.",
]
