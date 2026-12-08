#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scraper.py -- Extrator OCR local (RapidOCR + OpenCV) com contingencias para
multiplos tipos de documentos brasileiros e fotos em angulos/qualidades variados.

Contingencias implementadas:
  1. Correcao EXIF + deteccao inteligente de orientacao (0, 90, 270, 180 graus)
     pontuada por legibilidade real (CPF valido, ancoras de documento, confianca).
  2. Auto-deskew (endireitamento fino de fotos inclinadas usando o angulo das
     caixas de texto detectadas pelo OCR).
  3. Pre-processamento adaptativo de fallback (CLAHE no canal L + nitidez + upscale)
     para fotos escuras, com reflexo de plastico ou baixo contraste.
  4. Correcao controlada de erros de OCR em digitos de CPF (O->0, I/l->1, S->5,
     B->8, etc.) validada obrigatoriamente pelo digito verificador (mod 11).
  5. Bloqueio robusto contra falsos positivos de RG/CNH (cabecalhos colados sem
     espaco como 'Republicafederativa', 'Territorionacional', 'Polegar Direito',
     'Proibido Plastificar', 'Pis Pasep', naturalidade 'Cidade UF', filiacao).
  6. Telefone estritamente validado por DDD oficial do Brasil + ancora explicita
     (nunca extrai numeros de registro de RG/CNH como telefone).
  7. Contingencia de texto digital em .html/.pdf da pasta quando faltam .jpg ou
     quando o OCR da imagem nao consegue extrair nome/CPF com alta confianca.
  8. Consenso/votacao ponderada entre todos os documentos da pasta, com nivel de
     confianca (alta/media/baixa) e avisos para revisao humana.
