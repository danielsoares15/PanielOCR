#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""app_pages/painel.py -- dashboard financeiro e operacional."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

import db
from ui import brl, data_br

resumo = db.resumo_financeiro()

st.caption(
    f"Acervo: `{db.ACERVO_ROOT.name}`  ·  dados atualizados de cliente e cobrança"
)

met = [
    ("Clientes ativos", str(resumo["total_clientes"]), None),
    ("Em dia", str(resumo["em_dia"]), None),
    ("Inadimplentes", str(resumo["inadimplentes"]),
     -resumo["inadimplentes"] if resumo["inadimplentes"] else 0),
    ("Valor em aberto", brl(resumo["valor_aberto"]), None),
    ("Recebido no mês", brl(resumo["recebido_mes"]), None),
    ("Inadimplência", f"{resumo['inadimplencia_pct']:.1f}%",
     None),
]
with st.container(horizontal=True):
    for label, valor, delta in met:
        st.metric(label, valor, delta, border=True)

st.write("")

col1, col2 = st.columns([1, 1.4], gap="large")

with col1:
    with st.container(border=True):
        st.subheader("Parcelas por situação")
        situ = db.parcelas_por_situacao()
        df_situ = pd.DataFrame(
            {"Situação": list(situ.keys()), "Quantidade": list(situ.values())}
        )
        st.bar_chart(df_situ, x="Situação", y="Quantidade", alt="Parcelas por situação")
        st.markdown(
            f"- Pagas: **{situ['Paga']}**  ·  Em dia: **{situ['Em dia']}**  ·  "
            f"Atrasadas: **{situ['Atrasada']}**"
        )

with col2:
    with st.container(border=True):
        st.subheader("Próximos vencimentos (30 dias)")
        prox = db.proximos_vencimentos(30)
        if prox:
            df = pd.DataFrame([{
                "Cliente": p["cliente_nome"],
                "Competência": p["competencia"],
                "Vencimento": data_br(p["vencimento"]),
                "Valor": p["valor"],
            } for p in prox])
            st.dataframe(
                df,
                hide_index=True,
                width="stretch",
                alt="Próximos vencimentos",
                column_config={"Valor": st.column_config.NumberColumn(format="R$ %.2f")},
            )
        else:
            st.info("Nenhum vencimento nos próximos 30 dias.", icon=":material/event_available:")

st.write("")

with st.container(border=True):
    st.subheader("Cobrança urgente — parcelas atrasadas")
    atrasadas = db.list_parcelas(filtro="atrasada")
    if atrasadas:
        df = pd.DataFrame([{
            "Cliente": a["cliente_nome"],
            "Pasta": a["cliente_pasta"],
            "Competência": a["competencia"],
            "Vencimento": data_br(a["vencimento"]),
            "Valor": a["valor"],
        } for a in atrasadas])
        st.dataframe(
            df,
            hide_index=True,
            width="stretch",
            alt="Parcelas atrasadas",
            column_config={"Valor": st.column_config.NumberColumn(format="R$ %.2f")},
        )
        st.markdown(f"**Total atrasado: {brl(resumo['valor_atrasado'])}**")
    else:
        st.success("Nenhuma parcela atrasada.", icon=":material/check_circle:")

with st.container(border=True):
    st.subheader("Completude documental dos dossiês")
    clientes = db.list_clientes()
    completos = sum(1 for c in clientes if c["docs"]["score"] >= 1.0)
    pendentes = [c for c in clientes if c["docs"]["score"] < 1.0]
    c1, c2 = st.columns([1, 2])
    with c1:
        st.metric("Dossiês completos", f"{completos}/{len(clientes)}", border=True)
    with c2:
        if pendentes:
            with st.expander(f"Ver {len(pendentes)} dossiês com pendência", icon=":material/folder_off:"):
                df = pd.DataFrame([{
                    "Cliente": c["nome"],
                    "Pasta": c["pasta"],
                    "Documentos": f"{c['docs']['presentes']}/{c['docs']['total']}",
                } for c in pendentes])
                st.dataframe(df, hide_index=True, width="stretch",
                             alt="Dossiês com pendência")
        else:
            st.success("Todos os dossiês estão completos.", icon=":material/check_circle:")
