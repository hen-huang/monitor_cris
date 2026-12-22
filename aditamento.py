"""Resumo de aditamento ao termo de securitização: motivo, aprovação, o que muda e temas, a partir do texto do PDF."""
from __future__ import annotations

import re

ORDINAIS = {"PRIMEIRO": 1, "SEGUNDO": 2, "TERCEIRO": 3, "QUARTO": 4, "QUINTO": 5, "SEXTO": 6, "SETIMO": 7, "SÉTIMO": 7,
            "OITAVO": 8, "NONO": 9, "DECIMO": 10, "DÉCIMO": 10}
_RUIDO = [r"Document signed at[^.]*?\.\s*To validate[^ ]*\s+[^ ]*\s+[^ ]*\s+[^ ]*\s+https?://\S+",
          r"Documento assinado no Assinador[^.]*\.\s*Para validar o documento e suas assinaturas acesse\s+https?://\S+",
          r"DocuSign Envelope ID:\s*[0-9A-F-]{20,}", r"Clicksign\s+[0-9a-f-]{20,}", r"https?://\S+",
          r"P[áa]gina \d+ de \d+", r"\bPage \d+ of \d+",
          r"P[áa]gina integrante d[oa] .{0,320}?(S\.\s?A\.|Ltda\.)\s*\d{0,3}"]
TEMAS = [
    ("remuneração", r"remunera[çc][ãa]o|juros remunerat|taxa de juros|spread|sobretaxa|IPCA\s*\+|CDI\s*\+|taxa DI|atualiza[çc][ãa]o monet"),
    ("vencimento e prazo", r"data de vencimento|prazo de vencimento|prorroga"),
    ("amortização e cronograma", r"amortiza[çc][ãa]o|cronograma|tabela de pagamento|fluxo de pagamento|datas? de pagamento|car[êe]ncia|curva"),
    ("garantias", r"garantia(?! firme)|aliena[çc][ãa]o fiduci|cess[ãa]o fiduci|fian[çc]a|\baval\b|hipoteca|penhor|fiador"),
    ("fundos e despesas", r"fundo de reserva|fundo de despesas|fundo de obras|fundo de liquidez|despesas"),
    ("índices e covenants", r"raz[ãa]o (m[íi]nima )?de garantia|[íi]ndice de cobertura|covenant|[íi]ndices? financeiro|\bLTV\b|raz[ãa]o m[íi]nima"),
    ("vencimento ou resgate antecipado", r"vencimento antecipado|resgate antecipado|amortiza[çc][ãa]o extraordin|pagamento antecipado|oferta de resgate"),
    ("valor e quantidade", r"valor total da emiss[ãa]o|quantidade de cri|valor nominal unit|montante m[íi]nimo|distribui[çc][ãa]o parcial|bookbuilding|lote adicional"),
    ("séries e subordinação", r"subordina|s[êe]nior|mezanino|nova s[ée]rie|classes?\b"),
    ("lastro e créditos", r"cr[ée]ditos imobili[áa]rios|direitos credit[óo]rios|\blastro\b|\bCCI\b|c[ée]dula de cr[ée]dito|\bCCB\b|deb[êe]ntures?\b|\bdevedora\b|im[óo]ve(l|is)"),
    ("prestadores e partes", r"agente fiduci[áa]rio|custodiante|escriturador|servicer|coordenador|denomina[çc][ãa]o social|qualifica[çc][ãa]o da securitizadora|auditor|banco liquidante"),
    ("ajuste formal", r"erro (formal|material)|exig[êe]ncias?|dados banc[áa]rios|\bconta (corrente|centralizadora|fundo|do fundo)|comunica[çc][õo]es|fator de risco|data de assinatura"),
]
ECONOMICOS = {"remuneração", "vencimento e prazo", "amortização e cronograma", "garantias", "índices e covenants",
              "vencimento ou resgate antecipado", "valor e quantidade", "séries e subordinação", "fundos e despesas"}
_MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro"]
_DATA = r"\d{1,2}º?\s+de\s+(?:" + "|".join(_MESES) + r")\s+de\s+\d{4}"
_VERBO = r"alter|ajust|inclu|inser|acrescent|exclu|suprim|substitu|retific|corrig|atualiz|prorrog|reflet|modific|refaz|consolid"


