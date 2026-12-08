#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ui.py -- helpers de apresentacao (moeda, datas, badges de situacao)."""

from __future__ import annotations

import datetime as dt


def brl(v: float | int | None) -> str:
    if v is None:
        return "R$ 0,00"
    s = f"{float(v):,.2f}"
    s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {s}"


def data_br(iso: str | None) -> str:
    if not iso:
        return "-"
    try:
        d = dt.date.fromisoformat(str(iso)[:10])
        return d.strftime("%d/%m/%Y")
    except ValueError:
        return str(iso)


def situacao_emoji(situacao: str) -> str:
    return {
        "paga": "Paga",
        "em dia": "Em dia",
        "atrasada": "Atrasada",
    }.get(situacao, situacao)


def decisao_cor(decisao: str) -> str:
    return {
        "APROVADO": "green",
        "REVISAR": "orange",
        "RECUSADO": "red",
    }.get(decisao, "gray")
