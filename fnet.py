"""Cliente do Fundos.NET (B3), a única fonte do monitor.

Três chamadas públicas, as mesmas da tela "Gerenciador de documentos" do site:
  * pesquisarGerenciadorDocumentosDados  lista de documentos (JSON), filtrável por CNPJ, categoria, tipo e datas
  * downloadDocumento?id=                 o arquivo (XML nos documentos estruturados, PDF nos demais)
  * exibirDocumento?id=&cvm=true          a versão de tela (HTML nos estruturados), usada como reserva na coleta
  * visualizarDocumento?id=&cvm=true      a página pública de visualização: é o link que o painel mostra

Reservas: cada chamada tenta de novo com espera crescente; o conteúdo de um documento estruturado
vem do XML e, se falhar, do HTML de tela; o PDF vem do download e, se falhar, da tela.
"""
from __future__ import annotations

import base64
import logging
import time
from datetime import date, datetime

import requests

BASE = "https://fnet.bmfbovespa.com.br/fnet/publico/"
PAGINA_INICIAL = BASE + "abrirGerenciadorDocumentosCVM"
TIMEOUT = (10, 40)            # (conectar, ler) em segundos
POR_PAGINA = 200

# Códigos do próprio Fundos.NET (listarTodasCategoriaPorTipoFundo / listarTodosTiposPorCategoriaETipoFundo, tipo de fundo 1 = FII)
CAT_FATO_RELEVANTE = 1
CAT_ASSEMBLEIA = 2
CAT_COMUNICADO = 3
CAT_AVISO = 4
CAT_INFORMES = 6
CAT_RELATORIOS = 7
CAT_AVISO_ESTRUTURADO = 14
TIPO_RENDIMENTOS = 41          # Aviso aos Cotistas - Estruturado / Rendimentos e Amortizações
TIPO_RELATORIO_GERENCIAL = 9   # Relatórios / Relatório Gerencial
TIPO_INFORME_MENSAL = 40       # Informes Periódicos / Informe Mensal Estruturado

log = logging.getLogger("fnet")


class FnetErro(Exception):
    """O Fundos.NET não respondeu como esperado depois de todas as tentativas."""


def link(doc_id) -> str:
    """Endereço público para abrir o documento no navegador: a página de visualização do Fundos.NET (abas
    Visualização / Protocolo / Informações Adicionais; mostra a tela dos estruturados e o PDF dos demais).
    Não usar exibirDocumento aqui: aberto direto, sem a sessão da página, ele cai no login (login?expired)."""
    return f"{BASE}visualizarDocumento?id={int(doc_id)}&cvm=true"


def data_br(d) -> str:
    if isinstance(d, (date, datetime)):
        return d.strftime("%d/%m/%Y")
    return str(d)


def so_digitos(cnpj: str) -> str:
    return "".join(c for c in str(cnpj) if c.isdigit())