_LINHA_RUIDO = re.compile(r"assinad[oa]s? (digitalmente|eletronicamente|no Assinador|por\b)|Para validar|Para verificar|"
                          r"assinaturas acesse|signed at|To validate|Clicksign|DocuSign Envelope|MP 2\.200-2|"
                          r"utilize o c[óo]digo|portaldeassinaturas|izisign|certdigitaltech", re.I)


def limpar(texto: str) -> str:
    linhas, resto = [], 0
    for l in (texto or "").splitlines():
        if _LINHA_RUIDO.search(l):
            nomes = re.search(r"assinad[oa] (digitalmente |eletronicamente )?por\b", l, re.I)
            resto = 2 if nomes and not l.rstrip().endswith(".") else 0
            continue
        if resto and len(l) < 200:
            resto = 0 if l.rstrip().endswith(".") else resto - 1
            continue
        if re.fullmatch(r"\s*\d{1,3}\s*", l):
            continue
        linhas.append(l)
    t = "\n".join(linhas)
    for rx in _RUIDO:
        t = re.sub(rx, " ", t, flags=re.I)
    t = re.sub(r"\s*\n\s*", " ", t)
    return re.sub(r"\s{2,}", " ", t).strip()


_NUM = (r"um|uma|dois|duas|tr[êe]s|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|quatorze|catorze|quinze|"
        r"vinte|trinta|quarenta|cinquenta|sessenta|setenta|oitenta|noventa|cem|cento|duzent|trezent|quatrocent|"
        r"quinhent|seiscent|setecent|oitocent|novecent|mil|milh|bilh|primeir|segund|terceir|quart|quint|sext|s[ée]tim|"
        r"oitav|non[oa]|d[ée]cim|vig[ée]sim|trig[ée]sim|quadrag|quinquag|sexag|septuag|octog|nonag|cent[ée]sim|"
        r"ducent|inteir|e")


def _enxugar(s: str) -> str:
    """Tira parênteses de termos definidos, números por extenso e remissões."""
    s = re.sub(r"\(\s*[“\"][^”\"]{1,80}[”\"](\s*(e|ou|,)\s*[“\"][^”\"]{1,80}[”\"])*\s*(,\s*respectivamente)?\s*\)", "", s)
    s = re.sub(r"\((conforme|nos termos|tal como|segundo)[^()]{0,160}\)", "", s, flags=re.I)
    s = re.sub(r"(R\$\s?[\d.,]+)\s+\d{1,3}\s+(?=\()", r"\1 ", s)
    s = re.sub(r"\((?:[a-zà-ú]+[\s,]*){1,14}(reais|por cento|centavos)[^()]*\)", "", s, flags=re.I)
    s = re.sub(r"\((?:\s*(?:" + _NUM + r")\w*[\s,-]*)+\)", "", s, flags=re.I)
    s = re.sub(r"\s+([,.;:)])", r"\1", s)
    return re.sub(r"\s{2,}", " ", s).strip()


def _data_br(s: str) -> str:
    m = re.search(r"(\d{1,2})º?\s+de\s+(" + "|".join(_MESES) + r")\s+de\s+(\d{4})", s, re.I)
    if m:
        return f"{int(m.group(1)):02d}/{_MESES.index(m.group(2).lower()) + 1:02d}/{m.group(3)}"
    m = re.search(r"(\d{2})[/.](\d{2})[/.](\d{4})", s)
    return f"{m.group(1)}/{m.group(2)}/{m.group(3)}" if m else ""


def _frase(s: str, n: int = 260) -> str:
    s = " ".join(s.split()).strip(" ;,.:")
    if s.count("”") > s.count("“"):
        s = s.rstrip("”").strip(" ;,.:")
    if len(s) > n:
        s = s[:n].rsplit(" ", 1)[0].rstrip(" ,;(") + "…"
    return s[:1].upper() + s[1:] if s else s


