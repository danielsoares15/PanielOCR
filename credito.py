#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
credito.py -- motor de analise de credito transparente (score 0-100).

Modelo de pontos, sem caixa-preta:
    Capacidade de pagamento .... 45 pts  (comprometimento da renda)
    Documentacao ............... 25 pts  (dossie completo)
    Estabilidade (tempo) ....... 15 pts  (tempo de emprego/renda)
    Historico de pagamento ..... 15 pts  (pontualidade em contratos anteriores)

Decisao:
    >= 70  APROVADO
    50-69  REVISAR (análise manual)
    < 50   RECUSADO

Comprometimento = (parcela + outros compromissos) / renda mensal.
Politica de teto: ate 30% aprovavel; 30-40% penaliza linearmente; >40% zera.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict


@dataclass
class Resultado:
    score: int
    decisao: str
    comprometimento: float
    pts_capacidade: float
    pts_docs: float
    pts_estabilidade: float
    pts_historico: float
    limite_sugerido: float
    motivo: str

    def as_dict(self) -> dict:
        return asdict(self)


def _pts_capacidade(renda: float, parcela: float, outros: float) -> tuple[float, float]:
    if renda <= 0:
        return 0.0, 1.0
    comp = (parcela + outros) / renda
    if comp <= 0.30:
        pts = 45.0
    elif comp <= 0.40:
        # cai linearmente de 45 -> 0 entre 30% e 40%
        pts = 45.0 * (0.40 - comp) / 0.10
    else:
        pts = 0.0
    return round(max(0.0, min(45.0, pts)), 1), round(comp, 4)


def _pts_estabilidade(tempo_meses: int) -> float:
    # 24 meses+ = pontuacao maxima; linear abaixo
    return round(min(max(tempo_meses, 0) / 24.0, 1.0) * 15.0, 1)


def _pts_docs(docs_score: float) -> float:
    return round(max(0.0, min(docs_score, 1.0)) * 25.0, 1)


def _pts_historico(historico: float | None) -> float:
    # sem historico -> neutro (metade dos pontos)
    if historico is None:
        return 7.5
    return round(max(0.0, min(historico, 1.0)) * 15.0, 1)


def avaliar(
    renda: float,
    valor_solicitado: float,
    parcela_estimada: float,
    outros_compromissos: float = 0.0,
    tempo_emprego_meses: int = 0,
    docs_score: float = 0.0,
    historico: float | None = None,
) -> Resultado:
    pts_cap, comp = _pts_capacidade(renda, parcela_estimada, outros_compromissos)
    pts_docs = _pts_docs(docs_score)
    pts_est = _pts_estabilidade(tempo_emprego_meses)
    pts_hist = _pts_historico(historico)

    score = round(pts_cap + pts_docs + pts_est + pts_hist)
    score = max(0, min(100, score))

    # limite sugerido: parcela maxima sustentavel (30% da renda) capitalizada
    # de forma conservadora ao longo de 24 parcelas, descontando outros compromissos.
    capacidade_parcela = max(0.0, renda * 0.30 - outros_compromissos)
    limite = round(min(capacidade_parcela * 24, valor_solicitado), 2)

    if score >= 70:
        decisao = "APROVADO"
    elif score >= 50:
        decisao = "REVISAR"
    else:
        decisao = "RECUSADO"

    motivos = []
    if comp > 0.40:
        motivos.append(f"comprometimento da renda alto ({comp*100:.0f}%)")
    elif comp > 0.30:
        motivos.append(f"comprometimento no limite ({comp*100:.0f}%)")
    if docs_score < 1.0:
        motivos.append(f"dossie documental incompleto ({docs_score*100:.0f}%)")
    if tempo_emprego_meses < 12:
        motivos.append(f"pouco tempo de renda ({tempo_emprego_meses} meses)")
    if historico is not None and historico < 0.8:
        motivos.append(f"historico de atraso ({historico*100:.0f}% em dia)")
    if not motivos:
        motivos.append("bom perfil: renda, documentacao e historico adequados")

    return Resultado(
        score=score,
        decisao=decisao,
        comprometimento=comp,
        pts_capacidade=pts_cap,
        pts_docs=pts_docs,
        pts_estabilidade=pts_est,
        pts_historico=pts_hist,
        limite_sugerido=limite,
        motivo="; ".join(motivos),
    )
