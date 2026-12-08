#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
db.py -- camada de dados (SQLite) do painel de gestao de clientes.

Responsabilidades:
  * esquema (clientes, parcelas, analises)
  * seed automatico a partir das pastas do acervo (../doc)
  * inventario de documentos por pasta (nomes canonicos gerados pelo normalizar.py)
  * consultas de pagamento (em dia / atrasado / pago) e resumo financeiro
  * CRUD de parcelas e de analises de credito

Tudo parametrizado (anti SQL-injection). Datas em ISO 'YYYY-MM-DD'.
"""

from __future__ import annotations

import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "gestao.db"

# acervo: ../doc relativo a pasta painel; override por variavel de ambiente
ACERVO_ROOT = Path(os.environ.get("ACERVO_ROOT", BASE_DIR.parent / "doc")).resolve()

# grupos documentais exigidos para "dossie completo"
DOC_GROUPS = {
    "identidade": {"RG", "RG Frente", "RG Verso", "RG Frente e Verso", "RG e CPF", "CNH"},
    "cpf": {"CPF", "RG e CPF"},
    "residencia": {"Comprovante de Residencia", "Comprovante de Endereco"},
    "renda": {"Contracheque", "Extrato"},
    "foto": {"Selfie", "Foto Cliente"},
    "contrato": {"Contrato", "Proposta"},
}

TODAY = date.today


# --------------------------------------------------------------------------- #
# Conexao
# --------------------------------------------------------------------------- #

def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS clientes (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                pasta       TEXT UNIQUE,
                nome        TEXT,
                cpf         TEXT,
                telefone    TEXT,
                email       TEXT,
                status      TEXT NOT NULL DEFAULT 'ativo',
                renda       REAL,
                obs         TEXT,
                criado_em   TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS parcelas (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                cliente_id  INTEGER NOT NULL REFERENCES clientes(id) ON DELETE CASCADE,
                competencia TEXT,
                valor       REAL NOT NULL,
                vencimento  TEXT NOT NULL,
                pago_em     TEXT,
                criado_em   TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE INDEX IF NOT EXISTS idx_parcelas_cliente ON parcelas(cliente_id);

            CREATE TABLE IF NOT EXISTS analises (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                nome               TEXT,
                cpf                TEXT,
                telefone           TEXT,
                renda              REAL,
                valor_solicitado   REAL,
                parcela_estimada   REAL,
                outros_compromissos REAL,
                tempo_emprego_meses INTEGER,
                docs_score         REAL,
                historico          REAL,
                score              INTEGER,
                decisao            TEXT,
                motivo             TEXT,
                criado_em          TEXT NOT NULL DEFAULT (datetime('now'))
            );
            """
        )
        seed_clientes(conn)


# --------------------------------------------------------------------------- #
# Seed a partir do acervo
# --------------------------------------------------------------------------- #

def seed_clientes(conn: sqlite3.Connection) -> int:
    """Cria um cliente por pasta do acervo que ainda nao exista. Retorna quantos criou."""
    if not ACERVO_ROOT.is_dir():
        return 0
    existentes = {row["pasta"] for row in conn.execute("SELECT pasta FROM clientes")}
    pastas = sorted(
        d.name for d in ACERVO_ROOT.iterdir()
        if d.is_dir() and d.name != "_DUPLICADOS" and d.name[0].isdigit()
    )
    novos = 0
    for pasta in pastas:
        if pasta not in existentes:
            conn.execute(
                "INSERT INTO clientes (pasta, nome, status) VALUES (?, ?, 'ativo')",
                (pasta, f"Cliente {pasta}"),
            )
            novos += 1
    return novos


_TIPO_RE = re.compile(r"\s*-\s*assinado$", re.IGNORECASE)
_IDX_RE = re.compile(r"\s*-\s*\d+$")


def docs_inventory(pasta: str) -> dict:
    """Le a pasta do acervo e devolve tipos de documento presentes + score de completude."""
    folder = ACERVO_ROOT / pasta
    tipos: set[str] = set()
    arquivos: list[dict] = []
    if folder.is_dir():
        for f in folder.rglob("*"):
            if not f.is_file() or "_DUPLICADOS" in f.parts:
                continue
            stem = f.stem
            if stem.startswith(pasta + " - "):
                stem = stem[len(pasta) + 3:]
            stem = _TIPO_RE.sub("", stem)
            stem = _IDX_RE.sub("", stem)
            tipos.add(stem.strip())
    presentes = 0
    for grupo, membros in DOC_GROUPS.items():
        if tipos & membros:
            presentes += 1
    score = presentes / len(DOC_GROUPS)
    return {"tipos": sorted(tipos), "presentes": presentes,
            "total": len(DOC_GROUPS), "score": score}


def docs_score_of(pasta: Optional[str]) -> float:
    if not pasta:
        return 0.0
    return docs_inventory(pasta)["score"]