def ordinal(t: str) -> str:
    m = re.search(r"\b(PRIMEIRO|SEGUNDO|TERCEIRO|QUARTO|QUINTO|SEXTO|S[ÉE]TIMO|OITAVO|NONO|D[ÉE]CIMO)"
                  r"(\s+(PRIMEIRO|SEGUNDO|TERCEIRO|QUARTO|QUINTO|SEXTO|S[ÉE]TIMO|OITAVO|NONO))?\s+(TERMO\s+DE\s+)?ADITAMENTO",
                  t[:4000], re.I)
    if m:
        n = ORDINAIS.get(m.group(1).upper(), 0) + ORDINAIS.get((m.group(3) or "").upper(), 0)
        return f"{n}º aditamento" if n else ""
    m = re.search(r"\b(\d{1,2})[ºª°]\s*(\(\w+\)\s*)?ADITAMENTO", t[:4000], re.I)
    return f"{int(m.group(1))}º aditamento" if m else ""


def secoes(t: str) -> tuple[str, str]:
    """(considerandos, cláusulas operativas sem o texto padrão e sem o anexo consolidado)."""
    ic = re.search(r"CONSIDERANDO|Considerando que|CONSIDERA[ÇC][ÕO]ES PRELIMINARES|Considera[çc][õo]es Preliminares", t[:60000])
    base = ic.end() if ic else 0
    ir = re.search(r"\bRESOLVE[MN]?\b|\bresolvem\b|\bt[êe]m,? entre si,? justo|\bACORDAM\b|\bajustam\b.{0,60}celebrar|"
                   r"\bV[êe]m,? por este|\bISTO POSTO|\bfirmar o presente|\bcelebram o presente",
                   t[base:base + 40000], re.I)
    if not ir:
        ir = re.search(r"CL[ÁA]USULA PRIMEIRA|CL[ÁA]USULA 1\b|(?<![\d.])1\.1\.?\s+[A-ZÁÉÍÓÚ“]", t[base:base + 40000])
    ini_op = base + (ir.start() if ir else 0)
    cons = t[ic.start():ini_op] if ic else ""
    op = t[ini_op:ini_op + 40000]
    fim = re.search(r"\b\d{1,2}(\.\d)?\.?\s*(DA\s+|DAS\s+)?(RATIFICA[ÇC](?:[ÃA]O|[ÕO]ES)|DISPOSI[ÇC][ÕO]ES GERAIS|"
                    r"DISPOSI[ÇC][ÕO]ES FINAIS|DECLARA[ÇC][ÕO]ES|FORO|LEI APLIC)\b|"
                    r"CL[ÁA]USULA\s+\w+\s*[-–:.]?\s*(DA\s+|DAS\s+)?(RATIFICA|DISPOSI[ÇC][ÕO]ES|DECLARA|FORO)|"
                    r"\bRatifica[çc](?:[ãa]o|[õo]es)\.\s|Ficam ratificad|ratificam(,| e)|permanecem inalterad|"
                    r"permanecem v[áa]lidas|Seção\s+Ratifica", op[200:], re.I)
    if fim:
        op = op[:200 + fim.start()]
    return cons, op


def _itens_cons(cons: str) -> list[str]:
    ini = r"(?:^|[;:.]\s*(?:e\s+)?|\bQUE\s*:?\s*)"
    for rx in (ini + r"\(\s*([ivx]{1,5})\s*\)\s+", ini + r"\(?\b([a-h])\)\s+", ini + r"\(?\b([A-H])\)\s+",
               ini + r"\b([IVX]{1,4})[.)–-]\s+"):
        p = re.split(rx, cons)
        if len(p) >= 5 and len(p[0]) < 160:
            return [p[k] for k in range(2, len(p), 2)]
    return [cons] if cons else []


_GENERICO = re.compile(r"^(refletir |promover |formalizar |prever |realizar |aprovar )?(as |a )?(demais |determinadas |seguintes )?"
                       r"(altera[çc][õo]es|mat[ée]rias|disposi[çc][õo]es|reda[çc][õo]es|cl[áa]usulas|termos e condi[çc][õo]es)"
                       r"( (indicadas|descritas|previstas|objeto|abaixo|deste|do presente|desejadas|necess[áa]rias)[^,;]{0,80})?[.…]?$", re.I)


