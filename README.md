# Painel de Gestão de Clientes e Pagamentos

Interface para a credora/seguradora gerir os clientes do acervo, acompanhar
pagamentos (em dia / atrasado) e fazer análise de crédito de novos proponentes.

## Recursos

- **Painel** — KPIs (clientes ativos, em dia, inadimplentes, valor em aberto,
  recebido no mês, inadimplência), parcelas por situação, próximos vencimentos,
  cobrança urgente e completude documental dos dossiês.
- **Clientes** — busca por nome/CPF/pasta, edição de cadastro, inventário de
  documentos da pasta e gestão de parcelas por cliente (adicionar, gerar em lote,
  registrar pagamento).
- **Pagamentos** — visão global filtrável por situação e competência, baixa e
  estorno de parcelas.
- **Análise de crédito** — score transparente 0–100 (capacidade 45, documentação
  25, estabilidade 15, histórico 15), decisão e limite sugerido, além de
  histórico de análises.

Os clientes são importados automaticamente das pastas do acervo normalizado
(`../doc`). Documentos e histórico de pagamento existente alimentam o score
quando o proponente é vinculado a um dossiê.

## Requisitos

```bash
pip install -r requirements.txt
```

## Executar

```bash
cd painel
streamlit run app.py
```

Abre em `http://localhost:8501`.

## Estrutura

```
painel/
  app.py            # entrada + navegação
  db.py             # SQLite: clientes, parcelas, análises, inventário de docs
  credito.py        # motor de score
  ui.py             # formatação (moeda, datas)
  app_pages/        # Painel, Clientes, Pagamentos, Análise de crédito
  gestao.db         # banco (criado no primeiro run)
```

Variável de ambiente `ACERVO_ROOT` sobrescreve o caminho do acervo (default `../doc`).

## Aviso Legal (Disclaimer)

Este projeto é disponibilizado **exclusivamente para fins educacionais, de estudo e demonstração técnica**.

- **Dados pessoais e privacidade:** este repositório **não contém** dados reais de clientes, documentos ou bancos de dados preenchidos. Ao utilizar o sistema com documentos reais, o operador é integralmente responsável pela guarda, segurança e conformidade com a legislação aplicável (incluindo a LGPD — Lei nº 13.709/2018).
- **OCR e Análise de Crédito:** os dados extraídos automaticamente pelo OCR (`scraper.py`) e a pontuação gerada pelo motor de crédito (`credito.py`) são **meramente auxiliares** e sujeitos a falhas de leitura ou interpretação, **não substituindo** a conferência humana, auditoria documental ou decisão formal de crédito.
- **Isenção de responsabilidade:** os autores e mantenedores não se responsabilizam por perdas financeiras, decisões comerciais ou qualquer uso indevido decorrente da utilização deste software.