class Cliente:
    def __init__(self, sessao: requests.Session | None = None, tentativas: int = 3, espera: float = 2.0,
                 timeout=TIMEOUT):
        self.s = sessao or requests.Session()
        self.s.headers.update({
            "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/131.0 Safari/537.36"),
            "Accept-Language": "pt-BR,pt;q=0.9",
        })
        self.tentativas, self.espera, self.timeout = tentativas, espera, timeout
        self._aberto = False
        self.chamadas = 0

    # ------------------------------------------------------------------ base
    def _abrir(self):
        """Visita a página do gerenciador uma vez para receber os cookies da sessão (o site às vezes exige)."""
        if self._aberto:
            return
        self._aberto = True
        try:
            self.s.get(PAGINA_INICIAL, timeout=self.timeout)
        except requests.RequestException as e:  # não é fatal: a lista costuma responder sem cookie
            log.info("página inicial do Fundos.NET falhou: %s", e)

    def _get(self, caminho: str, params=None, aceitar=None) -> requests.Response:
        self._abrir()
        ultimo = None
        for n in range(self.tentativas):
            try:
                self.chamadas += 1
                r = self.s.get(BASE + caminho, params=params, timeout=self.timeout)
                if r.status_code == 200 and (aceitar is None or aceitar(r)):
                    return r
                ultimo = f"HTTP {r.status_code}"
                if r.status_code in (400, 404):
                    break
            except requests.RequestException as e:
                ultimo = f"{type(e).__name__}: {e}"
            if n + 1 < self.tentativas:
                time.sleep(self.espera * (n + 1))
        raise FnetErro(f"{caminho}: {ultimo}")

    # ------------------------------------------------------------------ lista
    def listar(self, cnpj: str | None = None, categoria: int = 0, tipo: int = 0, inicio=None, fim=None,
               desde_entrega: datetime | None = None, max_paginas: int = 40) -> list[dict]:
        """Documentos de FII mais recentes primeiro. `desde_entrega` para a paginação ao passar dessa data."""
        base = {"d": 1, "l": POR_PAGINA, "o[0][dataEntrega]": "desc", "tipoFundo": 1}
        if cnpj:
            base["cnpjFundo"] = so_digitos(cnpj)
        if categoria:
            base["idCategoriaDocumento"] = categoria
        if tipo:
            base["idTipoDocumento"] = tipo
        if inicio:
            base["dataInicial"] = data_br(inicio)
        if fim:
            base["dataFinal"] = data_br(fim)
        docs: list[dict] = []
        for p in range(max_paginas):
            params = dict(base, s=p * POR_PAGINA)
            r = self._get("pesquisarGerenciadorDocumentosDados", params,
                          aceitar=lambda r: r.text.lstrip().startswith("{"))
            j = r.json()
            lote = j.get("data") or []
            docs.extend(lote)
            if len(lote) < POR_PAGINA or len(docs) >= int(j.get("recordsTotal") or 0):
                break
            if desde_entrega is not None:
                ult = entrega(lote[-1])
                if ult is not None and ult < desde_entrega:
                    break
        return docs

    # -------------------------------------------------------- certificados
    def buscar_certificado(self, termo: str, max_paginas: int = 1) -> list[dict]:
        """Busca na lista de certificados (CRI/CRA) do Fundos.NET (o termo é procurado dentro do nome, e aceita
        frases como "FORTE CAP CRI Emissão:1 "); o ISIN da 1ª série vem no fim do nome.
        Devolve [{"id": 27375, "text": "VERTCIASEC CRI Emissão:177 Série(s):1 (+3) ... BRVERTCRIEC4"}]."""
        res: list[dict] = []
        for pag in range(1, max_paginas + 1):
            r = self._get("listarFundos", {"term": termo, "page": pag, "idTipoFundo": 0, "idAdm": 0,
                                           "paraCerts": "true"}, aceitar=lambda r: r.text.lstrip().startswith("{"))
            j = r.json()
            res.extend(j.get("results") or [])
            if not j.get("more") or not j.get("results"):
                break
        return res

    def listar_certificado(self, id_cert: int | None = None, categoria: int = 0, desde_entrega: datetime | None = None,
                           max_paginas: int = 20) -> list[dict]:
        """Documentos de um certificado (CRI/CRA) pelo id do Fundos.NET, mais recentes primeiro.
        Sem id: os últimos documentos de todos os certificados (para a conferência rápida)."""
        base = {"d": 1, "l": POR_PAGINA, "o[0][dataEntrega]": "desc", "paginaCertificados": "true"}
        if id_cert:
            base["idFundo"] = int(id_cert)
        if categoria:
            base["idCategoriaDocumento"] = categoria
        docs: list[dict] = []
        for p in range(max_paginas):
            r = self._get("pesquisarGerenciadorDocumentosDados", dict(base, s=p * POR_PAGINA),
                          aceitar=lambda r: r.text.lstrip().startswith("{"))
            j = r.json()
            lote = j.get("data") or []
            docs.extend(lote)
            if len(lote) < POR_PAGINA or len(docs) >= int(j.get("recordsTotal") or 0):
                break
            if desde_entrega is not None:
                ult = entrega(lote[-1])
                if ult is not None and ult < desde_entrega:
                    break
        return docs

    # ------------------------------------------------------------- conteúdo
    def xml(self, doc_id) -> str:
        """XML de um documento estruturado (rendimentos, informes)."""
        r = self._get("downloadDocumento", {"id": int(doc_id)})
        texto = r.content.decode("utf-8-sig", errors="replace").strip().lstrip("\ufeff").strip()   # alguns têm BOM
        if not texto.startswith("<"):
            try:  # algumas versões do site devolvem o arquivo em base64 entre aspas
                texto = base64.b64decode(texto.strip('"')).decode("utf-8-sig", errors="replace").strip().lstrip("\ufeff")
            except Exception:
                pass
        if not texto.startswith("<"):
            raise FnetErro(f"documento {doc_id}: o download não é XML")
        return texto

    def html(self, doc_id) -> str:
        """Versão de tela (HTML) de um documento estruturado: reserva do XML."""
        r = self._get("exibirDocumento", {"id": int(doc_id), "cvm": "true"})
        return r.content.decode(r.encoding or "utf-8", errors="replace")

    def pdf(self, doc_id) -> bytes:
        """PDF de um documento (editais, atas, relatórios). Tenta o download e depois a tela."""
        erros = []
        for caminho, params in (("downloadDocumento", {"id": int(doc_id)}),
                                ("exibirDocumento", {"id": int(doc_id), "cvm": "true"})):
            try:
                r = self._get(caminho, params)
                corpo = r.content
                if corpo[:5] != b"%PDF-":
                    try:
                        bruto = base64.b64decode(corpo.strip(b'"'), validate=False)
                        if bruto[:5] == b"%PDF-":
                            corpo = bruto
                    except Exception:
                        pass
                if corpo[:5] == b"%PDF-":
                    return corpo
                erros.append(f"{caminho}: não é PDF")
            except FnetErro as e:
                erros.append(str(e))
        raise FnetErro(f"documento {doc_id}: " + "; ".join(erros))


def entrega(doc: dict) -> datetime | None:
    """Data/hora de entrega de um item da lista (dd/mm/aaaa hh:mm)."""
    v = (doc or {}).get("dataEntrega") or ""
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
        try:
            return datetime.strptime(v.strip(), fmt)
        except ValueError:
            continue
    return None