def _motivo(cons: str) -> str:
    melhor, nota = "", 0
    for it in _itens_cons(cons):
        n = 0
        if re.search(r"\bpresente\b[^;]{0,40}aditamento|deste aditamento", it, re.I):
            n += 2
        if re.search(r"(desejam|decide[mn]?|decidiram|resolve[mn]?|pretende[mn]?|necess[áa]rio|faz-se necess)[^;]{0,60}"
                     r"(aditar|celebrar|alterar|ajustar|corrigir|retificar)", it, re.I):
            n += 3
        if re.search(r"deliber|aprova(ram|do|da)\b|aprovou", it, re.I) and re.search(r"assembleia|titulares|investidores", it, re.I):
            n += 3
        if re.search(r"solicit|requer|pleite|em raz[ãa]o d|tendo em vista", it, re.I):
            n += 1
        if re.search(r"\bcelebraram\b|formalizaram|firmaram", it, re.I) and not re.search(r"deliber", it, re.I):
            n -= 4
        if re.search(r"boa-f[ée]|probidade|dispuseram de tempo|n[ãa]o se faz necess|independe|dispensad[ao] a (aprova|realiza)", it, re.I):
            n -= 6
        if n > nota:
            melhor, nota = it, n
    if not melhor:
        return ""
    s = re.sub(r"[“\"][^”\"]{40,}[”\"]", "o documento", _enxugar(melhor))
    s = re.sub(r"^\s*CONSIDERANDO\s+QUE\s*:?\s*", "", s, flags=re.I)
    s = re.sub(r"\b(em|na|no)\s+(sede de\s+)?(Assembleia|AGT|AGE)\b[^,;]{0,140}?(\d{4}|CRI|Investidores)\s*,\s*|\bpor unanimidade\s*(de votos)?\s*:?\s*",
               "", s, flags=re.I)
    m = re.search(r"(deliberou|deliberaram|aprovou|aprovaram|foi aprovad[oa]|foram aprovad[oa]s)\s*(,|:)?\s*(entre outras mat[ée]rias,?\s*)?"
                  r"(pela|pelo|por|a|o|as|os)?\s*(.{15,})", s, re.I)
    if m:
        return _frase(m.group(5), 330)
    m = re.search(r"\b(para|de forma a|a fim de|com o (?:objetivo|intuito|prop[óo]sito) de|visando)\s*:?\s+(.{12,})", s, re.I)
    if m:
        return _frase(m.group(2), 330)
    m = re.search(r"(aditar|alterar|ajustar|corrigir|retificar)\b(.{12,})", s, re.I)
    return _frase(m.group(1) + m.group(2), 330) if m else _frase(re.sub(r"^(QUE|que)\s*:?\s*", "", s), 300)


def motivo(cons: str) -> str:
    m = _motivo(cons)
    m = re.sub(r"^(o|a) (presente|este|esta) \w+ (tem|possui) (por|como) (objeto|objetivo)\s*", "", m, flags=re.I)
    if _GENERICO.match(m.strip()) or re.match(r"^(aditar|consolidar|alterar) o (termo|documento)\b[^;]{0,90}$", m.strip(), re.I):
        m = ""
    if not m:
        hist = [i for i in _itens_cons(cons) if not re.search(r"\bcelebraram\b|formalizaram", i, re.I)]
        h = " ".join(hist)
        for rx, txt in ((r"bookbuilding", "Reflete o resultado do bookbuilding"),
                        (r"exig[êe]ncias?[^.;]{0,40}B3|solicita[çc][õo]es?[^.;]{0,30}B3", "Atende exigências da B3"),
                        (r"erro (formal|material)", "Corrige erro formal"),
                        (r"novos (direitos )?cr[ée]ditos", "Inclui novos créditos no lastro"),
                        (r"repactua[çc]", "Formaliza repactuação")):
            if re.search(rx, h, re.I):
                return txt
    return m