# --------------------------------------------------------------------------- #
# Clientes
# --------------------------------------------------------------------------- #

def list_clientes(search: str = "", status: str = "todos") -> list[dict]:
    """Lista clientes com agregados de parcelas."""
    sql = """
        SELECT c.*,
          (SELECT COUNT(*) FROM parcelas p WHERE p.cliente_id=c.id) AS n_parcelas,
          (SELECT COUNT(*) FROM parcelas p WHERE p.cliente_id=c.id AND p.pago_em IS NULL) AS n_abertas,
          (SELECT COUNT(*) FROM parcelas p WHERE p.cliente_id=c.id
             AND p.pago_em IS NULL AND p.vencimento < :hoje) AS n_atrasadas,
          (SELECT COALESCE(SUM(valor),0) FROM parcelas p WHERE p.cliente_id=c.id
             AND p.pago_em IS NULL) AS valor_aberto
        FROM clientes c
        WHERE (:status='todos' OR c.status=:status)
          AND (:q='' OR CAST(c.id AS TEXT) LIKE :like OR c.nome LIKE :like OR c.cpf LIKE :like OR c.pasta LIKE :like)
        ORDER BY c.nome COLLATE NOCASE
    """
    q = search.strip()
    with connect() as conn:
        rows = conn.execute(sql, {
            "hoje": TODAY().isoformat(),
            "status": status,
            "q": q,
            "like": f"%{q}%",
        }).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["docs"] = docs_inventory(d["pasta"])
        out.append(d)
    return out


def get_cliente(cliente_id: int) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM clientes WHERE id=?", (cliente_id,)).fetchone()
    return dict(row) if row else None


