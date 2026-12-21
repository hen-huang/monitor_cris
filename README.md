# Monitor de CRIs

Painel que acompanha Certificados de Recebíveis Imobiliários (CRIs) a partir do **código IF (CETIP)**.

## De onde vêm os dados

Para cada CRI o caminho é sempre o mesmo:

1. **Código IF (CETIP)**, que vem da planilha `config/cris.xlsx`.
2. **Clube FII** (`clubefii.com.br/cri/<IF>`): a página pública do CRI dá o **ISIN** e o número da emissão.
3. **Fundos.NET (B3)**, modo certificados: o ISIN leva ao certificado, e dele saem:
   - os documentos: avisos aos investidores, fatos relevantes, assembleias especiais, termo de securitização e aditamentos;
   - o **informe mensal de CRI** em formato estruturado (XML), com dados por série e da emissão:
     - por série: saldo, PU, juros e amortização pagos no mês, situação (adimplente/inadimplente), rating e subordinação;
     - da emissão: créditos vencidos por prazo, provisão e caixa.

O Fundos.NET mostra no nome do certificado só o ISIN da primeira série. As outras séries da mesma emissão são achadas pelo número da emissão e confirmadas no informe mensal.

Se a coluna ISIN da planilha estiver preenchida, o passo do Clube FII é pulado.

Regras do passo do Clube FII (as mesmas do script de coleta de ISIN):
- os códigos são limpos (espaços, minúsculas) e os repetidos saem;
- há uma pausa de 1,5 s entre páginas, para não sobrecarregar o site;
- o ISIN só vale se o dígito verificador conferir (ISO 6166);
- página que não existe (HTTP 404) ou sem ISIN vira aviso no painel.

Um código que não foi achado só é procurado de novo depois de 20 horas (ou na revisão completa de segunda), a não
ser que você preencha o ISIN dele na planilha: aí o caminho é refeito na rodada seguinte.

## Atualização

- A **coleta automática** roda pelo GitHub Actions (`.github/workflows/coleta.yml`) e guarda tudo em `data/`:
  - nos dias úteis, às 6h e de 2 em 2 horas das 16h30 às 0h30;
  - logo depois de uma mudança na carteira.
- **Com o painel aberto**, ele busca novidades no Fundos.NET a cada 30 minutos, e também no botão *Buscar novidades agora*.
- O histórico guardado é de **6 meses**.

## Incluir ou tirar CRIs

1. Edite `config/cris.xlsx`, aba **CRIs**. Colunas:
   - Código IF (obrigatório);
   - ISIN (opcional);
   - Apelido (opcional);
   - Observação (opcional).
2. Envie para a pasta `config/` do repositório (*Add file → Upload files → Commit changes*).
3. A coleta roda sozinha em seguida.

## Abas do painel

- **Hoje:** alertas e documentos das últimas 72 h.
- **Carteira:** último informe mensal de cada CRI.
- **Pagamentos:** juros e amortização por mês.
- **Crédito e subordinação:** vencidos, subordinação e cobertura, com histórico.
- **Documentos.**
- **Assembleias:** com a ordem do dia.
- **Avisos e fatos:** assunto identificado no texto do PDF.
- **Consultar um CRI:** qualquer código IF, na hora.
- **Carteira e fontes.**
- **Baixar dados:** Excel e CSV.

## Rodar localmente

```bash
pip install -r requirements-dev.txt
python coleta.py            # coleta (--completo revê os 6 meses)
streamlit run app.py        # painel
python -m pytest -q tests   # testes com Clube FII e Fundos.NET simulados
```