def aprovacao(cons: str, op: str) -> str:
    alvo = cons + " " + op[:6000]
    if re.search(r"sem a necessidade de (pr[ée]via )?(aprova[çc][ãa]o|realiza[çc][ãa]o|delibera[çc][ãa]o)[^.;]{0,30}assembleia",
                 alvo, re.I) and re.search(r"n[ãa]o houve (subscri|integraliza)|ainda n[ãa]o", alvo, re.I):
        return "sem assembleia (antes da integralização)"
    if re.search(r"n[ãa]o se faz necess[áa]ri[oa][^.;]{0,40}assembleia|ainda n[ãa]o foram (subscritos|integralizados)|"
                 r"dispensad[ao] a (aprova[çc][ãa]o|realiza[çc][ãa]o|delibera)", alvo, re.I):
        return "sem assembleia (antes da integralização)"
    m = re.search(r"independe[mr]?\s+de\s+(pr[ée]via\s+)?(aprova[çc][ãa]o|delibera[çc][ãa]o|anu[êe]ncia|assembleia)", alvo, re.I)
    if m:
        return "sem assembleia"
    datas = []
    for m in re.finditer(r"assembleia[^.;]{0,160}?(realizada|ocorrida|instalada)\s+em\s+(" + _DATA + r"|\d{2}/\d{2}/\d{4})", alvo, re.I):
        datas.append(_data_br(m.group(2)))
    for m in re.finditer(r"(em|no dia)\s+(" + _DATA + r"),?\s+(foi realizada|realizou-se|os titulares)[^.;]{0,60}assembleia", alvo, re.I):
        datas.append(_data_br(m.group(2)))
    for m in re.finditer(r"\b(AGT|AGE|AGCRI|Assembleia)\b[^.;]{0,30}\b(de|em)\s+(\d{2}/\d{2}/\d{4})", alvo):
        datas.append(_data_br(m.group(3)))
    datas = [d for d in datas if d]
    if datas:
        ult = max(datas, key=lambda d: d[6:] + d[3:5] + d[:2])
        return f"aprovado em assembleia de {ult}"
    if re.search(r"(deliberad|aprovad)[oa]s?\s+(em|pel[oa]s?)\s+(assembleia|titulares|investidores)|"
                 r"assembleia[^.;]{0,100}(deliberou|aprovou)", alvo, re.I):
        return "aprovado em assembleia"
    return ""


_ITEM = re.compile(r"(?<![\d.,/])(\d{1,2}\.\d{1,2}(?:\.\d{1,2})*)\.?\s+(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ(“\"])")
_OPER = re.compile(r"(Partes|Emissora|Securitizadora|Agente Fiduci[áa]rio|Titulares|resolve[mn]?|decide[mn]?|acorda[mr]?|"
                   r"fica[mr]?|desejam|celebram|conv[êe]m|por meio d[oe]ste)\b[^.“]{0,90}?\b(" + _VERBO + r")\w*", re.I)
_TITULO_OPER = re.compile(r"^(Altera[çc]|Substitui[çc]|Inclus|Exclus|Retifica[çc]|Corre[çc]|Atualiza[çc]|Ajuste|Prorroga[çc]|Aditamento d)", re.I)


def _valores(s: str, temas_item: list[str]) -> list[str]:
    v = []
    rxs = []
    if "remuneração" in temas_item:
        rxs += [r"(IPCA|IGP-?M|CDI|Taxa DI)[^.;:]{0,25}?(\+|acrescid[oa] de (uma )?(sobretaxa|spread)( de)?)\s*\d+[,.]\d+\s*%(\s*a\.?\s?a\.?| ao ano)?",
                r"\d+[,.]?\d*\s*%\s*(\(.*?\)\s*)?(da|do)\s+(varia[çc][ãa]o acumulada d[ao]s?\s+)?(Taxa DI|CDI|taxas? DI)"]
    if "vencimento e prazo" in temas_item:
        rxs += [r"(vencimento|vencer[áa])[^.;]{0,40}?(" + _DATA + ")"]
    if {"índices e covenants", "garantias"} & set(temas_item):
        rxs += [r"\d{2,3}([,.]\d+)?\s*%(?=[^.;]{0,60}(garantia|saldo devedor|cobertura|LTV))"]
    if {"valor e quantidade", "fundos e despesas"} & set(temas_item):
        rxs += [r"R\$\s?\d{1,3}(\.\d{3})+(,\d{2})?"]
    for rx in rxs:
        for m in re.finditer(rx, s, re.I):
            x = _enxugar(m.group(0)).strip()
            if re.match(r"(vencimento|vencer)", x, re.I):
                x = "vencimento " + _data_br(x)
            if x and x not in v:
                v.append(x)
            if len(v) >= 3:
                return v
    return v


