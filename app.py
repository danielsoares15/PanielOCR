#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
app.py -- ponto de entrada do Painel de Gestao de Clientes.

Executar:
    streamlit run app.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import streamlit as st

import db

st.set_page_config(
    page_title="Gestão de Clientes e Pagamentos",
    page_icon=":material/account_balance:",
    layout="wide",
)

db.init_db()

pages = [
    st.Page("app_pages/painel.py", title="Painel", icon=":material/dashboard:", default=True),
    st.Page("app_pages/clientes.py", title="Clientes", icon=":material/groups:"),
    st.Page("app_pages/pagamentos.py", title="Pagamentos", icon=":material/payments:"),
    st.Page("app_pages/credito.py", title="Análise de crédito", icon=":material/request_quote:"),
]

page = st.navigation(pages, position="top")

st.title(page.title, icon=page.icon)
page.run()
