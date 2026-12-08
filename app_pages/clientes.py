#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""app_pages/clientes.py -- lista de clientes, dossiê documental e pagamentos."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import datetime as dt

import pandas as pd
import streamlit as st

import db
from ui import brl, data_br

# ----------------------------- filtros ------------------------------------ #
c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
with c1:
    busca = st.text_input(
        "Buscar cliente", placeholder="nome, CPF ou número da pasta",
        icon=":material/search:",
    )
with c2:
    status = st.segmented_control(
        "Status", ["todos", "ativo", "quitado", "inativo"], default="todos",
        label_visibility="collapsed",
    )

clientes = db.list_clientes(search=busca, status=status or "todos")

st.caption(f"{len(clientes)} cliente(s) encontrado(s)")

if not clientes:
    st.info("Nenhum cliente para os filtros atuais.", icon=":material/person_off:")
    st.stop()

df = pd.DataFrame([{
    "Nome": c["nome"],
    "CPF": c["cpf"] or "",
    "Pasta": c["pasta"],
    "Status": c["status"],
    "Parcelas": c["n_parcelas"],
    "Atrasadas": c["n_atrasadas"],
    "Em aberto": c["valor_aberto"],
    "Docs": f"{c['docs']['presentes']}/{c['docs']['total']}",
} for c in clientes])

evento = st.dataframe(
    df,
    hide_index=True,
    width="stretch",
    alt="Lista de clientes",
    on_select="rerun",
    selection_mode="single-row",
    column_config={
        "Em aberto": st.column_config.NumberColumn(format="R$ %.2f"),
        "Atrasadas": st.column_config.NumberColumn(format="%d"),
    },
)

# ----------------------------- detalhe ------------------------------------ #
sel = evento.selection.rows if evento and evento.selection else []
if not sel:
    st.info("Selecione um cliente na lista para ver o dossiê e os pagamentos.",
            icon=":material/touch_app:")
    st.stop()

cliente = clientes[sel[0]]
cid = cliente["id"]
docs = cliente["docs"]

st.divider()
st.subheader(f"{cliente['nome']}", anchor=False)
st.caption(f"Pasta `{cliente['pasta']}` · status **{cliente['status']}**")

tab_dados, tab_docs, tab_pag = st.tabs(
    ["Dados cadastrais", "Documentos", "Pagamentos"]
)

with tab_dados:
    with st.form("form_cliente", border=True):
        col1, col2 = st.columns(2)
        with col1:
            nome = st.text_input("Nome", value=cliente["nome"] or "")
            cpf = st.text_input("CPF", value=cliente["cpf"] or "")
            telefone = st.text_input("Telefone", value=cliente["telefone"] or "")
        with col2:
            email = st.text_input("E-mail", value=cliente["email"] or "")
            renda = st.number_input(
                "Renda mensal (R$)", min_value=0.0, step=100.0,
                value=float(cliente["renda"] or 0.0))
            novo_status = st.selectbox(
                "Status", ["ativo", "quitado", "inativo"],
                index=["ativo", "quitado", "inativo"].index(cliente["status"])
                if cliente["status"] in ["ativo", "quitado", "inativo"] else 0)
        obs = st.text_area("Observações", value=cliente["obs"] or "")
        if st.form_submit_button("Salvar alterações", icon=":material/save:",
                                 type="primary"):
            db.update_cliente(cid, nome=nome, cpf=cpf, telefone=telefone, email=email,
                              renda=renda or None, status=novo_status, obs=obs)
            st.success("Dados atualizados.")
            st.rerun()

with tab_docs:
    st.progress(docs["score"], text=f"Dossiê {docs['presentes']}/{docs['total']} documentos")
    if docs["tipos"]:
        st.markdown("**Documentos no dossiê:**")
        st.write(" ".join(f"`{t}`" for t in docs["tipos"]))
    else:
        st.warning("Nenhum documento encontrado na pasta.", icon=":material/folder_off:")
    pasta_path = db.ACERVO_ROOT / cliente["pasta"]
    if pasta_path.is_dir():
        arquivos = sorted(
            f.name for f in pasta_path.rglob("*")
            if f.is_file() and "_DUPLICADOS" not in f.parts
        )
        with st.expander(f"Ver {len(arquivos)} arquivos da pasta",
                         icon=":material/folder_open:"):
            for nome_arq in arquivos:
                st.write(f"- {nome_arq}")

with tab_pag:
    parcelas = db.list_parcelas(cliente_id=cid)
    if parcelas:
        dfp = pd.DataFrame([{
            "Comp.": p["competencia"],
            "Vencimento": data_br(p["vencimento"]),
            "Valor": p["valor"],
            "Situação": p["situacao"].capitalize(),
            "Pago em": data_br(p["pago_em"]),
        } for p in parcelas])
        st.dataframe(
            dfp, hide_index=True, width="stretch", alt="Parcelas do cliente",
            column_config={"Valor": st.column_config.NumberColumn(format="R$ %.2f")},
        )
        aberto = sum(p["valor"] for p in parcelas if not p["pago_em"])
        st.markdown(f"**Em aberto: {brl(aberto)}**")
    else:
        st.info("Nenhuma parcela cadastrada para este cliente.",
                icon=":material/event_busy:")

    with st.expander("Registrar / baixar pagamento", icon=":material/payments:"):
        abertas = [p for p in parcelas if not p["pago_em"]]
        if abertas:
            opcoes = {f"Comp. {p['competencia']} · venc {data_br(p['vencimento'])} · {brl(p['valor'])}": p["id"]
                      for p in abertas}
            escolha = st.selectbox("Parcela", list(opcoes.keys()), key=f"baixa_{cid}")
            quando = st.date_input("Data do pagamento", value=dt.date.today(),
                                   key=f"dtpag_{cid}")
            if st.button("Marcar como paga", icon=":material/check:", key=f"pagar_{cid}"):
                db.marcar_paga(opcoes[escolha], quando.isoformat())
                st.success("Pagamento registrado.")
                st.rerun()
        else:
            st.caption("Não há parcelas em aberto.")

    with st.expander("Adicionar parcela", icon=":material/add_card:"):
        with st.form(f"add_parcela_{cid}"):
            comp = st.text_input("Competência", value=dt.date.today().strftime("%Y-%m"))
            valor = st.number_input("Valor (R$)", min_value=0.0, step=50.0, value=0.0)
            venc = st.date_input("Vencimento", value=dt.date.today())
            if st.form_submit_button("Adicionar", type="primary"):
                if valor <= 0:
                    st.error("Informe um valor maior que zero.")
                else:
                    db.add_parcela(cid, comp, valor, venc.isoformat())
                    st.success("Parcela adicionada.")
                    st.rerun()

    with st.expander("Gerar parcelas em lote", icon=":material/playlist_add:"):
        with st.form(f"gerar_{cid}"):
            valor_total = st.number_input("Valor total (R$)", min_value=0.0,
                                          step=100.0, value=0.0)
            n = st.number_input("Nº de parcelas", min_value=1, max_value=120, value=12)
            primeiro = st.date_input("Primeiro vencimento", value=dt.date.today())
            if st.form_submit_button("Gerar", type="primary"):
                if valor_total <= 0:
                    st.error("Informe um valor maior que zero.")
                else:
                    qtd = db.gerar_parcelas(cid, valor_total, int(n), primeiro)
                    st.success(f"{qtd} parcelas geradas.")
                    st.rerun()