def _alvo(lead: str) -> str:
    m = re.search(r"\b((?:" + _VERBO + r")\w*)\b(.*)", lead, re.I)
    if not m:
        return ""
    verbo, resto = m.group(1).lower(), m.group(2)
    resto = re.split(r",?\s*(?:que|a qual|o qual|as quais|os quais|cuja|cujas)\s+(?:passa|vigora|ter[áa]|deve)|"
                     r"\s+(?:passa(?:r[áa]|m|rão)?|vigorar[áa]|vigor(?:ar)?ão)\s+a\s+|\s+de forma a\s+|\s+a fim de\s+|"
                     r",?\s+conforme (?:abaixo|segue|redação|disposto abaixo)|:\s|\s+com a seguinte|\s+nos seguintes termos|"
                     r"\s+na forma (?:abaixo|prevista abaixo)|\s+para que\s+|\s+de modo (?:a|que)\s+", resto, maxsplit=1, flags=re.I)[0] \
        if not re.search(r"seguintes?\s+(termos|defini[çc][õo]es|cl[áa]usulas|itens|altera[çc][õo]es|dispositivos|express[õo]es)(\s+\w+)?\s*:", resto[:140], re.I) else resto
    resto = re.sub(r"^(?:,\s*)?(?:adicionalmente|ainda|tamb[ée]m|integralmente|por fim|de comum acordo)\s*,?\s*", "", resto.strip(), flags=re.I)
    if re.search(r"seguintes?(\s+\w+){0,2}\s*$", resto.split(":")[0]) and ":" in lead:
        apos = re.split(r":\s*", m.group(2), maxsplit=1)[-1]
        nomes = re.findall(r"[“\"]([^”\"]{3,60})[”\"]", re.split(r",?\s*(?:de modo|que passa|as quais|os quais|passar)", apos)[0][:400])
        if nomes:
            resto = resto.split(":")[0] + ": " + ", ".join(f"“{n}”" for n in nomes[:6])
    resto = re.split(r"\.\s+(?=[A-ZÁÉÍÓÚ])", resto, maxsplit=1)[0]
    resto = re.sub(r"\s+(?:do|no) (?:presente )?Termo de Securitiza[çc][ãa]o\b|\s+deste Termo\b", "", resto)
    resto = _enxugar(resto).strip(" ,;:.")
    if len(resto) < 4:
        return ""
    base = {"alter": "Altera", "ajust": "Ajusta", "inclu": "Inclui", "inser": "Inclui", "acrescent": "Inclui",
            "exclu": "Exclui", "suprim": "Exclui", "substitu": "Substitui", "retific": "Retifica", "corrig": "Corrige",
            "atualiz": "Atualiza", "prorrog": "Prorroga", "reflet": "Reflete", "modific": "Altera", "refaz": "Refaz",
            "consolid": "Consolida"}
    v = next((b for k, b in base.items() if verbo.startswith(k)), verbo.capitalize())
    return f"{v} {_frase(resto, 210)[:1].lower()}{_frase(resto, 210)[1:]}"


_PASSIVA = re.compile(r"^(?:Fica[mr]?\s+alterad[oa]s?\s+)?(A|O|As|Os|a|o|as|os)\s+((?:Cl[áa]usula|Anexo|ite[nm]s?|al[íi]nea|"
                      r"defini[çc][ãa]o|termo definido|Data|Fundo|Remunera|Valor|Taxa|Prazo|Raz[ãa]o|Quantidade|Cronograma)"
                      r"(?:[^.;:]|\.(?=\d)){0,140}?)\s+(passa[mr]?\s+a\s+(?:vigorar|ser|ter)|fica[mr]?\s+(?:alterad|substitu|exclu|inclu)\w*|"
                      r"(?:é|e|são|sao)\s+(?:substitu|alterad|exclu)\w*)\s*(.*)", re.I)