"""

from __future__ import annotations

import html as html_lib
import math
import re
import threading
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import cv2
import numpy as np
from PIL import Image, ImageOps

import db

_OCR_LOCK = threading.Lock()
_OCR_ENGINE = None

# Extensoes de imagem suportadas
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

# Arquivos de foto de rosto que nao contem texto cadastral
_SKIP_NAME_HINTS = ("selfie", "foto cliente", "foto_cliente", "rosto")

# Prioridade de leitura de imagens: documentos de identificacao primeiro
_PRIORITY_HINTS = (
    "rg verso",
    "rg frente e verso",
    "rg e cpf",
    "cnh",
    "cpf",
    "rg frente",
    "rg",
    "documento",
    "contracheque",
    "comprovante",
    "extrato",
)

# Siglas de estados brasileiros (para rejeitar naturalidade tipo "Duque de Caxias RJ")
_UF_SET = {
    "ac", "al", "ap", "am", "ba", "ce", "df", "es", "go", "ma", "mt", "ms",
    "mg", "pa", "pb", "pr", "pe", "pi", "rj", "rn", "rs", "ro", "rr", "sc",
    "sp", "se", "to",
}

# DDDs oficiais validos no Brasil
_VALID_DDDS = {
    "11", "12", "13", "14", "15", "16", "17", "18", "19",
    "21", "22", "24", "27", "28",
    "31", "32", "33", "34", "35", "37", "38",
    "41", "42", "43", "44", "45", "46", "47", "48", "49",
    "51", "53", "54", "55",
    "61", "62", "63", "64", "65", "66", "67", "68", "69",
    "71", "73", "74", "75", "77", "79",
    "81", "82", "83", "84", "85", "86", "87", "88", "89",
    "91", "92", "93", "94", "95", "96", "97", "98", "99",
}

# Palavras-chave que confirmam que o texto lido esta na orientacao correta
_DOC_KEYWORDS = (
    "republica",
    "identidade",
    "registro geral",
    "filiacao",
    "naturalidade",
    "habilitacao",
    "nascimento",
    "expedicao",
    "cpf",
    "nome",
    "comprovante",
    "residencia",
    "endereco",
    "contracheque",
    "salario",
    "liquido",
    "vencimento",
    "fatura",
    "extrato",
    "contrato",
    "proposta",
    "assinatura",
    "validade",
    "categoria",
)

# Frases proibidas comparadas SEM espacos (pega "Republicafederativa", "Territorionacional", etc.)
_STOP_COMPACT = (
    "republicafederativa",
    "federativadobrasil",
    "estadode",
    "estadodo",
    "estadoda",
    "governodo",
    "governode",
    "governoda",
    "secretariade",
    "secretariada",
    "secretariado",
    "institutode",
    "carteiradeidentidade",
    "carteiranacional",
    "habilitacao",
    "validaemtodo",
    "vaudaemtodo",
    "territorionacional",
    "iamentonacional",
    "registrogeral",
    "filiacao",
    "flacao",
    "naturalidade",
    "datadenascimento",
    "datanascimento",
    "docorigem",
    "assinaturado",
    "assinatura",
    "ministerioda",
    "ministeriode",
    "ministeriodo",
    "departamentode",
    "detran",
    "permissao",
    "categoria",
    "observacoes",
    "localdeemissao",
    "orgaoemissor",
    "expedicao",
    "policiacivil",
    "pqlicia",
    "delegado",
    "divisionar",
    "segurancapublica",
    "seguranca",
    "publca",
    "defesasocial",
    "identificacao",
    "polegar",
    "olegar",
    "foiegar",
    "direitc",
    "direito",
    "direto",
    "proibidoplastificar",
    "plastificar",
    "pispasep",
    "pasep",
    "thomasgreg",
    "territorio",
    "naciona",
    "emtodo",
    "celularemail",
    "bairrocidade",
    "ufcep",
    "cargoemprego",
    "cargodo",
    "instituidor",
    "funcaoclasse",
    "situacaoativo",
    "situacao",
    "comprovante",
    "residencia",
    "endereco",
    "contracheque",
    "demonstrativo",
    "pagamento",
    "proposta",
    "contrato",
    "autorizacao",
    "consentimento",
    "bancodo",
    "caixaeconomica",
    "receitafederal",
    "cadastrodepessoas",
    "prefeitura",
    "municipio",
    "condominio",
    "fatura",
    "boleto",
    "extrato",
    "companhia",
    "ltda",
    "eireli",
    "cnpj",
    "energisa",
    "enel",
    "cemig",
    "copel",
    "sabesp",
    "sanepar",
    "equatorial",
    "celesc",
    "neoenergia",
    "nubank",
    "bradesco",
    "itau",
    "santander",
    "sicredi",
    "sicoob",
    "correios",
    "titulodeeleitor",
    "justicaeleitoral",
    "viadigital",
    "qrcode",
    "nacionalidade",
    "brasileira",
    "brasileiro",
    "leifederal",
    "dadosdo",
    "dadosda",
    "dadoscadastr",
    "siape",
    "identunica",
    "matricula",
    "servidor",
    "proponente",
    "emitente",
    "financiado",
    "beneficio",
)

# Ancoras de nome em diferentes tipos de documentos (RG, CIN, CNH, faturas, contratos)
_NAME_ANCHORS = (
    "prezado(a)",
    "prezado",
    "prezada",
    "contratante",
    "nome e sobrenome",
    "2 e 1 nome e sobrenome",
    "nome completo",
    "nome civil",
    "nome social",
    "nome / name",
    "nome/name",
    "nome do cliente",
    "nome",
    "titular",
    "contribuinte",
    "portador",
    "beneficiario",
    "servidor",
    "funcionario",
    "empregado",
    "consumidor",
    "pagador",
    "sacado",
    "favorecido",
    "correntista",
    "destinatario",
    "cliente",
)

# Linhas que indicam zona de filiacao (pai/mae) — nunca capturar como nome do titular
_FILIACAO_MARKERS = (
    "filiacao",
    "flacao",
    "filiac",
    "nome do pai",
    "nome da mae",
    "pai:",
    "mae:",
    "pai ",
    "mae ",
)

_NAME_STOP_NEXT = (
    "filiacao",
    "flacao",
    "pai",
    "mae",
    "naturalidade",
    "data",
    "nascimento",
    "doc",
    "cpf",
    "rg",
    "registro",
    "expedicao",
    "assinatura",
    "nacionalidade",
    "categoria",
    "validade",
    "habilitacao",
    "local",
    "orgao",
    "1a habilitacao",
    "identidade",
    "pis",
    "pasep",
    "polegar",
)

_PHONE_ANCHORS = ("tel", "cel", "fone", "whatsapp", "whats", "contato", "movel")

_RENDA_ANCHORS = (
    "liquido a receber",
    "valor liquido",
    "total liquido",
    "salario liquido",
    "renda mensal",
    "renda bruta",
    "total vencimentos",
    "total proventos",
    "remuneracao",
    "salario base",
    "liquido",
)

_PREPOSICOES = {"da", "de", "do", "das", "dos", "e"}

# Mapa de confusao frequente de OCR em digitos (usado apenas em candidatos a CPF com mod-11)
_OCR_DIGIT_FIX = str.maketrans({
    "O": "0", "o": "0", "Q": "0", "D": "0",
    "I": "1", "l": "1", "|": "1", "!": "1",
    "Z": "2", "z": "2",
    "S": "5", "s": "5",
    "G": "6", "b": "6",
    "T": "7",
    "B": "8",
    "g": "9", "q": "9",
})


@dataclass
class ScrapedData:
    nome: Optional[str] = None
    cpf: Optional[str] = None
    telefone: Optional[str] = None
    email: Optional[str] = None
    renda: Optional[float] = None
    arquivos_lidos: list[str] = field(default_factory=list)
    campos_encontrados: list[str] = field(default_factory=list)
    confianca: str = "baixa"  # alta | media | baixa
    avisos: list[str] = field(default_factory=list)
    rotacoes_usadas: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict:
        out = {}
        if self.nome:
            out["nome"] = self.nome
        if self.cpf:
            out["cpf"] = self.cpf
        if self.telefone:
            out["telefone"] = self.telefone
        if self.email:
            out["email"] = self.email
        if self.renda is not None:
            out["renda"] = self.renda
        return out


# ----------------------------- Motor OCR ---------------------------------- #

def get_ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        with _OCR_LOCK:
            if _OCR_ENGINE is None:
                from rapidocr_onnxruntime import RapidOCR
                _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    sem_acento = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", sem_acento).strip().lower()


def _compact(text: str) -> str:
    return re.sub(r"[^a-z]", "", _norm(text))


def _format_name(raw: str) -> str:
    clean = re.sub(r"[^A-Za-zÀ-ÿ\s]", " ", raw)
    parts = [p for p in clean.split() if p]
    out = []
    for idx, word in enumerate(parts):
        low = word.lower()
        if idx > 0 and low in _PREPOSICOES:
            out.append(low)
        else:
            out.append(low.capitalize())
    return " ".join(out)


# ----------------------------- Validadores -------------------------------- #

def validar_cpf(digits: str) -> bool:
    d = re.sub(r"\D", "", digits or "")
    if len(d) != 11 or d == d[0] * 11:
        return False
    nums = [int(c) for c in d]
    s1 = sum(nums[i] * (10 - i) for i in range(9))
    dv1 = (s1 * 10) % 11
    dv1 = 0 if dv1 == 10 else dv1
    if nums[9] != dv1:
        return False
    s2 = sum(nums[i] * (11 - i) for i in range(10))
    dv2 = (s2 * 10) % 11
    dv2 = 0 if dv2 == 10 else dv2
    return nums[10] == dv2


def formatar_cpf(digits: str) -> str:
    d = re.sub(r"\D", "", digits)
    return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"


def _is_valid_name_candidate(text: str) -> bool:
    if not text or any(ch.isdigit() for ch in text):
        return False
    s = re.sub(r"[^A-Za-zÀ-ÿ\s]", " ", text).strip()
    s = re.sub(r"\s+", " ", s)
    if len(s) < 6 or len(s) > 75:
        return False
    words = s.split()
    if len(words) < 2 or len(words) > 7:
        return False

    # Rejeita se comecar ou terminar com preposicao ("Dados do", "Do Servidor")
    if words[0].lower() in _PREPOSICOES or words[-1].lower() in _PREPOSICOES:
        return False

    # Rejeita naturalidade terminando em UF brasileira ("Piacabucu AL", "Duque de Caxias RJ")
    if _norm(words[-1]) in _UF_SET:
        return False

    # Rejeita palavras exageradamente longas coladas pelo OCR (ex: "Otovaudaemtodoo")
    if any(len(w) > 22 for w in words):
        return False

    real_words = [w for w in words if len(w) >= 2]
    if len(real_words) < 2:
        return False

    # Exige vogais nas palavras (rejeita siglas/ruido)
    vowels = set("aeiouáéíóúâêîôûãõ")
    if sum(1 for w in real_words if any(c in vowels for c in w.lower())) < 2:
        return False

    # Bloqueio sem espacos (captura "Republicafederativa", "Valida Emtodooterritorionacional", etc.)
    comp = _compact(s)
    for stop in _STOP_COMPACT:
        if stop in comp:
            return False

    low = _norm(s)
    for stop in _NAME_STOP_NEXT:
        if low == stop or low.startswith(stop + " "):
            return False

    return True


def is_suspect_or_generic_name(nome: Optional[str], pasta: Optional[str]) -> bool:
    """Identifica nomes genericos ('Cliente 870...') ou falsos positivos de OCR anteriores."""
    if is_generic_name(nome, pasta):
        return True
    return not _is_valid_name_candidate(nome or "")


# ----------------------------- Extratores --------------------------------- #

_CPF_RE = re.compile(r"(?<!\d)(\d{3}[\.\s]?\d{3}[\.\s]?\d{3}[-./\s]?\d{2})(?!\d)")
_CPF_FUZZY_RE = re.compile(
    r"([0-9OoQqDdIl|!ZzSsGgTtBb]{3}[\.\s]?[0-9OoQqDdIl|!ZzSsGgTtBb]{3}[\.\s]?"
    r"[0-9OoQqDdIl|!ZzSsGgTtBb]{3}[-./\s]?[0-9OoQqDdIl|!ZzSsGgTtBb]{2})"
)
_EMAIL_RE = re.compile(r"\b([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})\b")
_PHONE_EXPLICIT_RE = re.compile(r"(?:\+?55\s*)?\(([1-9]\d)\)\s*(9\d{4}|\d{4})[-.\s]?(\d{4})(?!\d)")
_PHONE_ANY_RE = re.compile(r"(?:\+?55\s*)?\(?([1-9]\d)\)?\s*(9\d{4}|\d{4})[-.\s]?(\d{4})(?!\d)")
_MONEY_RE = re.compile(r"(?:R\$\s*)?(\d{1,3}(?:\.\d{3})*,\d{2})")


def extract_cpf(lines: list[str]) -> Optional[str]:
    joined = "\n".join(lines)

    # 1) Busca exata perto da ancora CPF
    for i, line in enumerate(lines):
        if "cpf" in _norm(line):
            window = line + " " + (lines[i + 1] if i + 1 < len(lines) else "")
            for m in _CPF_RE.finditer(window):
                d = re.sub(r"\D", "", m.group(1))
                if validar_cpf(d):
                    return formatar_cpf(d)

    # 2) Busca exata geral validada por mod-11
    for m in _CPF_RE.finditer(joined):
        d = re.sub(r"\D", "", m.group(1))
        if validar_cpf(d):
            return formatar_cpf(d)

    # 3) Contingencia: corrige confusoes comuns de OCR (O->0, I/l->1, S->5, B->8...) perto de CPF
    for i, line in enumerate(lines):
        if "cpf" in _norm(line):
            window = line + " " + (lines[i + 1] if i + 1 < len(lines) else "")
            for m in _CPF_FUZZY_RE.finditer(window):
                fixed = re.sub(r"\D", "", m.group(1).translate(_OCR_DIGIT_FIX))
                if len(fixed) == 11 and validar_cpf(fixed):
                    return formatar_cpf(fixed)
    return None


def _filiacao_indices(lines: list[str]) -> set[int]:
    """Marca indices que pertencem a zona de filiacao (pai/mae) para nunca pegar como titular."""
    blocked: set[int] = set()
    for i, line in enumerate(lines):
        nl = _norm(line)
        comp = _compact(line)
        if any(m in nl for m in _FILIACAO_MARKERS) or "filiac" in comp or "flacao" in comp:
            blocked.update({i, i + 1, i + 2, i + 3})
    return blocked


def extract_name_with_weight(lines: list[str], doc_hint: str = "", digital: bool = False) -> tuple[Optional[str], int]:
    """
    Extrai nome e retorna (nome, peso_confianca):
      peso 14 = texto digital (.html/.pdf) ancorado
      peso 10 = OCR ancorado em documento de identificacao (RG/CNH/CPF)
      peso  7 = OCR ancorado em outro documento
      peso  3 = fallback linha maiuscula fora da zona de filiacao
    """
    blocked = _filiacao_indices(lines)
    is_id_doc = any(h in _norm(doc_hint) for h in ("rg", "cnh", "cpf", "identidade"))
    anchor_weight = 14 if digital else (10 if is_id_doc else 7)

    # 1) Procura ancora explicita ("NOME", "NOME COMPLETO", "2 E 1 NOME E SOBRENOME", etc.)
    for i, line in enumerate(lines):
        norm_line = _norm(line)
        if i in blocked or any(m in norm_line for m in _FILIACAO_MARKERS):
            continue
        for anchor in _NAME_ANCHORS:
            if (
                norm_line == anchor
                or norm_line.startswith(anchor + ":")
                or norm_line.startswith(anchor + " ")
                or norm_line.endswith(" " + anchor)
            ):
                idx_pos = norm_line.find(anchor)
                raw_rest = line[idx_pos + len(anchor):].strip(" :-/")
                if raw_rest and _is_valid_name_candidate(raw_rest):
                    return _format_name(raw_rest), anchor_weight

                for offset in (1, 2):
                    ni = i + offset
                    if ni >= len(lines) or ni in blocked:
                        break
                    cand = lines[ni].strip()
                    cand_norm = _norm(cand)
                    if any(cand_norm.startswith(st) for st in _NAME_STOP_NEXT):
                        break
                    if _is_valid_name_candidate(cand):
                        return _format_name(cand), anchor_weight

    # 2) Fallback: primeira linha em caixa alta fora da zona de filiacao
    if not digital:
        for i, line in enumerate(lines):
            if i in blocked:
                continue
            raw = line.strip()
            if raw.isupper() and _is_valid_name_candidate(raw):
                return _format_name(raw), 3

    return None, 0


def extract_name(lines: list[str]) -> Optional[str]:
    nome, _ = extract_name_with_weight(lines)
    return nome


_IGNORED_EMAIL_PARTS = (
    ".gov.br",
    "oleconsignado",
    "relacionamentodigital",
    "deinf_",
    "noreply",
    "no-reply",
    "nao-responda",
    "sac@",
    "ouvidoria@",
    "atendimento@",
    "suporte@",
    "contato@",
)


def extract_email(lines: list[str]) -> Optional[str]:
    for line in lines:
        m = _EMAIL_RE.search(line)
        if m:
            mail = m.group(1).lower()
            if not any(part in mail for part in _IGNORED_EMAIL_PARTS):
                return mail
    return None


def extract_phone(lines: list[str], doc_hint: str = "") -> Optional[str]:
    """
    Extrai telefone brasileiro com validacao estrita de DDD oficial e contexto.
    Nunca extrai telefone de RG/CNH/CPF (onde numeros de 10 digitos sao registros).
    """
    low_hint = _norm(doc_hint)
    if any(k in low_hint for k in ("rg", "cnh", "cpf")):
        return None

    for line in lines:
        nl = _norm(line)
        has_anchor = any(a in nl for a in _PHONE_ANCHORS)
        regex = _PHONE_ANY_RE if has_anchor else _PHONE_EXPLICIT_RE
        for m in regex.finditer(line):
            ddd, p1, p2 = m.group(1), m.group(2), m.group(3)
            if ddd not in _VALID_DDDS:
                continue
            # Sem ancora explicita, exige celular (9 digitos) com DDD entre parenteses
            if not has_anchor and len(p1) != 5:
                continue
            full_digits = ddd + p1 + p2
            if len(full_digits) == 11 and validar_cpf(full_digits):
                continue
            return f"({ddd}) {p1}-{p2}"
    return None


def extract_renda(lines: list[str]) -> Optional[float]:
    for i, line in enumerate(lines):
        nl = _norm(line)
        if any(anc in nl for anc in _RENDA_ANCHORS):
            window = line + " " + (lines[i + 1] if i + 1 < len(lines) else "")
            vals = []
            for m in _MONEY_RE.finditer(window):
                v = float(m.group(1).replace(".", "").replace(",", "."))
                if 200.0 <= v <= 200000.0:
                    vals.append(v)
            if vals:
                return vals[-1]
    return None


# ----------------------------- Pre-processamento & OCR -------------------- #

def _resize_for_ocr(img: Image.Image, min_side: int = 600, max_side: int = 1200) -> Image.Image:
    w, h = img.size
    longest = max(w, h)
    if longest > max_side:
        scale = max_side / longest
        return img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    if longest < min_side and longest > 0:
        scale = min_side / longest
        return img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    return img


def _enhance_contrast(img: Image.Image) -> Image.Image:
    """Contingencia para fotos escuras, com reflexo de plastico ou baixo contraste."""
    rgb = np.array(img.convert("RGB"))
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    cl = clahe.apply(l_chan)
    merged = cv2.merge((cl, a_chan, b_chan))
    enhanced = cv2.cvtColor(merged, cv2.COLOR_LAB2RGB)
    blur = cv2.GaussianBlur(enhanced, (0, 0), 1.2)
    sharp = cv2.addWeighted(enhanced, 1.35, blur, -0.35, 0)
    return Image.fromarray(sharp)


def _run_ocr_raw(img: Image.Image, max_side: int = 1200) -> tuple[list[str], float, float]:
    """
    Executa OCR e retorna:
      (linhas_ordenadas, confianca_media, angulo_inclinacao_mediano_em_graus)
    """
    engine = get_ocr_engine()
    proc = _resize_for_ocr(img, max_side=max_side)
    arr = np.array(proc.convert("RGB"))
    result, _ = engine(arr)
    if not result:
        return [], 0.0, 0.0

    valid = [r for r in result if r[1] and float(r[2]) >= 0.45]
    if not valid:
        return [], 0.0, 0.0

    ordered = sorted(valid, key=lambda r: (r[0][0][1], r[0][0][0]))
    lines = [str(r[1]).strip() for r in ordered]
    avg_conf = sum(float(r[2]) for r in ordered) / len(ordered)

    angles = []
    for r in ordered:
        box = r[0]
        dx = float(box[1][0]) - float(box[0][0])
        dy = float(box[1][1]) - float(box[0][1])
        if math.hypot(dx, dy) >= 30:
            ang = math.degrees(math.atan2(dy, dx))
            if -45.0 <= ang <= 45.0:
                angles.append(ang)
    skew = float(np.median(angles)) if angles else 0.0
    return lines, avg_conf, skew


def _score_ocr_read(lines: list[str], avg_conf: float, doc_hint: str = "") -> float:
    """Pontua a qualidade real de uma leitura OCR para escolher a melhor orientacao."""
    if not lines:
        return 0.0
    score = avg_conf * 10.0 + min(len(lines), 25) * 0.4
    joined = _norm(" ".join(lines))
    kw_hits = sum(1 for kw in _DOC_KEYWORDS if kw in joined)
    score += min(kw_hits, 8) * 3.0
    if extract_cpf(lines):
        score += 35.0
    nome, n_weight = extract_name_with_weight(lines, doc_hint)
    if nome:
        score += n_weight * 2.5
    return score


def ocr_jpg(path: Path) -> tuple[list[str], str]:
    """
    Executa OCR com contingencias completas de orientacao, inclinacao e contraste.
    Retorna (linhas, descricao_ajuste_aplicado).
    """
    doc_hint = path.stem
    with Image.open(path) as raw_img:
        base = ImageOps.exif_transpose(raw_img).convert("RGB")

        best_lines, best_conf, best_skew = _run_ocr_raw(base)
        best_score = _score_ocr_read(best_lines, best_conf, doc_hint)
        best_img = base
        best_tag = "0°"

        # Contingencia 1: testa 90/270/180 apenas se 0° nao estiver claramente legivel na orientacao correta
        has_cpf = bool(extract_cpf(best_lines))
        has_anchored_name = extract_name_with_weight(best_lines, doc_hint)[1] >= 7
        kw_hits_0 = sum(1 for kw in _DOC_KEYWORDS if kw in _norm(" ".join(best_lines)))
        clearly_upright = (has_cpf and has_anchored_name) or (kw_hits_0 >= 3 and best_conf >= 0.72)

        if not clearly_upright:
            best_rot_angle = 0
            best_rot_score = best_score
            for angle in (90, 270, 180):
                rot = base.rotate(angle, expand=True)
                # Testa orientacao em resolucao rapida (800px) para nao travar
                c_lines, c_conf, _ = _run_ocr_raw(rot, max_side=800)
                c_score = _score_ocr_read(c_lines, c_conf, doc_hint)
                if c_score > best_rot_score + 2.0:
                    best_rot_score = c_score
                    best_rot_angle = angle
                    if extract_cpf(c_lines) and extract_name_with_weight(c_lines, doc_hint)[1] >= 7:
                        break
            if best_rot_angle != 0:
                rot_full = base.rotate(best_rot_angle, expand=True)
                r_lines, r_conf, r_skew = _run_ocr_raw(rot_full, max_side=1200)
                r_score = _score_ocr_read(r_lines, r_conf, doc_hint)
                if r_score >= best_score:
                    best_score = r_score
                    best_lines = r_lines
                    best_conf = r_conf
                    best_skew = r_skew
                    best_img = rot_full
                    best_tag = f"{best_rot_angle}°"

        # Contingencia 2: auto-deskew se a foto estiver inclinada entre 4° e 35° e faltou CPF/Nome
        if 4.0 <= abs(best_skew) <= 35.0 and not (
            extract_cpf(best_lines) and extract_name_with_weight(best_lines, doc_hint)[1] >= 7
        ):
            deskewed = best_img.rotate(best_skew, expand=True, fillcolor=(255, 255, 255))
            d_lines, d_conf, _ = _run_ocr_raw(deskewed)
            d_score = _score_ocr_read(d_lines, d_conf, doc_hint)
            if d_score > best_score:
                best_score = d_score
                best_lines = d_lines
                best_conf = d_conf
                best_img = deskewed
                best_tag += f" + deskew({best_skew:+.1f}°)"

        # Contingencia 3: CLAHE + nitidez apenas se a imagem teve baixa confianca ou nao achou nem CPF nem Nome
        has_any_key = bool(extract_cpf(best_lines)) or (extract_name_with_weight(best_lines, doc_hint)[1] >= 7)
        if (not has_any_key or best_conf < 0.72) and len(best_lines) < 25:
            enhanced = _enhance_contrast(best_img)
            e_lines, e_conf, _ = _run_ocr_raw(enhanced)
            e_score = _score_ocr_read(e_lines, e_conf, doc_hint)
            if e_score > best_score:
                best_lines = e_lines
                best_tag += " + CLAHE"

        return best_lines, best_tag


# ----------------------------- Contingencia Digital (.html / .pdf) -------- #

def _read_html_lines(path: Path) -> list[str]:
    raw = path.read_text(encoding="utf-8", errors="ignore")
    raw = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</tr>|</div>|</li>|</td>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = html_lib.unescape(raw)
    return [re.sub(r"\s+", " ", ln).strip() for ln in raw.splitlines() if ln.strip()]


def _read_pdf_lines(path: Path) -> list[str]:
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        lines: list[str] = []
        for page in reader.pages[:4]:
            txt = page.extract_text() or ""
            for ln in txt.splitlines():
                ln = re.sub(r"\s+", " ", ln).strip()
                if ln:
                    lines.append(ln)
        return lines
    except Exception:
        return []


def _list_digital_fallback_files(pasta: str) -> list[Path]:
    folder = db.ACERVO_ROOT / (pasta or "")
    if not folder.is_dir():
        return []
    files = []
    for f in folder.rglob("*"):
        if not f.is_file() or "_DUPLICADOS" in f.parts:
            continue
        if f.suffix.lower() in (".html", ".htm", ".pdf"):
            files.append(f)
    # Prioriza Email/Proposta e Termo de Consentimento (tem nome digital exato)
    def _prio(p: Path) -> tuple[int, str]:
        low = _norm(p.stem)
        if "proposta" in low or "email" in low:
            return (0, low)
        if "consentimento" in low:
            return (1, low)
        if "contrato" in low:
            return (2, low)
        if "atestado" in low or "residencia" in low:
            return (3, low)
        return (4, low)
    files.sort(key=_prio)
    return files


# ----------------------------- Orquestracao ------------------------------- #

def _file_priority(path: Path) -> tuple[int, str]:
    low = _norm(path.stem)
    for idx, hint in enumerate(_PRIORITY_HINTS):
        if hint in low:
            return (idx, low)
    return (len(_PRIORITY_HINTS), low)


def list_client_jpgs(pasta: str) -> list[Path]:
    folder = db.ACERVO_ROOT / (pasta or "")
    if not folder.is_dir():
        return []
    files = []
    for f in folder.rglob("*"):
        if not f.is_file() or "_DUPLICADOS" in f.parts:
            continue
        if f.suffix.lower() not in IMAGE_EXTS:
            continue
        low = _norm(f.stem)
        if any(skip in low for skip in _SKIP_NAME_HINTS):
            continue
        files.append(f)
    files.sort(key=_file_priority)
    return files


def scrape_cliente_pasta(
    pasta: str,
    progress_cb: Optional[Callable[[str], None]] = None,
    use_digital_fallback: bool = True,
) -> ScrapedData:
    """
    Faz OCR nos .jpg da pasta do cliente com contingencias de angulo/contraste,
    usa fallback digital (.html/.pdf) quando faltam dados ou imagens,
    e consolida os resultados por votacao ponderada.
    """
    data = ScrapedData()
    jpgs = list_client_jpgs(pasta)

    cpf_votes: Counter[str] = Counter()
    nome_scores: Counter[str] = Counter()
    nome_max_weight: dict[str, int] = {}

    # 1) Leitura rapida de documentos digitais (.html / .pdf) como base/contingencia
    if use_digital_fallback:
        for doc in _list_digital_fallback_files(pasta):
            if progress_cb:
                progress_cb(f"Lendo texto digital: {doc.name}...")
            lines = _read_html_lines(doc) if doc.suffix.lower() in (".html", ".htm") else _read_pdf_lines(doc)
            if not lines:
                continue
            data.arquivos_lidos.append(doc.name)
            data.rotacoes_usadas[doc.name] = "texto digital"

            cpf = extract_cpf(lines)
            if cpf:
                cpf_votes[cpf] += 3

            nome, weight = extract_name_with_weight(lines, doc.stem, digital=True)
            if nome:
                nome_scores[nome] += weight
                nome_max_weight[nome] = max(nome_max_weight.get(nome, 0), weight)

            if not data.email:
                data.email = extract_email(lines)
            if not data.telefone:
                data.telefone = extract_phone(lines, doc.stem)
            if data.renda is None:
                data.renda = extract_renda(lines)

    # 2) OCR nos arquivos .jpg (com contingencias de rotacao, deskew e CLAHE)
    for jpg in jpgs:
        # Se ja temos CPF + Nome ancorado com alta confianca, evita OCR redundante
        if cpf_votes and any(w >= 10 for w in nome_max_weight.values()):
            break
        if progress_cb:
            progress_cb(f"Lendo {jpg.name}...")
        try:
            lines, tag = ocr_jpg(jpg)
        except Exception as exc:
            data.avisos.append(f"Falha ao ler {jpg.name}: {exc}")
            continue

        data.arquivos_lidos.append(jpg.name)
        data.rotacoes_usadas[jpg.name] = tag

        cpf = extract_cpf(lines)
        if cpf:
            cpf_votes[cpf] += 2

        nome, weight = extract_name_with_weight(lines, jpg.stem, digital=False)
        if nome:
            nome_scores[nome] += weight
            nome_max_weight[nome] = max(nome_max_weight.get(nome, 0), weight)

        if not data.email:
            data.email = extract_email(lines)
        if not data.telefone:
            data.telefone = extract_phone(lines, jpg.stem)
        if data.renda is None:
            data.renda = extract_renda(lines)

    if not data.arquivos_lidos:
        data.avisos.append("Nenhum arquivo legível (.jpg/.pdf/.html) encontrado na pasta.")
        return data

    # Consenso de CPF
    if cpf_votes:
        top_cpf, _ = cpf_votes.most_common(1)[0]
        data.cpf = top_cpf
        if len(cpf_votes) > 1:
            data.avisos.append(
                f"Mais de um CPF detectado ({', '.join(cpf_votes.keys())}); selecionado o mais confiável."
            )

    # Consenso de Nome
    best_name_weight = 0
    if nome_scores:
        top_nome, _ = nome_scores.most_common(1)[0]
        data.nome = top_nome
        best_name_weight = nome_max_weight.get(top_nome, 0)

    # Nivel de confianca geral
    if data.cpf and data.nome and best_name_weight >= 7:
        data.confianca = "alta"
    elif data.cpf or (data.nome and best_name_weight >= 7):
        data.confianca = "media"
    else:
        data.confianca = "baixa"
        if data.nome and best_name_weight < 7:
            data.avisos.append("Nome extraído sem rótulo explícito (confiança baixa); revise antes de salvar.")

    data.campos_encontrados = list(data.as_dict().keys())
    return data


def is_generic_name(nome: Optional[str], pasta: Optional[str]) -> bool:
    if not nome or not nome.strip():
        return True
    n = nome.strip().lower()
    if pasta and n == f"cliente {pasta}".lower():
        return True
    return n.startswith("cliente ") and n[8:].strip().isdigit()


def apply_scraped_to_cliente(
    cliente: dict,
    scraped: ScrapedData,
    overwrite: bool = False,
) -> dict:
    """Atualiza o cliente no banco com os dados extraidos e retorna os campos gravados."""
    updates: dict = {}
    if scraped.nome and (overwrite or is_suspect_or_generic_name(cliente.get("nome"), cliente.get("pasta"))):
        updates["nome"] = scraped.nome
    if scraped.cpf and (overwrite or not (cliente.get("cpf") or "").strip()):
        updates["cpf"] = scraped.cpf
    if scraped.telefone and (overwrite or not (cliente.get("telefone") or "").strip()):
        updates["telefone"] = scraped.telefone
    if scraped.email and (overwrite or not (cliente.get("email") or "").strip()):
        updates["email"] = scraped.email
    if scraped.renda is not None and (overwrite or not cliente.get("renda")):
        updates["renda"] = scraped.renda

    if updates:
        db.update_cliente(cliente["id"], **updates)
    return updates
