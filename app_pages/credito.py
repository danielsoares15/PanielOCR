#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""app_pages/credito.py -- análise de crédito para novos clientes."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

import credito as cred
import db
from ui import brl

st.caption(
    "Modelo transparente: capacidade (45) + documentação (25) + "
    "estabilidade (15) + histórico de pagamento (15)."
)

clientes = db.list_clientes()
opcoes_pasta = ["— novo cliente (sem dossiê) —"] + [
    f"{c['pasta']} · {c['nome']}" for c in clientes]
mapa_pasta = {f"{c['pasta']} · {c['nome']}": c for c in clientes}

with st.form("form_credito", border=True):
    st.subheader("Dados do proponente", anchor=False)
    col1, col2, col3 = st.columns(3)
    with col1:
        nome = st.text_input("Nome", placeholder="Nome completo")
        cpf = st.text_input("CPF", placeholder="000.000.000-00")
    with col2:
        telefone = st.text_input("Telefone", placeholder="(00) 00000-0000")
        vincular = st.selectbox("Vincular a dossiê existente", opcoes_pasta)
    with col3:
        renda = st.number_input("Renda mensal (R$)", min_value=0.0, step=100.0, value=0.0)
        tempo = st.number_input("Tempo de renda/emprego (meses)", min_value=0,
                                max_value=600, value=0, step=1)

    st.subheader("Operação pretendida", anchor=False)
    o1, o2, o3 = st.columns(3)
    with o1:
        valor = st.number_input("Valor solicitado (R$)", min_value=0.0, step=500.0,
                                value=0.0)
    with o2:
        parcela = st.number_input("Parcela estimada (R$)", min_value=0.0, step=50.0,
                                  value=0.0)
    with o3:
        outros = st.number_input("Outros compromissos mensais (R$)", min_value=0.0,
                                 step=50.0, value=0.0)

    st.subheader("Documentação", anchor=False)
    st.caption("Marque os grupos presentes. Ao vincular um dossiê, a completude "
               "real da pasta prevalece.")
    g1, g2, g3 = st.columns(3)
    with g1:
        tem_id = st.checkbox("Identidade (RG/CNH)", value=True)
        tem_cpf = st.checkbox("CPF", value=True)
    with g2:
        tem_res = st.checkbox("Comprovante de residência", value=True)
        tem_renda = st.checkbox("Renda (contracheque/extrato)", value=True)
    with g3:
        tem_foto = st.checkbox("Foto/selfie", value=True)
        tem_contrato = st.checkbox("Contrato/proposta", value=True)

    enviado = st.form_submit_button("Analisar crédito", icon=":material/analytics:",
                                    type="primary")

if enviado:
    docs_manual = sum([tem_id, tem_cpf, tem_res, tem_renda, tem_foto, tem_contrato]) / 6.0
    docs_score = docs_manual
    historico = None
    if vincular in mapa_pasta:
        cli = mapa_pasta[vincular]
        docs_score = db.docs_score_of(cli["pasta"])
        historico = db.historico_pagamento(cli["id"])

    res = cred.avaliar(
        renda=renda, valor_solicitado=valor, parcela_estimada=parcela,
        outros_compromissos=outros, tempo_emprego_meses=int(tempo),
        docs_score=docs_score, historico=historico,
    )
    st.session_state["cred_res"] = res
    st.session_state["cred_payload"] = {
        "nome": nome, "cpf": cpf, "telefone": telefone, "renda": renda,
        "valor_solicitado": valor, "parcela_estimada": parcela,
        "outros_compromissos": outros, "tempo_emprego_meses": int(tempo),
        "docs_score": docs_score, "historico": historico,
    }

res = st.session_state.get("cred_res")
if res:
    st.divider()
    cor = {"APROVADO": "green", "REVISAR": "orange", "RECUSADO": "red"}[res.decisao]
    c1, c2, c3 = st.columns(3)
    with c1:
        st.metric("Score", f"{res.score}/100", border=True)
    with c2:
        st.markdown(f"**Decisão:** :{cor}[{res.decisao}]")
        st.progress(res.score / 100,
                    text=f"Comprometimento da renda: {res.comprometimento*100:.0f}%")
    with c3:
        st.metric("Limite sugerido", brl(res.limite_sugerido), border=True)

    with st.container(border=True):
        st.markdown("**Composição do score**")
        b1, b2, b3, b4 = st.columns(4)
        b1.metric("Capacidade", f"{res.pts_capacidade}/45")
        b2.metric("Documentação", f"{res.pts_docs}/25")
        b3.metric("Estabilidade", f"{res.pts_estabilidade}/15")
        b4.metric("Histórico", f"{res.pts_historico}/15")
        st.info(res.motivo, icon=":material/fact_check:")

    if "APROVADO" in res.decisao:
        st.success("Crédito aprovado pelo modelo.", icon=":material/verified:")
    elif "REVISAR" in res.decisao:
        st.warning("Enviar para análise manual.", icon=":material/pending_actions:")
    else:
        st.error("Crédito recusado pelo modelo.", icon=":material/block:")

    if st.button("Salvar análise no histórico", icon=":material/save:",
                 type="primary"):
        p = st.session_state["cred_payload"]
        db.add_analise(**p, score=res.score, decisao=res.decisao, motivo=res.motivo)
        st.success("Análise salva.")
        st.rerun()

st.divider()
with st.container(border=True):
    st.subheader("Histórico de análises", anchor=False)
    hist = db.list_analises(100)
    if hist:
        df = pd.DataFrame([{
            "Data": h["criado_em"],
            "Nome": h["nome"] or "",
            "CPF": h["cpf"] or "",
            "Renda": h["renda"],
            "Solicitado": h["valor_solicitado"],
            "Score": h["score"],
            "Decisão": h["decisao"],
            "Motivo": h["motivo"],
        } for h in hist])
        st.dataframe(
            df, hide_index=True, width="stretch", alt="Histórico de análises",
            column_config={
                "Renda": st.column_config.NumberColumn(format="R$ %.2f"),
                "Solicitado": st.column_config.NumberColumn(format="R$ %.2f"),
            },
        )
    else:
        st.caption("Nenhuma análise registrada ainda.")