def get_cliente_by_pasta(pasta: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM clientes WHERE pasta=?", (pasta,)).fetchone()
    return dict(row) if row else None


def update_cliente(cliente_id: int, **campos) -> None:
    permitidos = {"nome", "cpf", "telefone", "email", "status", "renda", "obs"}
    sets = {k: v for k, v in campos.items() if k in permitidos}
    if not sets:
        return
    cols = ", ".join(f"{k}=?" for k in sets)
    with connect() as conn:
        conn.execute(f"UPDATE clientes SET {cols} WHERE id=?",
                     (*sets.values(), cliente_id))


def delete_cliente(cliente_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM clientes WHERE id=?", (cliente_id,))


# --------------------------------------------------------------------------- #
# Parcelas / pagamentos
# --------------------------------------------------------------------------- #

def add_parcela(cliente_id: int, competencia: str, valor: float, vencimento: str) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO parcelas (cliente_id, competencia, valor, vencimento) VALUES (?,?,?,?)",
            (cliente_id, competencia, float(valor), vencimento),
        )
        return cur.lastrowid


def gerar_parcelas(cliente_id: int, valor_total: float, n: int,
                   primeiro_venc: date, base_competencia: Optional[str] = None) -> int:
    """Gera n parcelas mensais a partir de primeiro_venc. Retorna n."""
    n = max(1, int(n))
    parcela = round(float(valor_total) / n, 2)
    criadas = 0
    venc = primeiro_venc
    for i in range(n):
        comp = (base_competencia or venc.strftime("%Y-%m"))
        add_parcela(cliente_id, comp, parcela, venc.isoformat())
        # proximo mes
        ano, mes = venc.year, venc.month + 1
        if mes > 12:
            mes = 1
            ano += 1
        dia = min(venc.day, 28)
        venc = date(ano, mes, dia)
        criadas += 1
    return criadas


def marcar_paga(parcela_id: int, pago_em: Optional[str] = None) -> None:
    with connect() as conn:
        conn.execute("UPDATE parcelas SET pago_em=? WHERE id=?",
                     (pago_em or TODAY().isoformat(), parcela_id))


def reabrir_parcela(parcela_id: int) -> None:
    with connect() as conn:
        conn.execute("UPDATE parcelas SET pago_em=NULL WHERE id=?", (parcela_id,))


def delete_parcela(parcela_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM parcelas WHERE id=?", (parcela_id,))


def list_parcelas(cliente_id: Optional[int] = None, filtro: str = "todas",
                  mes: Optional[str] = None) -> list[dict]:
    """filtro: todas|em_dia|atrasada|paga. mes: 'YYYY-MM' do vencimento."""
    sql = """
        SELECT p.*, c.nome AS cliente_nome, c.pasta AS cliente_pasta
        FROM parcelas p JOIN clientes c ON c.id = p.cliente_id
        WHERE 1=1
    """
    params: dict = {}
    if cliente_id is not None:
        sql += " AND p.cliente_id=:cid"; params["cid"] = cliente_id
    if mes:
        sql += " AND substr(p.vencimento,1,7)=:mes"; params["mes"] = mes
    hoje = TODAY().isoformat()
    if filtro == "paga":
        sql += " AND p.pago_em IS NOT NULL"
    elif filtro == "atrasada":
        sql += " AND p.pago_em IS NULL AND p.vencimento < :hoje"; params["hoje"] = hoje
    elif filtro == "em_dia":
        sql += " AND p.pago_em IS NULL AND p.vencimento >= :hoje"; params["hoje"] = hoje
    sql += " ORDER BY p.vencimento ASC"
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        if d["pago_em"]:
            d["situacao"] = "paga"
        elif d["vencimento"] < hoje:
            d["situacao"] = "atrasada"
        else:
            d["situacao"] = "em dia"
        out.append(d)
    return out


# --------------------------------------------------------------------------- #
# Resumo financeiro
# --------------------------------------------------------------------------- #

def resumo_financeiro() -> dict:
    hoje = TODAY()
    ini_mes = hoje.replace(day=1).isoformat()
    with connect() as conn:
        total_clientes = conn.execute(
            "SELECT COUNT(*) FROM clientes WHERE status='ativo'").fetchone()[0]
        total_todos = conn.execute("SELECT COUNT(*) FROM clientes").fetchone()[0]
        valor_aberto = conn.execute(
            "SELECT COALESCE(SUM(valor),0) FROM parcelas WHERE pago_em IS NULL").fetchone()[0]
        valor_atrasado = conn.execute(
            "SELECT COALESCE(SUM(valor),0) FROM parcelas "
            "WHERE pago_em IS NULL AND vencimento < ?", (hoje.isoformat(),)).fetchone()[0]
        recebido_mes = conn.execute(
            "SELECT COALESCE(SUM(valor),0) FROM parcelas "
            "WHERE pago_em IS NOT NULL AND substr(pago_em,1,7)=?",
            (hoje.strftime("%Y-%m"),)).fetchone()[0]
        n_atrasadas = conn.execute(
            "SELECT COUNT(*) FROM parcelas WHERE pago_em IS NULL AND vencimento < ?",
            (hoje.isoformat(),)).fetchone()[0]
        inadimplentes = conn.execute(
            "SELECT COUNT(DISTINCT cliente_id) FROM parcelas "
            "WHERE pago_em IS NULL AND vencimento < ?", (hoje.isoformat(),)).fetchone()[0]
        pagas = conn.execute(
            "SELECT COUNT(*) FROM parcelas WHERE pago_em IS NOT NULL").fetchone()[0]
    em_dia = total_clientes - inadimplentes
    inad_pct = (valor_atrasado / valor_aberto * 100.0) if valor_aberto else 0.0
    return {
        "total_clientes": total_clientes, "total_todos": total_todos,
        "em_dia": em_dia, "inadimplentes": inadimplentes,
        "valor_aberto": valor_aberto, "valor_atrasado": valor_atrasado,
        "recebido_mes": recebido_mes, "n_atrasadas": n_atrasadas,
        "parcelas_pagas": pagas, "inadimplencia_pct": inad_pct,
    }


def parcelas_por_situacao() -> dict:
    hoje = TODAY().isoformat()
    with connect() as conn:
        pago = conn.execute("SELECT COUNT(*) FROM parcelas WHERE pago_em IS NOT NULL").fetchone()[0]
        atraso = conn.execute("SELECT COUNT(*) FROM parcelas WHERE pago_em IS NULL AND vencimento < ?", (hoje,)).fetchone()[0]
        emdia = conn.execute("SELECT COUNT(*) FROM parcelas WHERE pago_em IS NULL AND vencimento >= ?", (hoje,)).fetchone()[0]
    return {"Paga": pago, "Em dia": emdia, "Atrasada": atraso}


def proximos_vencimentos(dias: int = 30) -> list[dict]:
    hoje = TODAY()
    limite = (hoje + timedelta(days=dias)).isoformat()
    rows = list_parcelas(filtro="em_dia")
    return [r for r in rows if r["vencimento"] <= limite]


def historico_pagamento(cliente_id: int) -> Optional[float]:
    """Fracao de parcelas pagas dentro do prazo (pago_em <= vencimento). None se sem historico."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT vencimento, pago_em FROM parcelas WHERE cliente_id=? AND pago_em IS NOT NULL",
            (cliente_id,)).fetchall()
    if not rows:
        return None
    em_dia = sum(1 for r in rows if r["pago_em"] <= r["vencimento"])
    return em_dia / len(rows)


# --------------------------------------------------------------------------- #
# Analises de credito
# --------------------------------------------------------------------------- #

def add_analise(**d) -> int:
    campos = ["nome", "cpf", "telefone", "renda", "valor_solicitado",
              "parcela_estimada", "outros_compromissos", "tempo_emprego_meses",
              "docs_score", "historico", "score", "decisao", "motivo"]
    vals = [d.get(c) for c in campos]
    with connect() as conn:
        cur = conn.execute(
            f"INSERT INTO analises ({','.join(campos)}) VALUES ({','.join('?'*len(campos))})",
            vals)
        return cur.lastrowid


def list_analises(limit: int = 100) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM analises ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]