def alteracoes(op: str) -> list[dict]:
    partes = list(_ITEM.finditer(op))
    if not partes:
        partes = list(re.finditer(r"(?<=[.;:]\s)(?=[A-Z])", op))
    itens, vistos = [], set()
    for k, m in enumerate(partes):
        corpo = op[m.end(): partes[k + 1].start() if k + 1 < len(partes) else len(op)]
        cab = corpo[:320]
        titulo = ""
        mt = re.match(r"([A-ZÁÉÍÓÚÂÊÔÃÕÇ][^.:“]{3,70})\.\s+(?=[A-ZÁÉÍÓÚ(])", corpo)
        if mt and len(mt.group(1).split()) <= 9:
            titulo = mt.group(1).strip()
        mp = _PASSIVA.match(corpo[:400])
        if mp:
            novo = re.split(r"\s+com a seguinte|\s*:\s*|\.\s", mp.group(4), maxsplit=1)[0]
            novo = re.sub(r"^(de|para|pel[oa]s?)\s+", "", novo.strip(" .,;"))
            verbo = "Substitui" if re.search(r"substitu", mp.group(3), re.I) else (
                "Exclui" if re.search(r"exclu", mp.group(3), re.I) else "Altera")
            alvo = f"{verbo} {mp.group(1).lower()} {_frase(_enxugar(mp.group(2)), 150)}"
            if verbo != "Altera":
                novo = ""
            alvo = re.sub(r"\s+do (?:presente )?Termo de Securitiza[çc][ãa]o\b|\s+do Termo\b", "", alvo)
            tem = temas(alvo) or temas(corpo[:600])
            vals = ([_frase(novo, 90)] if novo and len(novo) < 120 and not re.search(r"seguinte|abaixo", novo, re.I)
                    else _valores(corpo[:2500], tem))
            chave = re.sub(r"\W+", "", alvo.lower())[:60]
            if chave not in vistos:
                vistos.add(chave)
                itens.append({"texto": alvo, "temas": tem, "valores": vals})
            continue
        mo = _OPER.search(cab)
        if not mo and not (titulo and _TITULO_OPER.search(titulo)):
            continue
        lead = cab[mo.start():] if mo else cab[len(titulo) + 1:]
        alvo = _alvo(lead) or (titulo if titulo else "")
        mt2 = re.search(r"[“\"]\s*(\d{1,2}(?:\.\d{1,2})+)\.?\s*([A-ZÁÉÍÓÚÂÊÔÃÕÇ][^.:“”]{3,60}?)[.:]\s", corpo[len(lead[:1]) and 0:1800])
        if alvo and mt2 and re.search(r"cl[áa]usula", alvo, re.I) and len(mt2.group(2).split()) <= 8 and mt2.group(2).lower() not in alvo.lower():
            alvo += f" ({mt2.group(2).strip()})"
        if not alvo or re.search(r"termos? (aqui |ora )?(iniciados|utilizados)|letras mai[úu]sculas|ser[áa] registrad|ser[áa] custodiad", alvo, re.I):
            continue
        chave = re.sub(r"\W+", "", alvo.lower())[:60]
        if chave in vistos:
            continue
        vistos.add(chave)
        tem = temas(alvo + " " + titulo) or temas(corpo[:600])
        itens.append({"texto": alvo, "temas": tem, "valores": _valores(corpo[:2500], tem)})
        if len(itens) >= 8:
            break
    return itens


def temas(texto: str) -> list[str]:
    return [n for n, rx in TEMAS if re.search(rx, texto or "", re.I)]


def resumir(texto: str) -> dict:
    t = limpar(texto)
    vazio = {"ordinal": "", "aprovacao": "", "motivo": "", "alteracoes": "", "assuntos": "", "relevante": "0", "resumo": ""}
    if len(t) < 300:
        return {**vazio, "resumo": "PDF sem texto legível"}
    cons, op = secoes(t)
    alts = alteracoes(op)
    mot = motivo(cons)
    if not mot and alts:
        mot = ""
    apr = aprovacao(cons, op)
    tem_alts = [x for a in alts for x in a["temas"]]
    tem = list(dict.fromkeys(temas(mot) + tem_alts)) or temas(op[:3000])
    formal = re.search(r"erro (formal|material)|exig[êe]ncias? (formulad|da B3|da CVM|da ANBIMA)|solicita[çc][ãa]o da B3|lapso",
                       mot + " " + " ".join(a["texto"] for a in alts), re.I) and not re.search(
                       r"assembleia de \d", apr)
    eco = [x for x in tem if x in ECONOMICOS]
    rel = "1" if eco and not formal else "0"
    linhas = []
    for a in alts:
        linhas.append(a["texto"] + (" → " + "; ".join(a["valores"]) if a["valores"] else ""))
    ordem = sorted(tem, key=lambda x: (x not in ECONOMICOS, [n for n, _ in TEMAS].index(x)))
    return {"ordinal": ordinal(t), "aprovacao": apr, "motivo": mot, "alteracoes": "\n".join(linhas),
            "assuntos": "; ".join(ordem[:5]), "relevante": rel,
            "resumo": mot or (linhas[0] if linhas else "")}
