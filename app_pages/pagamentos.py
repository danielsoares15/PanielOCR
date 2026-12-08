#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""app_pages/pagamentos.py -- controle global de parcelas e baixas."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import datetime as dt

import pandas as pd
import streamlit as st

import db
from ui import brl, data_br

resumo = db.resumo_financeiro()
with st.container(horizontal=True):
    st.metric("Em aberto", brl(resumo["valor_aberto"]), border=True)
    st.metric("Atrasado", brl(resumo["valor_atrasado"]), border=True)
    st.metric("Recebido no mês", brl(resumo["recebido_mes"]), border=True)
    st.metric("Parcelas atrasadas", str(resumo["n_atrasadas"]), border=True)

st.write("")
c1, c2, c3 = st.columns([1, 1, 2], vertical_alignment="bottom")
with c1:
    filtro_label = st.segmented_control(
        "Situação", ["todas", "em dia", "atrasada", "paga"], default="todas",
        label_visibility="collapsed")
with c2:
    mes = st.text_input("Competência (AAAA-MM)", placeholder="2024-03",
                        icon=":material/calendar_month:")
with c3:
    st.caption("A competência filtra pelo mês de vencimento.")

filtro = (filtro_label or "todas").replace(" ", "_")
parcelas = db.list_parcelas(
    filtro=filtro if filtro != "todas" else "todas",
    mes=mes.strip() or None,
)

if not parcelas:
    st.info("Nenhuma parcela para o filtro atual.", icon=":material/receipt_long:")
    st.stop()

df = pd.DataFrame([{
    "Cliente": p["cliente_nome"],
    "Pasta": p["cliente_pasta"],
    "Competência": p["competencia"],
    "Vencimento": data_br(p["vencimento"]),
    "Valor": p["valor"],
    "Situação": p["situacao"].capitalize(),
    "Pago em": data_br(p["pago_em"]),
} for p in parcelas])

st.dataframe(
    df, hide_index=True, width="stretch", alt="Parcelas",
    column_config={"Valor": st.column_config.NumberColumn(format="R$ %.2f")},
)

st.divider()

col_a, col_b = st.columns(2, gap="large")

with col_a:
    with st.container(border=True):
        st.subheader("Baixar pagamento")
        abertas = [p for p in parcelas if not p["pago_em"]]
        if abertas:
            rotulos = {
                f"{p['cliente_nome']} · comp {p['competencia']} · {brl(p['valor'])}": p["id"]
                for p in abertas}
            escolha = st.selectbox("Parcela em aberto", list(rotulos.keys()))
            quando = st.date_input("Data do pagamento", value=dt.date.today())
            if st.button("Registrar pagamento", icon=":material/check_circle:",
                         type="primary", width="stretch"):
                db.marcar_paga(rotulos[escolha], quando.isoformat())
                st.success("Pagamento registrado.")
                st.rerun()
        else:
            st.caption("Nenhuma parcela em aberto neste filtro.")

with col_b:
    with st.container(border=True):
        st.subheader("Reabrir / estornar")
        pagas = [p for p in parcelas if p["pago_em"]]
        if pagas:
            rot = {
                f"{p['cliente_nome']} · comp {p['competencia']} · pago {data_br(p['pago_em'])}": p["id"]
                for p in pagas}
            esc = st.selectbox("Parcela paga", list(rot.keys()))
            if st.button("Reabrir parcela", icon=":material/undo:", width="stretch"):
                db.reabrir_parcela(rot[esc])
                st.success("Parcela reaberta.")
                st.rerun()
        else:
            st.caption("Nenhuma parcela paga neste filtro.")
