#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
desktop_app.py -- Aplicativo desktop nativo (CustomTkinter) de Gestao de Clientes.

Substitui a visao em planilha/CSV por uma interface desktop em lista (master-detail)
com classificacao por ID, Nome e CPF, conectado ao mesmo banco SQLite (gestao.db).
"""

from __future__ import annotations

import base64
import datetime as dt
import io
import os
import re
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import messagebox

sys.path.insert(0, str(Path(__file__).resolve().parent))

import customtkinter as ctk
import cv2
import numpy as np
from PIL import Image, ImageOps

import credito as cred
import db
import scraper
from ui import brl, data_br

# ----------------------------- Paleta & Tema ------------------------------ #

ctk.set_appearance_mode("light")
ctk.set_default_color_theme("green")

COLORS = {
    "sidebar_bg": "#0F172A",
    "sidebar_hover": "#1E293B",
    "sidebar_active": "#0F766E",
    "sidebar_text": "#E2E8F0",
    "sidebar_muted": "#94A3B8",
    "bg": "#F8FAFC",
    "card": "#FFFFFF",
    "card_hover": "#F1F5F9",
    "card_selected": "#F0FDFA",
    "border": "#E2E8F0",
    "border_selected": "#0F766E",
    "primary": "#0F766E",
    "primary_hover": "#115E59",
    "text": "#0F172A",
    "muted": "#64748B",
    "badge_ativo_bg": "#DCFCE7",
    "badge_ativo_fg": "#166534",
    "badge_quitado_bg": "#DBEAFE",
    "badge_quitado_fg": "#1E40AF",
    "badge_inativo_bg": "#F1F5F9",
    "badge_inativo_fg": "#475569",
    "badge_danger_bg": "#FEE2E2",
    "badge_danger_fg": "#991B1B",
    "badge_warn_bg": "#FEF3C7",
    "badge_warn_fg": "#92400E",
    "badge_id_bg": "#E2E8F0",
    "badge_id_fg": "#334155",
}


# ----------------------------- Helpers ------------------------------------ #

def _parse_float(val: str, default: float = 0.0) -> float:
    s = (val or "").strip().replace("R$", "").replace(" ", "")
    if not s:
        return default
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return default


def _parse_date(val: str) -> str | None:
    s = (val or "").strip()
    if not s:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _cpf_digits(cpf: str | None) -> str:
    return re.sub(r"\D", "", cpf or "")


def _status_colors(status: str) -> tuple[str, str]:
    st = (status or "").lower()
    if st == "ativo":
        return COLORS["badge_ativo_bg"], COLORS["badge_ativo_fg"]
    if st == "quitado":
        return COLORS["badge_quitado_bg"], COLORS["badge_quitado_fg"]
    if st in ("atrasada", "recusado"):
        return COLORS["badge_danger_bg"], COLORS["badge_danger_fg"]
    if st in ("revisar",):
        return COLORS["badge_warn_bg"], COLORS["badge_warn_fg"]
    if st in ("paga", "aprovado", "em dia"):
        return COLORS["badge_ativo_bg"], COLORS["badge_ativo_fg"]
    return COLORS["badge_inativo_bg"], COLORS["badge_inativo_fg"]


def _open_path(path: Path) -> None:
    if not path.exists():
        messagebox.showwarning("Caminho não encontrado", f"Não foi possível localizar:\n{path}")
        return
    try:
        os.startfile(str(path))
    except Exception as exc:
        messagebox.showerror("Erro ao abrir", str(exc))


def _bind_recursive(widget, sequence: str, callback) -> None:
    widget.bind(sequence, callback)
    for child in widget.winfo_children():
        _bind_recursive(child, sequence, callback)


# ----------------------------- Cache Base64 em Memoria -------------------- #

class DocPreviewCache:
    """Carrega e mantem em memoria (Base64) fotos de clientes e previews de documentos."""

    IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
    HTML_EXTS = {".html", ".htm", ".txt"}

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # (str(path), page) -> (base64_png_str, total_pages)
        self._img_b64: dict[tuple[str, int], tuple[str, int]] = {}
        # str(path) -> base64_utf8_text
        self._text_b64: dict[str, str] = {}
        # str(pasta_path) -> (base64_png_str | None, origem_label)
        self._photo_b64: dict[str, tuple[str | None, str]] = {}
        self._preloaded_dirs: set[str] = set()
        self._face_detector = None

    def _get_face_detector(self):
        if self._face_detector is None:
            model_path = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2023mar.onnx"
            if hasattr(cv2, "FaceDetectorYN") and model_path.is_file():
                self._face_detector = cv2.FaceDetectorYN.create(
                    str(model_path), "", (320, 320), score_threshold=0.55, nms_threshold=0.3, top_k=50
                )
            else:
                self._face_detector = False
        return self._face_detector if self._face_detector is not False else None

    def _crop_face_3x4(self, img: Image.Image) -> Image.Image | None:
        """Detecta o rosto com YuNet (testando 0/90/270/180 graus) e recorta apenas o rosto."""
        detector = self._get_face_detector()
        if detector is None:
            return None

        work = img.convert("RGB")
        work.thumbnail((1200, 1200), Image.Resampling.LANCZOS)

        best_crop: Image.Image | None = None
        best_score = 0.0

        for angle in (0, 90, 270, 180):
            cand = work if angle == 0 else work.rotate(angle, expand=True)
            bgr = cv2.cvtColor(np.array(cand), cv2.COLOR_RGB2BGR)
            h, w = bgr.shape[:2]
            with self._lock:
                detector.setInputSize((w, h))
                _, faces = detector.detect(bgr)
            if faces is not None and len(faces) > 0:
                # Escolhe o rosto com maior confianca
                top = max(faces, key=lambda f: float(f[14]))
                score = float(top[14])
                if score > best_score:
                    best_score = score
                    x, y, fw, fh = int(top[0]), int(top[1]), int(top[2]), int(top[3])
                    pad_x = int(fw * 0.35)
                    pad_top = int(fh * 0.40)
                    pad_bot = int(fh * 0.45)
                    x1 = max(0, x - pad_x)
                    y1 = max(0, y - pad_top)
                    x2 = min(w, x + fw + pad_x)
                    y2 = min(h, y + fh + pad_bot)
                    if x2 > x1 + 20 and y2 > y1 + 20:
                        best_crop = cand.crop((x1, y1, x2, y2))
                    if score >= 0.80:
                        break
        return best_crop

    def _pil_to_b64(self, img: Image.Image, max_dim: int = 480) -> str:
        out = img.convert("RGB")
        out.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        out.save(buf, format="PNG", optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")

    def find_client_photo(self, pasta_path: Path) -> Path | None:
        if not pasta_path.is_dir():
            return None
        imgs = [
            f for f in pasta_path.rglob("*")
            if f.is_file() and "_DUPLICADOS" not in f.parts and f.suffix.lower() in self.IMG_EXTS
        ]
        if not imgs:
            return None

        def _prio(p: Path) -> tuple[int, str]:
            low = p.stem.lower()
            if "foto cliente" in low or "foto_cliente" in low:
                return (0, low)
            if "selfie" in low:
                return (1, low)
            if "foto" in low:
                return (2, low)
            return (99, low)

        imgs.sort(key=_prio)
        return imgs[0] if _prio(imgs[0])[0] < 99 else None

    def get_client_photo_b64(self, pasta_path: Path) -> tuple[str | None, str]:
        """
        Retorna (base64_png, descricao_origem) da foto do cliente em memoria:
          1. Foto Cliente / Selfie direta
          2. Recorte automatico 3x4 do rosto dentro de RG Frente / CNH / Documento
          3. Fallback: miniatura do RG Frente / CNH caso o rosto nao seja detectado
        """
        key = str(pasta_path)
        with self._lock:
            cached = self._photo_b64.get(key)
        if cached is not None:
            return cached

        if not pasta_path.is_dir():
            return None, ""

        # 1) Foto dedicada (Foto Cliente / Selfie)
        direct = self.find_client_photo(pasta_path)
        if direct:
            b64, _ = self.get_image_b64(direct, page=0, max_dim=480)
            res = (b64, direct.name)
            with self._lock:
                self._photo_b64[key] = res
            return res

        # 2) Fallback: busca imagens de documentos de identificacao para recortar 3x4
        imgs = [
            f for f in pasta_path.rglob("*")
            if f.is_file() and "_DUPLICADOS" not in f.parts and f.suffix.lower() in self.IMG_EXTS
        ]
        if not imgs:
            res = (None, "")
            with self._lock:
                self._photo_b64[key] = res
            return res

        def _doc_prio(p: Path) -> tuple[int, str]:
            low = p.stem.lower()
            if "rg frente" in low:
                return (0, low)
            if "cnh" in low:
                return (1, low)
            if "rg" in low and "verso" not in low:
                return (2, low)
            if "documento" in low or "imagem digitalizada" in low:
                return (3, low)
            if "rg verso" in low:
                return (4, low)
            return (5, low)

        imgs.sort(key=_doc_prio)

        for img_path in imgs:
            try:
                with Image.open(img_path) as raw:
                    pil = ImageOps.exif_transpose(raw).convert("RGB")
                face = self._crop_face_3x4(pil)
                if face is not None:
                    b64 = self._pil_to_b64(face, max_dim=480)
                    res = (b64, f"Rosto recortado de {img_path.name}")
                    with self._lock:
                        self._photo_b64[key] = res
                    return res
            except Exception:
                continue

        # Se nenhum rosto foi encontrado, nao exibe documento inteiro no espaco da foto
        res = (None, "")
        with self._lock:
            self._photo_b64[key] = res
        return res

    def get_image_b64(self, path: Path, page: int = 0, max_dim: int = 1000) -> tuple[str | None, int]:
        key = (str(path), page)
        with self._lock:
            cached = self._img_b64.get(key)
        if cached is not None:
            return cached

        ext = path.suffix.lower()
        b64_str: str | None = None
        total_pages = 1

        try:
            if ext in self.IMG_EXTS:
                with Image.open(path) as raw:
                    img = ImageOps.exif_transpose(raw).convert("RGB")
                    img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    img.save(buf, format="PNG", optimize=True)
                    b64_str = base64.b64encode(buf.getvalue()).decode("ascii")
            elif ext == ".pdf":
                import pymupdf
                with pymupdf.open(str(path)) as doc:
                    total_pages = max(1, len(doc))
                    p_idx = max(0, min(page, total_pages - 1))
                    pix = doc[p_idx].get_pixmap(matrix=pymupdf.Matrix(1.4, 1.4), alpha=False)
                    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    img.save(buf, format="PNG", optimize=True)
                    b64_str = base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            return None, 1

        if b64_str is not None:
            with self._lock:
                self._img_b64[key] = (b64_str, total_pages)
        return b64_str, total_pages

    def get_text_b64(self, path: Path) -> str | None:
        key = str(path)
        with self._lock:
            cached = self._text_b64.get(key)
        if cached is not None:
            return cached
        try:
            if path.suffix.lower() in (".html", ".htm"):
                lines = scraper._read_html_lines(path)
                txt = "\n".join(lines)
            else:
                txt = path.read_text(encoding="utf-8", errors="ignore")
            b64_txt = base64.b64encode(txt.encode("utf-8")).decode("ascii")
            with self._lock:
                self._text_b64[key] = b64_txt
            return b64_txt
        except Exception:
            return None

    @staticmethod
    def b64_to_pil(b64_str: str) -> Image.Image:
        return Image.open(io.BytesIO(base64.b64decode(b64_str)))

    @staticmethod
    def b64_to_text(b64_str: str) -> str:
        return base64.b64decode(b64_str).decode("utf-8", errors="ignore")

    def preload_folder_async(self, pasta_path: Path) -> None:
        key = str(pasta_path)
        with self._lock:
            if key in self._preloaded_dirs:
                return
            self._preloaded_dirs.add(key)

        def _worker():
            if not pasta_path.is_dir():
                return
            self.get_client_photo_b64(pasta_path)
            files = sorted(
                (f for f in pasta_path.rglob("*") if f.is_file() and "_DUPLICADOS" not in f.parts),
                key=lambda f: f.name.casefold(),
            )
            for f in files:
                ext = f.suffix.lower()
                if ext in self.IMG_EXTS or ext == ".pdf":
                    self.get_image_b64(f, page=0)
                elif ext in self.HTML_EXTS:
                    self.get_text_b64(f)

        threading.Thread(target=_worker, daemon=True).start()


PREVIEW_CACHE = DocPreviewCache()


class ImageZoomDialog(ctk.CTkToplevel):
    """Visualizador ampliado em memoria Base64 com rotacao."""

    def __init__(self, master, title: str, b64_str: str, rotation: int = 0):
        super().__init__(master)
        self.title(title)
        self.geometry("820x700")
        self.configure(fg_color=COLORS["bg"])
        self.transient(master)
        self._b64 = b64_str
        self._rot = rotation
        self._ctk_img = None

        bar = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=0,
                           border_width=1, border_color=COLORS["border"])
        bar.pack(fill="x")
        ctk.CTkLabel(bar, text=title, font=ctk.CTkFont(size=13, weight="bold"),
                     text_color=COLORS["text"]).pack(side="left", padx=14, pady=8)
        ctk.CTkButton(bar, text="Fechar", width=80, height=28,
                      fg_color=COLORS["border"], text_color=COLORS["text"],
                      hover_color="#CBD5E1", command=self.destroy).pack(side="right", padx=10, pady=6)
        ctk.CTkButton(bar, text="Girar 90°", width=90, height=28,
                      fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
                      command=self._rotate).pack(side="right", padx=(0, 6), pady=6)

        self.scroll = ctk.CTkScrollableFrame(self, fg_color=COLORS["bg"])
        self.scroll.pack(fill="both", expand=True, padx=10, pady=10)
        self.lbl_img = ctk.CTkLabel(self.scroll, text="")
        self.lbl_img.pack(expand=True, pady=8)
        self._render()

    def _rotate(self) -> None:
        self._rot = (self._rot + 90) % 360
        self._render()

    def _render(self) -> None:
        pil = PREVIEW_CACHE.b64_to_pil(self._b64)
        if self._rot:
            pil = pil.rotate(-self._rot, expand=True)
        pil.thumbnail((760, 620), Image.Resampling.LANCZOS)
        self._ctk_img = ctk.CTkImage(light_image=pil, dark_image=pil, size=pil.size)
        self.lbl_img.configure(image=self._ctk_img)


# ----------------------------- Modais ------------------------------------- #

class AddParcelaDialog(ctk.CTkToplevel):
    def __init__(self, master, cliente_id: int, cliente_nome: str, on_saved):
        super().__init__(master)
        self.cliente_id = cliente_id
        self.on_saved = on_saved
        self.title(f"Adicionar parcela — {cliente_nome}")
        self.geometry("380x310")
        self.resizable(False, False)
        self.configure(fg_color=COLORS["bg"])
        self.transient(master)
        self.grab_set()

        card = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=12,
                            border_width=1, border_color=COLORS["border"])
        card.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(card, text="Nova parcela", font=ctk.CTkFont(size=16, weight="bold"),
                     text_color=COLORS["text"]).pack(anchor="w", padx=16, pady=(14, 10))

        ctk.CTkLabel(card, text="Competência (AAAA-MM)", text_color=COLORS["muted"],
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=16)
        self.ent_comp = ctk.CTkEntry(card)
        self.ent_comp.insert(0, dt.date.today().strftime("%Y-%m"))
        self.ent_comp.pack(fill="x", padx=16, pady=(2, 8))

        ctk.CTkLabel(card, text="Valor (R$)", text_color=COLORS["muted"],
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=16)
        self.ent_valor = ctk.CTkEntry(card, placeholder_text="Ex: 250,00")
        self.ent_valor.pack(fill="x", padx=16, pady=(2, 8))

        ctk.CTkLabel(card, text="Vencimento (DD/MM/AAAA)", text_color=COLORS["muted"],
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=16)
        self.ent_venc = ctk.CTkEntry(card)
        self.ent_venc.insert(0, dt.date.today().strftime("%d/%m/%Y"))
        self.ent_venc.pack(fill="x", padx=16, pady=(2, 14))

        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkButton(btns, text="Cancelar", fg_color=COLORS["border"],
                      text_color=COLORS["text"], hover_color="#CBD5E1",
                      width=100, command=self.destroy).pack(side="left")
        ctk.CTkButton(btns, text="Adicionar", fg_color=COLORS["primary"],
                      hover_color=COLORS["primary_hover"],
                      command=self._salvar).pack(side="right")

    def _salvar(self) -> None:
        valor = _parse_float(self.ent_valor.get(), 0.0)
        venc = _parse_date(self.ent_venc.get())
        comp = self.ent_comp.get().strip() or dt.date.today().strftime("%Y-%m")
        if valor <= 0:
            messagebox.showerror("Valor inválido", "Informe um valor maior que zero.", parent=self)
            return
        if not venc:
            messagebox.showerror("Data inválida", "Informe o vencimento no formato DD/MM/AAAA.", parent=self)
            return
        db.add_parcela(self.cliente_id, comp, valor, venc)
        self.on_saved()
        self.destroy()


class GerarParcelasDialog(ctk.CTkToplevel):
    def __init__(self, master, cliente_id: int, cliente_nome: str, on_saved):
        super().__init__(master)
        self.cliente_id = cliente_id
        self.on_saved = on_saved
        self.title(f"Gerar parcelas — {cliente_nome}")
        self.geometry("380x310")
        self.resizable(False, False)
        self.configure(fg_color=COLORS["bg"])
        self.transient(master)
        self.grab_set()

        card = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=12,
                            border_width=1, border_color=COLORS["border"])
        card.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(card, text="Gerar parcelas em lote", font=ctk.CTkFont(size=16, weight="bold"),
                     text_color=COLORS["text"]).pack(anchor="w", padx=16, pady=(14, 10))

        ctk.CTkLabel(card, text="Valor total (R$)", text_color=COLORS["muted"],
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=16)
        self.ent_total = ctk.CTkEntry(card, placeholder_text="Ex: 3000,00")
        self.ent_total.pack(fill="x", padx=16, pady=(2, 8))

        ctk.CTkLabel(card, text="Nº de parcelas", text_color=COLORS["muted"],
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=16)
        self.ent_n = ctk.CTkEntry(card)
        self.ent_n.insert(0, "12")
        self.ent_n.pack(fill="x", padx=16, pady=(2, 8))

        ctk.CTkLabel(card, text="Primeiro vencimento (DD/MM/AAAA)", text_color=COLORS["muted"],
                     font=ctk.CTkFont(size=12)).pack(anchor="w", padx=16)
        self.ent_venc = ctk.CTkEntry(card)
        self.ent_venc.insert(0, dt.date.today().strftime("%d/%m/%Y"))
        self.ent_venc.pack(fill="x", padx=16, pady=(2, 14))

        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkButton(btns, text="Cancelar", fg_color=COLORS["border"],
                      text_color=COLORS["text"], hover_color="#CBD5E1",
                      width=100, command=self.destroy).pack(side="left")
        ctk.CTkButton(btns, text="Gerar", fg_color=COLORS["primary"],
                      hover_color=COLORS["primary_hover"],
                      command=self._gerar).pack(side="right")

    def _gerar(self) -> None:
        total = _parse_float(self.ent_total.get(), 0.0)
        try:
            n = int(self.ent_n.get().strip())
        except ValueError:
            n = 0
        venc_iso = _parse_date(self.ent_venc.get())
        if total <= 0:
            messagebox.showerror("Valor inválido", "Informe um valor total maior que zero.", parent=self)
            return
        if n < 1 or n > 120:
            messagebox.showerror("Quantidade inválida", "Informe entre 1 e 120 parcelas.", parent=self)
            return
        if not venc_iso:
            messagebox.showerror("Data inválida", "Informe a data no formato DD/MM/AAAA.", parent=self)
            return
        qtd = db.gerar_parcelas(self.cliente_id, total, n, dt.date.fromisoformat(venc_iso))
        messagebox.showinfo("Sucesso", f"{qtd} parcelas geradas com sucesso.", parent=self)
        self.on_saved()
        self.destroy()


class ScraperBatchDialog(ctk.CTkToplevel):
    """Modal para extrair dados cadastrais (OCR) dos arquivos .jpg em lote."""

    def __init__(self, master, clientes: list[dict], on_done):
        super().__init__(master)
        self.clientes = clientes
        self.on_done = on_done
        self._cancel_event = threading.Event()
        self._running = False

        self.title("Extrair dados cadastrais dos .jpg (OCR)")
        self.geometry("620x470")
        self.resizable(False, False)
        self.configure(fg_color=COLORS["bg"])
        self.transient(master)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        card = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=12,
                            border_width=1, border_color=COLORS["border"])
        card.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            card, text="Extração automática de dados (.jpg)",
            font=ctk.CTkFont(size=17, weight="bold"),
            text_color=COLORS["text"],
        ).pack(anchor="w", padx=16, pady=(14, 2))
        ctk.CTkLabel(
            card,
            text="Lê os arquivos .jpg (RG, CNH, CPF, documentos) via OCR local e preenche Nome, CPF, Telefone, E-mail e Renda.",
            font=ctk.CTkFont(size=12), text_color=COLORS["muted"], wraplength=550, justify="left",
        ).pack(anchor="w", padx=16, pady=(0, 12))

        opts = ctk.CTkFrame(card, fg_color=COLORS["bg"], corner_radius=8)
        opts.pack(fill="x", padx=16, pady=(0, 10))

        self.seg_escopo = ctk.CTkSegmentedButton(
            opts,
            values=["Somente incompletos", "Todos da lista"],
            selected_color=COLORS["primary"],
            selected_hover_color=COLORS["primary_hover"],
        )
        self.seg_escopo.set("Somente incompletos")
        self.seg_escopo.pack(side="left", padx=10, pady=10)

        self.var_overwrite = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            opts, text="Sobrescrever campos já preenchidos",
            variable=self.var_overwrite,
            fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
        ).pack(side="right", padx=10, pady=10)

        self.lbl_status = ctk.CTkLabel(
            card, text="Pronto para iniciar.",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=COLORS["text"], anchor="w",
        )
        self.lbl_status.pack(fill="x", padx=16, pady=(4, 4))

        self.prog = ctk.CTkProgressBar(card, progress_color=COLORS["primary"], height=10)
        self.prog.set(0)
        self.prog.pack(fill="x", padx=16, pady=(0, 10))

        self.txt_log = ctk.CTkTextbox(
            card, height=190, border_width=1, border_color=COLORS["border"],
            font=ctk.CTkFont(family="Consolas", size=11),
        )
        self.txt_log.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        self.txt_log.configure(state="disabled")

        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.pack(fill="x", padx=16, pady=(0, 12))

        self.btn_cancel = ctk.CTkButton(
            btns, text="Fechar", width=110,
            fg_color=COLORS["border"], text_color=COLORS["text"],
            hover_color="#CBD5E1", command=self._on_close,
        )
        self.btn_cancel.pack(side="left")

        self.btn_start = ctk.CTkButton(
            btns, text="Iniciar extração", width=150,
            fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._start,
        )
        self.btn_start.pack(side="right")

    def _log(self, msg: str) -> None:
        def _append():
            if not self.winfo_exists():
                return
            self.txt_log.configure(state="normal")
            self.txt_log.insert("end", msg + "\n")
            self.txt_log.see("end")
            self.txt_log.configure(state="disabled")
        self.after(0, _append)

    def _set_progress(self, frac: float, text: str) -> None:
        def _upd():
            if not self.winfo_exists():
                return
            self.prog.set(max(0.0, min(1.0, frac)))
            self.lbl_status.configure(text=text)
        self.after(0, _upd)

    def _start(self) -> None:
        if self._running:
            return
        escopo = self.seg_escopo.get()
        overwrite = self.var_overwrite.get()

        if escopo == "Somente incompletos":
            alvos = [
                c for c in self.clientes
                if scraper.is_suspect_or_generic_name(c.get("nome"), c.get("pasta"))
                or not (c.get("cpf") or "").strip()
            ]
        else:
            alvos = list(self.clientes)

        if not alvos:
            messagebox.showinfo("Nada a processar", "Todos os clientes da lista já possuem nome e CPF preenchidos.", parent=self)
            return

        self._running = True
        self._cancel_event.clear()
        self.btn_start.configure(state="disabled", text="Extraindo...")
        self.btn_cancel.configure(text="Cancelar")
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")

        threading.Thread(
            target=self._worker, args=(alvos, overwrite), daemon=True,
        ).start()

    def _worker(self, alvos: list[dict], overwrite: bool) -> None:
        total = len(alvos)
        atualizados = 0
        self._log(f"Iniciando OCR em {total} cliente(s)...")
        self._set_progress(0.0, "Carregando motor OCR...")

        try:
            scraper.get_ocr_engine()
        except Exception as exc:
            self._log(f"[ERRO] Falha ao carregar OCR: {exc}")
            self._finish(atualizados, total, cancelled=True)
            return

        for idx, cli in enumerate(alvos, start=1):
            if self._cancel_event.is_set():
                self._log("Extração cancelada pelo usuário.")
                self._finish(atualizados, total, cancelled=True)
                return

            self._set_progress((idx - 1) / total, f"Processando {idx}/{total} — Pasta {cli['pasta']}...")
            try:
                scraped = scraper.scrape_cliente_pasta(cli["pasta"])
                gravados = scraper.apply_scraped_to_cliente(cli, scraped, overwrite=overwrite)
                conf_tag = f"[{scraped.confianca.upper()}]"
                if gravados:
                    atualizados += 1
                    resumo = ", ".join(f"{k}={v}" for k, v in gravados.items())
                    self._log(f"#{cli['id']:03d} ({cli['pasta']}) {conf_tag} -> OK: {resumo}")
                elif not scraped.arquivos_lidos:
                    self._log(f"#{cli['id']:03d} ({cli['pasta']}) -> sem arquivos legíveis")
                else:
                    self._log(f"#{cli['id']:03d} ({cli['pasta']}) {conf_tag} -> nenhum dado novo ({len(scraped.arquivos_lidos)} arq. lidos)")
                for aviso in scraped.avisos:
                    self._log(f"      ! {aviso}")
            except Exception as exc:
                self._log(f"#{cli['id']:03d} ({cli['pasta']}) -> erro: {exc}")

            self._set_progress(idx / total, f"Concluído {idx}/{total}")

        self._finish(atualizados, total, cancelled=False)

    def _finish(self, atualizados: int, total: int, cancelled: bool) -> None:
        def _done():
            self._running = False
            if not self.winfo_exists():
                return
            self.btn_start.configure(state="normal", text="Iniciar extração")
            self.btn_cancel.configure(text="Fechar")
            status = "Cancelado" if cancelled else "Concluído"
            self.lbl_status.configure(text=f"{status}: {atualizados} de {total} cliente(s) atualizados.")
            self.on_done()
        self.after(0, _done)

    def _on_close(self) -> None:
        if self._running:
            self._cancel_event.set()
            self.lbl_status.configure(text="Cancelando após o arquivo atual...")
        else:
            self.destroy()


# ----------------------------- Tela Clientes ------------------------------ #

class ClientesView(ctk.CTkFrame):
    """Visao principal em lista (master-detail) com classificacao por ID, Nome e CPF."""

    def __init__(self, master):
        super().__init__(master, fg_color=COLORS["bg"])
        self.clientes: list[dict] = []
        self.selected_id: int | None = None
        self.sort_by: str = "ID"
        self.sort_asc: bool = True
        self._search_after_id: str | None = None
        self._row_widgets: dict[int, ctk.CTkFrame] = {}

        self._build_ui()
        self.refresh_list()

    def _build_ui(self) -> None:
        # Cabecalho
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(20, 10))

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.pack(side="left")
        ctk.CTkLabel(
            title_box, text="Clientes",
            font=ctk.CTkFont(size=24, weight="bold"),
            text_color=COLORS["text"],
        ).pack(side="left")

        self.lbl_count = ctk.CTkLabel(
            title_box, text="0 clientes",
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color=COLORS["badge_id_bg"], text_color=COLORS["badge_id_fg"],
            corner_radius=12, padx=10, pady=3,
        )
        self.lbl_count.pack(side="left", padx=(12, 0))

        ctk.CTkButton(
            header, text="Atualizar", width=100, height=32,
            fg_color=COLORS["card"], text_color=COLORS["text"],
            border_width=1, border_color=COLORS["border"],
            hover_color=COLORS["card_hover"],
            command=self.refresh_list,
        ).pack(side="right")

        ctk.CTkButton(
            header, text="Scrap .jpg (Lote)", width=140, height=32,
            fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._open_batch_scraper,
        ).pack(side="right", padx=(0, 8))

        # Barra de filtros e classificacao
        toolbar = ctk.CTkFrame(
            self, fg_color=COLORS["card"], corner_radius=12,
            border_width=1, border_color=COLORS["border"],
        )
        toolbar.pack(fill="x", padx=24, pady=(0, 14))

        top_row = ctk.CTkFrame(toolbar, fg_color="transparent")
        top_row.pack(fill="x", padx=14, pady=(12, 8))

        self.ent_busca = ctk.CTkEntry(
            top_row,
            placeholder_text="Buscar por ID, nome, CPF ou número da pasta...",
            height=36,
        )
        self.ent_busca.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.ent_busca.bind("<KeyRelease>", self._on_search_change)

        self.seg_status = ctk.CTkSegmentedButton(
            top_row,
            values=["Todos", "Ativo", "Quitado", "Inativo"],
            command=lambda _v: self.refresh_list(),
            selected_color=COLORS["primary"],
            selected_hover_color=COLORS["primary_hover"],
            height=36,
        )
        self.seg_status.set("Todos")
        self.seg_status.pack(side="right")

        # Linha de classificacao: ID, Nome, CPF + ordem
        sort_row = ctk.CTkFrame(toolbar, fg_color="transparent")
        sort_row.pack(fill="x", padx=14, pady=(0, 12))

        ctk.CTkLabel(
            sort_row, text="Classificar por:",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=COLORS["muted"],
        ).pack(side="left", padx=(0, 8))

        self.seg_sort = ctk.CTkSegmentedButton(
            sort_row,
            values=["ID", "Nome", "CPF"],
            command=self._on_sort_change,
            selected_color=COLORS["primary"],
            selected_hover_color=COLORS["primary_hover"],
            height=30,
        )
        self.seg_sort.set("ID")
        self.seg_sort.pack(side="left")

        self.btn_dir = ctk.CTkButton(
            sort_row, text="↑ Crescente", width=115, height=30,
            fg_color=COLORS["bg"], text_color=COLORS["text"],
            border_width=1, border_color=COLORS["border"],
            hover_color=COLORS["card_hover"],
            command=self._toggle_sort_dir,
        )
        self.btn_dir.pack(side="left", padx=(10, 0))

        self.lbl_sort_info = ctk.CTkLabel(
            sort_row, text="Clique em um cliente da lista para abrir o cadastro, documentos e pagamentos.",
            font=ctk.CTkFont(size=12), text_color=COLORS["muted"],
        )
        self.lbl_sort_info.pack(side="right")

        # Area principal dividida (Master-Detail)
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=(0, 20))
        body.grid_columnconfigure(0, weight=5, uniform="split")
        body.grid_columnconfigure(1, weight=7, uniform="split")
        body.grid_rowconfigure(0, weight=1)

        # Painel esquerdo: Lista de clientes
        left_wrap = ctk.CTkFrame(
            body, fg_color=COLORS["card"], corner_radius=12,
            border_width=1, border_color=COLORS["border"],
        )
        left_wrap.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

        self.list_frame = ctk.CTkScrollableFrame(
            left_wrap, fg_color="transparent", corner_radius=0,
        )
        self.list_frame.pack(fill="both", expand=True, padx=6, pady=6)

        # Painel direito: Detalhes do cliente
        self.detail_wrap = ctk.CTkFrame(
            body, fg_color=COLORS["card"], corner_radius=12,
            border_width=1, border_color=COLORS["border"],
        )
        self.detail_wrap.grid(row=0, column=1, sticky="nsew")

        self._render_empty_detail()

    def _open_batch_scraper(self) -> None:
        ScraperBatchDialog(self, self.clientes, self.refresh_list)

    def _on_search_change(self, _event=None) -> None:
        if self._search_after_id:
            self.after_cancel(self._search_after_id)
        self._search_after_id = self.after(180, self.refresh_list)

    def _on_sort_change(self, value: str) -> None:
        self.sort_by = value
        self.refresh_list()

    def _toggle_sort_dir(self) -> None:
        self.sort_asc = not self.sort_asc
        self.btn_dir.configure(text="↑ Crescente" if self.sort_asc else "↓ Decrescente")
        self.refresh_list()

    def _sort_clientes(self, items: list[dict]) -> list[dict]:
        reverse = not self.sort_asc
        if self.sort_by == "ID":
            return sorted(items, key=lambda c: int(c["id"]), reverse=reverse)
        if self.sort_by == "Nome":
            return sorted(items, key=lambda c: (c["nome"] or "").casefold(), reverse=reverse)
        if self.sort_by == "CPF":
            # CPFs preenchidos primeiro quando crescente; vazios sempre agrupados no fim
            filled = [c for c in items if _cpf_digits(c.get("cpf"))]
            empty = [c for c in items if not _cpf_digits(c.get("cpf"))]
            filled.sort(key=lambda c: _cpf_digits(c.get("cpf")), reverse=reverse)
            empty.sort(key=lambda c: int(c["id"]))
            return filled + empty
        return items

    def refresh_list(self) -> None:
        busca = self.ent_busca.get().strip()
        status_map = {"Todos": "todos", "Ativo": "ativo", "Quitado": "quitado", "Inativo": "inativo"}
        status = status_map.get(self.seg_status.get(), "todos")

        raw = db.list_clientes(search=busca, status=status)
        self.clientes = self._sort_clientes(raw)

        qtd = len(self.clientes)
        self.lbl_count.configure(text=f"{qtd} cliente" if qtd == 1 else f"{qtd} clientes")

        for child in self.list_frame.winfo_children():
            child.destroy()
        self._row_widgets.clear()

        if not self.clientes:
            ctk.CTkLabel(
                self.list_frame,
                text="Nenhum cliente encontrado para os filtros atuais.",
                text_color=COLORS["muted"],
                font=ctk.CTkFont(size=13),
            ).pack(pady=40)
            self.selected_id = None
            self._render_empty_detail()
            return

        for cli in self.clientes:
            self._create_client_row(cli)

        # Mantem selecao atual se ainda existir na lista, ou seleciona o primeiro
        ids = [c["id"] for c in self.clientes]
        if self.selected_id in ids:
            self.select_cliente(self.selected_id)
        else:
            self.select_cliente(ids[0])

    def _create_client_row(self, cli: dict) -> None:
        cid = cli["id"]
        is_sel = cid == self.selected_id
        bg = COLORS["card_selected"] if is_sel else COLORS["card"]
        bd = COLORS["border_selected"] if is_sel else COLORS["border"]

        card = tk.Frame(
            self.list_frame,
            bg=bg,
            highlightbackground=bd,
            highlightcolor=bd,
            highlightthickness=2 if is_sel else 1,
            cursor="hand2",
        )
        card.pack(fill="x", padx=4, pady=4)
        self._row_widgets[cid] = card

        # Linha 1: #ID + Nome + Status
        r1 = tk.Frame(card, bg=bg)
        r1.pack(fill="x", padx=10, pady=(8, 2))

        tk.Label(
            r1, text=f"#{cid:03d}",
            font=("Segoe UI", 9, "bold"),
            bg=COLORS["badge_id_bg"], fg=COLORS["badge_id_fg"],
            padx=6, pady=1,
        ).pack(side="left")

        tk.Label(
            r1, text=cli["nome"] or f"Cliente {cli['pasta']}",
            font=("Segoe UI", 10, "bold"),
            bg=bg, fg=COLORS["text"], anchor="w",
        ).pack(side="left", padx=(8, 6), fill="x", expand=True)

        st_bg, st_fg = _status_colors(cli["status"])
        tk.Label(
            r1, text=cli["status"].upper(),
            font=("Segoe UI", 8, "bold"),
            bg=st_bg, fg=st_fg,
            padx=6, pady=1,
        ).pack(side="right")

        # Linha 2: CPF e Pasta
        cpf_txt = cli["cpf"].strip() if cli.get("cpf") else "Sem CPF"
        pasta_txt = cli["pasta"] or "-"
        r2 = tk.Frame(card, bg=bg)
        r2.pack(fill="x", padx=10, pady=(1, 1))
        tk.Label(
            r2, text=f"CPF: {cpf_txt}   ·   Pasta: {pasta_txt}",
            font=("Segoe UI", 9),
            bg=bg, fg=COLORS["muted"], anchor="w",
        ).pack(side="left")

        # Linha 3: Resumo rapido (Docs, Parcelas, Em aberto, Atrasadas)
        r3 = tk.Frame(card, bg=bg)
        r3.pack(fill="x", padx=10, pady=(1, 8))

        docs_str = f"Docs {cli['docs']['presentes']}/{cli['docs']['total']}"
        aberto_str = f"Em aberto: {brl(cli['valor_aberto'])}"
        tk.Label(
            r3, text=f"{docs_str}   ·   {cli['n_parcelas']} parc.   ·   {aberto_str}",
            font=("Segoe UI", 8),
            bg=bg, fg=COLORS["muted"], anchor="w",
        ).pack(side="left")

        if cli["n_atrasadas"] > 0:
            tk.Label(
                r3, text=f"{cli['n_atrasadas']} atrasada(s)",
                font=("Segoe UI", 8, "bold"),
                bg=COLORS["badge_danger_bg"], fg=COLORS["badge_danger_fg"],
                padx=5, pady=1,
            ).pack(side="right")

        _bind_recursive(card, "<Button-1>", lambda _e, target_id=cid: self.select_cliente(target_id))

    def _paint_row(self, card: tk.Frame, selected: bool) -> None:
        bg = COLORS["card_selected"] if selected else COLORS["card"]
        bd = COLORS["border_selected"] if selected else COLORS["border"]
        card.configure(bg=bg, highlightbackground=bd, highlightcolor=bd,
                       highlightthickness=2 if selected else 1)
        for row in card.winfo_children():
            if isinstance(row, tk.Frame):
                row.configure(bg=bg)
                for w in row.winfo_children():
                    if isinstance(w, tk.Label) and w.cget("bg") in (COLORS["card"], COLORS["card_selected"]):
                        w.configure(bg=bg)

    def select_cliente(self, cliente_id: int) -> None:
        self.selected_id = cliente_id
        for cid, card in self._row_widgets.items():
            self._paint_row(card, cid == cliente_id)

        cli = next((c for c in self.clientes if c["id"] == cliente_id), None)
        if cli:
            self._render_detail(cli)
        else:
            self._render_empty_detail()

    def _render_empty_detail(self) -> None:
        for child in self.detail_wrap.winfo_children():
            child.destroy()
        ctk.CTkLabel(
            self.detail_wrap,
            text="Selecione um cliente na lista ao lado.",
            font=ctk.CTkFont(size=14),
            text_color=COLORS["muted"],
        ).pack(expand=True)

    def _render_detail(self, cli: dict) -> None:
        for child in self.detail_wrap.winfo_children():
            child.destroy()

        cid = cli["id"]
        pasta_path = db.ACERVO_ROOT / (cli["pasta"] or "")
        # Pre-carrega foto e previews dos documentos desta pasta em memoria Base64
        PREVIEW_CACHE.preload_folder_async(pasta_path)

        # Cabecalho do cliente selecionado
        head = ctk.CTkFrame(self.detail_wrap, fg_color="transparent")
        head.pack(fill="x", padx=18, pady=(16, 10))

        left_h = ctk.CTkFrame(head, fg_color="transparent")
        left_h.pack(side="left", fill="x", expand=True)

        ctk.CTkLabel(
            left_h, text=f"#{cid:03d}  ·  {cli['nome']}",
            font=ctk.CTkFont(size=19, weight="bold"),
            text_color=COLORS["text"], anchor="w",
        ).pack(anchor="w")

        cpf_lbl = cli["cpf"] or "Sem CPF"
        ctk.CTkLabel(
            left_h, text=f"CPF: {cpf_lbl}  ·  Pasta: {cli['pasta']}  ·  Status: {cli['status']}",
            font=ctk.CTkFont(size=12),
            text_color=COLORS["muted"], anchor="w",
        ).pack(anchor="w", pady=(2, 0))

        ctk.CTkButton(
            head, text="Abrir pasta", width=110, height=32,
            fg_color=COLORS["bg"], text_color=COLORS["text"],
            border_width=1, border_color=COLORS["border"],
            hover_color=COLORS["card_hover"],
            command=lambda p=pasta_path: _open_path(p),
        ).pack(side="right", anchor="n")

        # Abas de detalhes
        tabs = ctk.CTkTabview(
            self.detail_wrap,
            fg_color="transparent",
            segmented_button_selected_color=COLORS["primary"],
            segmented_button_selected_hover_color=COLORS["primary_hover"],
        )
        tabs.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        tab_dados = tabs.add("Dados cadastrais")
        tab_docs = tabs.add("Documentos")
        tab_pag = tabs.add("Pagamentos")

        self._build_tab_dados(tab_dados, cli, pasta_path)
        self._build_tab_docs(tab_docs, cli, pasta_path)
        self._build_tab_pagamentos(tab_pag, cli)

    def _build_tab_dados(self, parent, cli: dict, pasta_path: Path) -> None:
        scroll = ctk.CTkScrollableFrame(parent, fg_color="transparent")
        scroll.pack(fill="both", expand=True)
        scroll.grid_columnconfigure(0, weight=1)
        scroll.grid_columnconfigure(1, weight=1)

        # Card com foto do cliente (carregada em memoria Base64)
        photo_card = ctk.CTkFrame(
            scroll, fg_color=COLORS["bg"], corner_radius=10,
            border_width=1, border_color=COLORS["border"],
        )
        photo_card.grid(row=0, column=0, columnspan=2, sticky="ew", padx=6, pady=(4, 10))

        photo_box = ctk.CTkFrame(
            photo_card, width=104, height=116, corner_radius=8,
            fg_color=COLORS["card"], border_width=1, border_color=COLORS["border"],
        )
        photo_box.pack(side="left", padx=12, pady=10)
        photo_box.pack_propagate(False)

        photo_b64, photo_origin = PREVIEW_CACHE.get_client_photo_b64(pasta_path)

        if photo_b64:
            pil_photo = PREVIEW_CACHE.b64_to_pil(photo_b64)
            pil_photo.thumbnail((96, 108), Image.Resampling.LANCZOS)
            ctk_photo = ctk.CTkImage(light_image=pil_photo, dark_image=pil_photo, size=pil_photo.size)
            lbl_photo = ctk.CTkLabel(photo_box, text="", image=ctk_photo, cursor="hand2")
            lbl_photo._img_ref = ctk_photo  # mantem referencia em memoria
            lbl_photo.pack(expand=True)
            lbl_photo.bind(
                "<Button-1>",
                lambda _e, t=photo_origin, b=photo_b64: ImageZoomDialog(self, f"Foto — {cli['nome']} ({t})", b),
            )
        else:
            ctk.CTkLabel(
                photo_box, text="Sem foto",
                font=ctk.CTkFont(size=11), text_color=COLORS["muted"],
            ).pack(expand=True)

        meta = ctk.CTkFrame(photo_card, fg_color="transparent")
        meta.pack(side="left", fill="both", expand=True, padx=(4, 12), pady=10)
        ctk.CTkLabel(
            meta, text=cli["nome"] or f"Cliente {cli['pasta']}",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=COLORS["text"], anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            meta,
            text=f"ID #{cli['id']:03d}  ·  Pasta {cli['pasta']}  ·  Dossiê {cli['docs']['presentes']}/{cli['docs']['total']} docs",
            font=ctk.CTkFont(size=12), text_color=COLORS["muted"], anchor="w",
        ).pack(anchor="w", pady=(2, 2))

        if photo_b64:
            ctk.CTkLabel(
                meta, text=photo_origin,
                font=ctk.CTkFont(size=11), text_color=COLORS["muted"], anchor="w",
            ).pack(anchor="w", pady=(0, 4))
            ctk.CTkButton(
                meta, text="Ampliar foto", width=110, height=28,
                fg_color=COLORS["card"], text_color=COLORS["text"],
                border_width=1, border_color=COLORS["border"],
                hover_color=COLORS["card_hover"],
                command=lambda t=photo_origin, b=photo_b64: ImageZoomDialog(
                    self, f"Foto — {cli['nome']} ({t})", b
                ),
            ).pack(anchor="w")
        else:
            ctk.CTkLabel(
                meta, text="Nenhuma imagem encontrada na pasta (somente PDFs ou pasta vazia).",
                font=ctk.CTkFont(size=11), text_color=COLORS["muted"],
            ).pack(anchor="w", pady=(4, 0))

        def add_field(row: int, col: int, label: str, value: str, placeholder: str = ""):
            box = ctk.CTkFrame(scroll, fg_color="transparent")
            box.grid(row=row, column=col, sticky="ew", padx=6, pady=6)
            ctk.CTkLabel(box, text=label, font=ctk.CTkFont(size=12, weight="bold"),
                         text_color=COLORS["muted"]).pack(anchor="w")
            ent = ctk.CTkEntry(box, height=34, placeholder_text=placeholder)
            if value:
                ent.insert(0, value)
            ent.pack(fill="x", pady=(3, 0))
            return ent

        ent_nome = add_field(1, 0, "Nome", cli["nome"] or "")
        ent_cpf = add_field(1, 1, "CPF", cli["cpf"] or "", "000.000.000-00")
        ent_tel = add_field(2, 0, "Telefone", cli["telefone"] or "", "(00) 00000-0000")
        ent_email = add_field(2, 1, "E-mail", cli["email"] or "", "email@exemplo.com")
        ent_renda = add_field(
            3, 0, "Renda mensal (R$)",
            f"{cli['renda']:.2f}".replace(".", ",") if cli.get("renda") else "",
            "0,00",
        )

        st_box = ctk.CTkFrame(scroll, fg_color="transparent")
        st_box.grid(row=3, column=1, sticky="ew", padx=6, pady=6)
        ctk.CTkLabel(st_box, text="Status", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=COLORS["muted"]).pack(anchor="w")
        cmb_status = ctk.CTkOptionMenu(
            st_box, values=["ativo", "quitado", "inativo"], height=34,
            fg_color=COLORS["primary"], button_color=COLORS["primary_hover"],
        )
        cmb_status.set(cli["status"] if cli["status"] in ("ativo", "quitado", "inativo") else "ativo")
        cmb_status.pack(fill="x", pady=(3, 0))

        obs_box = ctk.CTkFrame(scroll, fg_color="transparent")
        obs_box.grid(row=4, column=0, columnspan=2, sticky="ew", padx=6, pady=6)
        ctk.CTkLabel(obs_box, text="Observações", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=COLORS["muted"]).pack(anchor="w")
        txt_obs = ctk.CTkTextbox(obs_box, height=78, border_width=1, border_color=COLORS["border"])
        if cli.get("obs"):
            txt_obs.insert("1.0", cli["obs"])
        txt_obs.pack(fill="x", pady=(3, 0))

        def salvar():
            renda_val = _parse_float(ent_renda.get(), 0.0)
            db.update_cliente(
                cli["id"],
                nome=ent_nome.get().strip(),
                cpf=ent_cpf.get().strip(),
                telefone=ent_tel.get().strip(),
                email=ent_email.get().strip(),
                renda=renda_val if renda_val > 0 else None,
                status=cmb_status.get(),
                obs=txt_obs.get("1.0", "end").strip(),
            )
            messagebox.showinfo("Salvo", "Dados do cliente atualizados com sucesso.")
            self.refresh_list()

        def _set_entry(ent: ctk.CTkEntry, val: str):
            ent.delete(0, "end")
            ent.insert(0, val)

        def extrair_jpg():
            btn_scrap.configure(state="disabled", text="Lendo .jpg...")
            lbl_scrap.configure(text="Executando OCR nos arquivos .jpg da pasta...",
                                text_color=COLORS["muted"])

            def _run():
                try:
                    res = scraper.scrape_cliente_pasta(cli["pasta"])
                    err = None
                except Exception as exc:
                    res = None
                    err = str(exc)

                def _apply():
                    if not btn_scrap.winfo_exists():
                        return
                    btn_scrap.configure(state="normal", text="Extrair dos .jpg")
                    if err:
                        lbl_scrap.configure(text=f"Erro no OCR: {err}",
                                            text_color=COLORS["badge_danger_fg"])
                        return
                    if not res or not res.arquivos_lidos:
                        lbl_scrap.configure(text="Nenhum arquivo .jpg encontrado nesta pasta.",
                                            text_color=COLORS["badge_warn_fg"])
                        return

                    preenchidos = []
                    if res.nome and (scraper.is_suspect_or_generic_name(ent_nome.get(), cli["pasta"]) or not ent_nome.get().strip()):
                        _set_entry(ent_nome, res.nome)
                        preenchidos.append("Nome")
                    if res.cpf and not ent_cpf.get().strip():
                        _set_entry(ent_cpf, res.cpf)
                        preenchidos.append("CPF")
                    if res.telefone and not ent_tel.get().strip():
                        _set_entry(ent_tel, res.telefone)
                        preenchidos.append("Telefone")
                    if res.email and not ent_email.get().strip():
                        _set_entry(ent_email, res.email)
                        preenchidos.append("E-mail")
                    if res.renda is not None and not ent_renda.get().strip():
                        _set_entry(ent_renda, f"{res.renda:.2f}".replace(".", ","))
                        preenchidos.append("Renda")

                    aviso_txt = f" | Aviso: {res.avisos[0]}" if res.avisos else ""
                    if preenchidos:
                        lbl_scrap.configure(
                            text=f"[{res.confianca.upper()}] Preenchido ({len(res.arquivos_lidos)} arq.): {', '.join(preenchidos)}. Revise e clique em Salvar.{aviso_txt}",
                            text_color=COLORS["primary"] if res.confianca != "baixa" else COLORS["badge_warn_fg"],
                        )
                    else:
                        encontrados = ", ".join(res.campos_encontrados) if res.campos_encontrados else "nenhum"
                        lbl_scrap.configure(
                            text=f"[{res.confianca.upper()}] Lidos {len(res.arquivos_lidos)} arq. (encontrado: {encontrados}; campos já preenchidos).{aviso_txt}",
                            text_color=COLORS["muted"],
                        )

                self.after(0, _apply)

            threading.Thread(target=_run, daemon=True).start()

        actions = ctk.CTkFrame(scroll, fg_color="transparent")
        actions.grid(row=5, column=0, columnspan=2, sticky="ew", padx=6, pady=(12, 4))

        btn_scrap = ctk.CTkButton(
            actions, text="Extrair dos .jpg", height=38, width=155,
            fg_color=COLORS["bg"], text_color=COLORS["primary"],
            border_width=1.5, border_color=COLORS["primary"],
            hover_color=COLORS["card_selected"],
            font=ctk.CTkFont(size=13, weight="bold"),
            command=extrair_jpg,
        )
        btn_scrap.pack(side="left")

        ctk.CTkButton(
            actions, text="Salvar alterações", height=38,
            fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
            font=ctk.CTkFont(size=13, weight="bold"),
            command=salvar,
        ).pack(side="right")

        lbl_scrap = ctk.CTkLabel(
            scroll, text="", font=ctk.CTkFont(size=11),
            text_color=COLORS["muted"], anchor="w", wraplength=520, justify="left",
        )
        lbl_scrap.grid(row=6, column=0, columnspan=2, sticky="ew", padx=6, pady=(2, 6))

    def _build_tab_docs(self, parent, cli: dict, pasta_path: Path) -> None:
        docs = cli["docs"]
        top = ctk.CTkFrame(parent, fg_color="transparent")
        top.pack(fill="x", padx=6, pady=(4, 8))

        ctk.CTkLabel(
            top,
            text=f"Dossiê: {docs['presentes']}/{docs['total']} documentos ({docs['score']*100:.0f}%)",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=COLORS["text"],
        ).pack(side="left")

        prog = ctk.CTkProgressBar(top, progress_color=COLORS["primary"], height=9, width=180)
        prog.set(docs["score"])
        prog.pack(side="right", pady=4)

        if not pasta_path.is_dir():
            ctk.CTkLabel(
                parent, text=f"Pasta não encontrada: {pasta_path}",
                text_color=COLORS["muted"],
            ).pack(pady=24)
            return

        arquivos = sorted(
            (f for f in pasta_path.rglob("*") if f.is_file() and "_DUPLICADOS" not in f.parts),
            key=lambda f: f.name.casefold(),
        )
        if not arquivos:
            ctk.CTkLabel(parent, text="Nenhum documento encontrado na pasta.",
                         text_color=COLORS["muted"]).pack(pady=24)
            return

        # Layout dividido: lista de documentos a esquerda + preview Base64 a direita
        split = ctk.CTkFrame(parent, fg_color="transparent")
        split.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        split.grid_columnconfigure(0, weight=4, uniform="docsplit")
        split.grid_columnconfigure(1, weight=7, uniform="docsplit")
        split.grid_rowconfigure(0, weight=1)

        files_box = ctk.CTkScrollableFrame(
            split, fg_color=COLORS["bg"], corner_radius=8,
            border_width=1, border_color=COLORS["border"],
        )
        files_box.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        preview_card = ctk.CTkFrame(
            split, fg_color=COLORS["bg"], corner_radius=8,
            border_width=1, border_color=COLORS["border"],
        )
        preview_card.grid(row=0, column=1, sticky="nsew")

        # Barra de controles do preview
        pbar = ctk.CTkFrame(preview_card, fg_color=COLORS["card"], corner_radius=0,
                            border_width=1, border_color=COLORS["border"])
        pbar.pack(fill="x")

        lbl_doc_name = ctk.CTkLabel(
            pbar, text="Preview", font=ctk.CTkFont(size=11, weight="bold"),
            text_color=COLORS["text"], anchor="w",
        )
        lbl_doc_name.pack(side="left", padx=8, pady=6, fill="x", expand=True)

        state: dict = {
            "path": None,
            "page": 0,
            "total_pages": 1,
            "rot": 0,
            "b64": None,
            "img_ref": None,
        }

        btn_open_ext = ctk.CTkButton(
            pbar, text="Abrir", width=54, height=24,
            fg_color=COLORS["bg"], text_color=COLORS["text"],
            border_width=1, border_color=COLORS["border"],
            hover_color=COLORS["card_hover"],
            command=lambda: _open_path(state["path"]) if state["path"] else None,
        )
        btn_open_ext.pack(side="right", padx=(4, 6), pady=5)

        btn_zoom = ctk.CTkButton(
            pbar, text="Ampliar", width=62, height=24,
            fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
            command=lambda: ImageZoomDialog(
                self, state["path"].name, state["b64"], state["rot"]
            ) if state["b64"] and state["path"] else None,
        )
        btn_zoom.pack(side="right", padx=3, pady=5)

        btn_rot = ctk.CTkButton(
            pbar, text="Girar", width=48, height=24,
            fg_color=COLORS["bg"], text_color=COLORS["text"],
            border_width=1, border_color=COLORS["border"],
            hover_color=COLORS["card_hover"],
            command=lambda: _rotate_preview(),
        )
        btn_rot.pack(side="right", padx=3, pady=5)

        # Barra de paginacao para PDFs com varias paginas
        pdf_nav = ctk.CTkFrame(preview_card, fg_color="transparent")
        btn_prev = ctk.CTkButton(
            pdf_nav, text="◀ Anterior", width=80, height=24,
            fg_color=COLORS["card"], text_color=COLORS["text"],
            border_width=1, border_color=COLORS["border"],
            hover_color=COLORS["card_hover"],
            command=lambda: _change_page(-1),
        )
        btn_prev.pack(side="left", padx=6, pady=4)
        lbl_page = ctk.CTkLabel(pdf_nav, text="", font=ctk.CTkFont(size=11),
                                text_color=COLORS["muted"])
        lbl_page.pack(side="left", expand=True)
        btn_next = ctk.CTkButton(
            pdf_nav, text="Próxima ▶", width=80, height=24,
            fg_color=COLORS["card"], text_color=COLORS["text"],
            border_width=1, border_color=COLORS["border"],
            hover_color=COLORS["card_hover"],
            command=lambda: _change_page(1),
        )
        btn_next.pack(side="right", padx=6, pady=4)

        preview_body = ctk.CTkScrollableFrame(preview_card, fg_color="transparent")
        preview_body.pack(fill="both", expand=True, padx=4, pady=4)

        doc_rows: dict[Path, tk.Frame] = {}

        def _render_preview_body() -> None:
            for w in preview_body.winfo_children():
                w.destroy()
            pdf_nav.pack_forget()

            path: Path | None = state["path"]
            if not path:
                return

            lbl_doc_name.configure(text=path.name)
            ext = path.suffix.lower()

            if ext in DocPreviewCache.IMG_EXTS or ext == ".pdf":
                b64_str, total_pages = PREVIEW_CACHE.get_image_b64(path, page=state["page"])
                state["b64"] = b64_str
                state["total_pages"] = total_pages

                if not b64_str:
                    ctk.CTkLabel(
                        preview_body, text="Não foi possível gerar o preview deste arquivo.",
                        text_color=COLORS["muted"],
                    ).pack(pady=30)
                    btn_zoom.configure(state="disabled")
                    btn_rot.configure(state="disabled")
                    return

                btn_zoom.configure(state="normal")
                btn_rot.configure(state="normal")

                if ext == ".pdf" and total_pages > 1:
                    pdf_nav.pack(fill="x", before=preview_body)
                    lbl_page.configure(text=f"Página {state['page'] + 1} de {total_pages}")
                    btn_prev.configure(state="normal" if state["page"] > 0 else "disabled")
                    btn_next.configure(state="normal" if state["page"] + 1 < total_pages else "disabled")

                pil = PREVIEW_CACHE.b64_to_pil(b64_str)
                if state["rot"]:
                    pil = pil.rotate(-state["rot"], expand=True)
                pil.thumbnail((360, 460), Image.Resampling.LANCZOS)
                ctk_img = ctk.CTkImage(light_image=pil, dark_image=pil, size=pil.size)
                state["img_ref"] = ctk_img
                lbl = ctk.CTkLabel(preview_body, text="", image=ctk_img, cursor="hand2")
                lbl.pack(expand=True, pady=6)
                lbl.bind(
                    "<Button-1>",
                    lambda _e: ImageZoomDialog(self, path.name, state["b64"], state["rot"]),
                )
            elif ext in DocPreviewCache.HTML_EXTS:
                state["b64"] = None
                btn_zoom.configure(state="disabled")
                btn_rot.configure(state="disabled")
                b64_txt = PREVIEW_CACHE.get_text_b64(path)
                txt = PREVIEW_CACHE.b64_to_text(b64_txt) if b64_txt else "(sem conteúdo)"
                box = ctk.CTkTextbox(
                    preview_body, height=340, fg_color=COLORS["card"],
                    border_width=1, border_color=COLORS["border"],
                    font=ctk.CTkFont(size=11),
                )
                box.insert("1.0", txt)
                box.configure(state="disabled")
                box.pack(fill="both", expand=True, padx=4, pady=4)
            else:
                state["b64"] = None
                btn_zoom.configure(state="disabled")
                btn_rot.configure(state="disabled")
                ctk.CTkLabel(
                    preview_body, text="Preview indisponível para este formato.\nUse o botão Abrir.",
                    text_color=COLORS["muted"],
                ).pack(pady=30)

        def _rotate_preview() -> None:
            if state["b64"]:
                state["rot"] = (state["rot"] + 90) % 360
                _render_preview_body()

        def _change_page(delta: int) -> None:
            nxt = state["page"] + delta
            if 0 <= nxt < state["total_pages"]:
                state["page"] = nxt
                _render_preview_body()

        def _select_doc(arq: Path) -> None:
            state["path"] = arq
            state["page"] = 0
            state["rot"] = 0
            for p_item, frame in doc_rows.items():
                is_sel = p_item == arq
                bg = COLORS["card_selected"] if is_sel else COLORS["card"]
                bd = COLORS["border_selected"] if is_sel else COLORS["border"]
                frame.configure(bg=bg, highlightbackground=bd, highlightcolor=bd,
                                highlightthickness=2 if is_sel else 1)
                for w in frame.winfo_children():
                    if isinstance(w, tk.Label) and w.cget("bg") in (COLORS["card"], COLORS["card_selected"]):
                        w.configure(bg=bg)
            _render_preview_body()

        for arq in arquivos:
            ext_lbl = arq.suffix.lstrip(".").upper() or "ARQ"
            row = tk.Frame(
                files_box, bg=COLORS["card"],
                highlightbackground=COLORS["border"], highlightcolor=COLORS["border"],
                highlightthickness=1, cursor="hand2",
            )
            row.pack(fill="x", padx=3, pady=3)
            doc_rows[arq] = row

            tk.Label(
                row, text=ext_lbl, font=("Segoe UI", 7, "bold"),
                bg=COLORS["badge_id_bg"], fg=COLORS["badge_id_fg"],
                padx=5, pady=1,
            ).pack(side="left", padx=(6, 4), pady=6)

            # Mostra nome amigavel sem repetir o numero da pasta
            short_name = arq.name
            prefix = f"{cli['pasta']} - "
            if short_name.startswith(prefix):
                short_name = short_name[len(prefix):]

            tk.Label(
                row, text=short_name, font=("Segoe UI", 9),
                bg=COLORS["card"], fg=COLORS["text"], anchor="w",
            ).pack(side="left", padx=(2, 6), pady=6, fill="x", expand=True)

            _bind_recursive(row, "<Button-1>", lambda _e, target=arq: _select_doc(target))

        # Seleciona e exibe o primeiro documento automaticamente
        _select_doc(arquivos[0])

    def _build_tab_pagamentos(self, parent, cli: dict) -> None:
        cid = cli["id"]
        parcelas = db.list_parcelas(cliente_id=cid)
        aberto = sum(p["valor"] for p in parcelas if not p["pago_em"])

        bar = ctk.CTkFrame(parent, fg_color="transparent")
        bar.pack(fill="x", padx=6, pady=(4, 10))

        ctk.CTkLabel(
            bar, text=f"Em aberto: {brl(aberto)}",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=COLORS["text"],
        ).pack(side="left")

        ctk.CTkButton(
            bar, text="Gerar em lote", width=110, height=30,
            fg_color=COLORS["bg"], text_color=COLORS["text"],
            border_width=1, border_color=COLORS["border"],
            hover_color=COLORS["card_hover"],
            command=lambda: GerarParcelasDialog(self, cid, cli["nome"], self.refresh_list),
        ).pack(side="right")

        ctk.CTkButton(
            bar, text="+ Nova parcela", width=120, height=30,
            fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
            command=lambda: AddParcelaDialog(self, cid, cli["nome"], self.refresh_list),
        ).pack(side="right", padx=(0, 8))

        lst = ctk.CTkScrollableFrame(
            parent, fg_color=COLORS["bg"], corner_radius=8,
            border_width=1, border_color=COLORS["border"],
        )
        lst.pack(fill="both", expand=True, padx=6, pady=(0, 6))

        if not parcelas:
            ctk.CTkLabel(
                lst, text="Nenhuma parcela cadastrada para este cliente.",
                text_color=COLORS["muted"],
            ).pack(pady=30)
            return

        for p in parcelas:
            row = ctk.CTkFrame(lst, fg_color=COLORS["card"], corner_radius=8,
                               border_width=1, border_color=COLORS["border"])
            row.pack(fill="x", padx=4, pady=4)

            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, padx=10, pady=8)

            ctk.CTkLabel(
                info, text=f"Comp. {p['competencia']}   ·   {brl(p['valor'])}",
                font=ctk.CTkFont(size=13, weight="bold"),
                text_color=COLORS["text"], anchor="w",
            ).pack(anchor="w")

            sub = f"Vencimento: {data_br(p['vencimento'])}"
            if p["pago_em"]:
                sub += f"   ·   Pago em: {data_br(p['pago_em'])}"
            ctk.CTkLabel(
                info, text=sub, font=ctk.CTkFont(size=11),
                text_color=COLORS["muted"], anchor="w",
            ).pack(anchor="w")

            bg, fg = _status_colors(p["situacao"])
            ctk.CTkLabel(
                row, text=p["situacao"].upper(),
                font=ctk.CTkFont(size=10, weight="bold"),
                fg_color=bg, text_color=fg,
                corner_radius=6, padx=8, pady=3,
            ).pack(side="left", padx=6)

            if not p["pago_em"]:
                ctk.CTkButton(
                    row, text="Marcar paga", width=95, height=28,
                    fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
                    command=lambda pid=p["id"]: self._baixar_parcela(pid),
                ).pack(side="right", padx=8)
            else:
                ctk.CTkButton(
                    row, text="Reabrir", width=80, height=28,
                    fg_color=COLORS["bg"], text_color=COLORS["text"],
                    border_width=1, border_color=COLORS["border"],
                    hover_color=COLORS["card_hover"],
                    command=lambda pid=p["id"]: self._reabrir_parcela(pid),
                ).pack(side="right", padx=8)

    def _baixar_parcela(self, parcela_id: int) -> None:
        db.marcar_paga(parcela_id)
        self.refresh_list()

    def _reabrir_parcela(self, parcela_id: int) -> None:
        db.reabrir_parcela(parcela_id)
        self.refresh_list()


# ----------------------------- Tela Painel -------------------------------- #

class PainelView(ctk.CTkFrame):
    def __init__(self, master):
        super().__init__(master, fg_color=COLORS["bg"])
        self._build_ui()

    def _build_ui(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(20, 10))
        ctk.CTkLabel(header, text="Painel financeiro e operacional",
                     font=ctk.CTkFont(size=24, weight="bold"),
                     text_color=COLORS["text"]).pack(side="left")
        ctk.CTkButton(
            header, text="Atualizar", width=100, height=32,
            fg_color=COLORS["card"], text_color=COLORS["text"],
            border_width=1, border_color=COLORS["border"],
            hover_color=COLORS["card_hover"],
            command=self.refresh,
        ).pack(side="right")

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.scroll.pack(fill="both", expand=True, padx=18, pady=(0, 16))
        self.refresh()

    def refresh(self) -> None:
        for child in self.scroll.winfo_children():
            child.destroy()

        resumo = db.resumo_financeiro()
        situ = db.parcelas_por_situacao()

        # KPI cards
        kpi_grid = ctk.CTkFrame(self.scroll, fg_color="transparent")
        kpi_grid.pack(fill="x", padx=6, pady=(0, 14))
        for i in range(3):
            kpi_grid.grid_columnconfigure(i, weight=1, uniform="kpi")

        kpis = [
            ("Clientes ativos", str(resumo["total_clientes"]), COLORS["text"]),
            ("Em dia", str(resumo["em_dia"]), COLORS["badge_ativo_fg"]),
            ("Inadimplentes", str(resumo["inadimplentes"]),
             COLORS["badge_danger_fg"] if resumo["inadimplentes"] else COLORS["text"]),
            ("Valor em aberto", brl(resumo["valor_aberto"]), COLORS["text"]),
            ("Recebido no mês", brl(resumo["recebido_mes"]), COLORS["primary"]),
            ("Inadimplência", f"{resumo['inadimplencia_pct']:.1f}%", COLORS["text"]),
        ]
        for idx, (label, val, color) in enumerate(kpis):
            card = ctk.CTkFrame(kpi_grid, fg_color=COLORS["card"], corner_radius=12,
                                border_width=1, border_color=COLORS["border"])
            card.grid(row=idx // 3, column=idx % 3, sticky="nsew", padx=6, pady=6)
            ctk.CTkLabel(card, text=label, font=ctk.CTkFont(size=12),
                         text_color=COLORS["muted"]).pack(anchor="w", padx=16, pady=(14, 2))
            ctk.CTkLabel(card, text=val, font=ctk.CTkFont(size=22, weight="bold"),
                         text_color=color).pack(anchor="w", padx=16, pady=(0, 14))

        # Parcelas por situacao + Proximos vencimentos
        mid = ctk.CTkFrame(self.scroll, fg_color="transparent")
        mid.pack(fill="x", padx=6, pady=(0, 14))
        mid.grid_columnconfigure(0, weight=1, uniform="mid")
        mid.grid_columnconfigure(1, weight=1, uniform="mid")

        c_situ = ctk.CTkFrame(mid, fg_color=COLORS["card"], corner_radius=12,
                              border_width=1, border_color=COLORS["border"])
        c_situ.grid(row=0, column=0, sticky="nsew", padx=(6, 6))
        ctk.CTkLabel(c_situ, text="Parcelas por situação",
                     font=ctk.CTkFont(size=15, weight="bold"),
                     text_color=COLORS["text"]).pack(anchor="w", padx=16, pady=(14, 10))
        total_p = max(1, sum(situ.values()))
        for nome_s, cor_bar in [("Paga", "#16A34A"), ("Em dia", "#0F766E"), ("Atrasada", "#DC2626")]:
            qtd = situ.get(nome_s, 0)
            row = ctk.CTkFrame(c_situ, fg_color="transparent")
            row.pack(fill="x", padx=16, pady=5)
            ctk.CTkLabel(row, text=f"{nome_s}: {qtd}", font=ctk.CTkFont(size=12),
                         text_color=COLORS["text"]).pack(anchor="w")
            pb = ctk.CTkProgressBar(row, progress_color=cor_bar, height=9)
            pb.set(qtd / total_p if sum(situ.values()) else 0)
            pb.pack(fill="x", pady=(3, 4))

        c_prox = ctk.CTkFrame(mid, fg_color=COLORS["card"], corner_radius=12,
                              border_width=1, border_color=COLORS["border"])
        c_prox.grid(row=0, column=1, sticky="nsew", padx=(6, 6))
        ctk.CTkLabel(c_prox, text="Próximos vencimentos (30 dias)",
                     font=ctk.CTkFont(size=15, weight="bold"),
                     text_color=COLORS["text"]).pack(anchor="w", padx=16, pady=(14, 10))
        prox = db.proximos_vencimentos(30)
        if prox:
            for p in prox[:8]:
                item = ctk.CTkFrame(c_prox, fg_color=COLORS["bg"], corner_radius=8)
                item.pack(fill="x", padx=14, pady=3)
                ctk.CTkLabel(
                    item, text=f"{p['cliente_nome']}  ·  {data_br(p['vencimento'])}",
                    font=ctk.CTkFont(size=12), text_color=COLORS["text"],
                ).pack(side="left", padx=10, pady=6)
                ctk.CTkLabel(
                    item, text=brl(p["valor"]),
                    font=ctk.CTkFont(size=12, weight="bold"), text_color=COLORS["primary"],
                ).pack(side="right", padx=10, pady=6)
        else:
            ctk.CTkLabel(c_prox, text="Nenhum vencimento nos próximos 30 dias.",
                         text_color=COLORS["muted"]).pack(anchor="w", padx=16, pady=(0, 14))

        # Atrasadas
        c_atr = ctk.CTkFrame(self.scroll, fg_color=COLORS["card"], corner_radius=12,
                             border_width=1, border_color=COLORS["border"])
        c_atr.pack(fill="x", padx=12, pady=(0, 14))
        ctk.CTkLabel(c_atr, text="Cobrança urgente — parcelas atrasadas",
                     font=ctk.CTkFont(size=15, weight="bold"),
                     text_color=COLORS["text"]).pack(anchor="w", padx=16, pady=(14, 8))
        atrasadas = db.list_parcelas(filtro="atrasada")
        if atrasadas:
            for a in atrasadas[:12]:
                item = ctk.CTkFrame(c_atr, fg_color=COLORS["badge_danger_bg"], corner_radius=8)
                item.pack(fill="x", padx=14, pady=3)
                ctk.CTkLabel(
                    item,
                    text=f"{a['cliente_nome']} (Pasta {a['cliente_pasta']})  ·  Comp. {a['competencia']}  ·  Venc. {data_br(a['vencimento'])}",
                    font=ctk.CTkFont(size=12), text_color=COLORS["badge_danger_fg"],
                ).pack(side="left", padx=10, pady=6)
                ctk.CTkLabel(
                    item, text=brl(a["valor"]),
                    font=ctk.CTkFont(size=12, weight="bold"), text_color=COLORS["badge_danger_fg"],
                ).pack(side="right", padx=10, pady=6)
            ctk.CTkLabel(c_atr, text=f"Total atrasado: {brl(resumo['valor_atrasado'])}",
                         font=ctk.CTkFont(size=13, weight="bold"),
                         text_color=COLORS["badge_danger_fg"]).pack(anchor="e", padx=16, pady=(6, 12))
        else:
            ctk.CTkLabel(c_atr, text="Nenhuma parcela atrasada.",
                         text_color=COLORS["badge_ativo_fg"]).pack(anchor="w", padx=16, pady=(0, 14))


# ----------------------------- Tela Pagamentos ---------------------------- #

class PagamentosView(ctk.CTkFrame):
    def __init__(self, master):
        super().__init__(master, fg_color=COLORS["bg"])
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(20, 10))
        ctk.CTkLabel(header, text="Pagamentos",
                     font=ctk.CTkFont(size=24, weight="bold"),
                     text_color=COLORS["text"]).pack(side="left")

        toolbar = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=12,
                               border_width=1, border_color=COLORS["border"])
        toolbar.pack(fill="x", padx=24, pady=(0, 12))

        self.seg_filtro = ctk.CTkSegmentedButton(
            toolbar, values=["Todas", "Em dia", "Atrasada", "Paga"],
            command=lambda _v: self.refresh(),
            selected_color=COLORS["primary"],
            selected_hover_color=COLORS["primary_hover"],
        )
        self.seg_filtro.set("Todas")
        self.seg_filtro.pack(side="left", padx=14, pady=12)

        self.ent_mes = ctk.CTkEntry(toolbar, placeholder_text="Competência (AAAA-MM)", width=180)
        self.ent_mes.pack(side="left", padx=(6, 8), pady=12)
        self.ent_mes.bind("<Return>", lambda _e: self.refresh())

        ctk.CTkButton(
            toolbar, text="Filtrar", width=80,
            fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
            command=self.refresh,
        ).pack(side="left", pady=12)

        self.lbl_totais = ctk.CTkLabel(toolbar, text="", font=ctk.CTkFont(size=12, weight="bold"),
                                       text_color=COLORS["muted"])
        self.lbl_totais.pack(side="right", padx=14)

        self.list_frame = ctk.CTkScrollableFrame(
            self, fg_color=COLORS["card"], corner_radius=12,
            border_width=1, border_color=COLORS["border"],
        )
        self.list_frame.pack(fill="both", expand=True, padx=24, pady=(0, 20))

    def refresh(self) -> None:
        resumo = db.resumo_financeiro()
        self.lbl_totais.configure(
            text=f"Em aberto: {brl(resumo['valor_aberto'])}   ·   Atrasado: {brl(resumo['valor_atrasado'])}"
        )

        fmap = {"Todas": "todas", "Em dia": "em_dia", "Atrasada": "atrasada", "Paga": "paga"}
        filtro = fmap.get(self.seg_filtro.get(), "todas")
        mes = self.ent_mes.get().strip() or None
        parcelas = db.list_parcelas(filtro=filtro, mes=mes)

        for child in self.list_frame.winfo_children():
            child.destroy()

        if not parcelas:
            ctk.CTkLabel(self.list_frame, text="Nenhuma parcela para o filtro atual.",
                         text_color=COLORS["muted"]).pack(pady=40)
            return

        for p in parcelas:
            row = ctk.CTkFrame(self.list_frame, fg_color=COLORS["bg"], corner_radius=10,
                               border_width=1, border_color=COLORS["border"])
            row.pack(fill="x", padx=8, pady=4)

            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, padx=12, pady=8)

            ctk.CTkLabel(
                info, text=f"{p['cliente_nome']}   ·   {brl(p['valor'])}",
                font=ctk.CTkFont(size=13, weight="bold"),
                text_color=COLORS["text"], anchor="w",
            ).pack(anchor="w")

            det = f"Pasta {p['cliente_pasta']}  ·  Comp. {p['competencia']}  ·  Venc. {data_br(p['vencimento'])}"
            if p["pago_em"]:
                det += f"  ·  Pago em {data_br(p['pago_em'])}"
            ctk.CTkLabel(info, text=det, font=ctk.CTkFont(size=11),
                         text_color=COLORS["muted"], anchor="w").pack(anchor="w")

            bg, fg = _status_colors(p["situacao"])
            ctk.CTkLabel(row, text=p["situacao"].upper(),
                         font=ctk.CTkFont(size=10, weight="bold"),
                         fg_color=bg, text_color=fg,
                         corner_radius=6, padx=8, pady=3).pack(side="left", padx=8)

            if not p["pago_em"]:
                ctk.CTkButton(
                    row, text="Baixar pagamento", width=125, height=30,
                    fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
                    command=lambda pid=p["id"]: self._baixar(pid),
                ).pack(side="right", padx=10)
            else:
                ctk.CTkButton(
                    row, text="Reabrir", width=85, height=30,
                    fg_color=COLORS["card"], text_color=COLORS["text"],
                    border_width=1, border_color=COLORS["border"],
                    hover_color=COLORS["card_hover"],
                    command=lambda pid=p["id"]: self._reabrir(pid),
                ).pack(side="right", padx=10)

    def _baixar(self, pid: int) -> None:
        db.marcar_paga(pid)
        self.refresh()

    def _reabrir(self, pid: int) -> None:
        db.reabrir_parcela(pid)
        self.refresh()


# ----------------------------- Tela Credito ------------------------------- #

class CreditoView(ctk.CTkFrame):
    def __init__(self, master):
        super().__init__(master, fg_color=COLORS["bg"])
        self._last_res = None
        self._last_payload = None
        self._mapa_pasta: dict[str, dict] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(20, 10))
        ctk.CTkLabel(header, text="Análise de crédito",
                     font=ctk.CTkFont(size=24, weight="bold"),
                     text_color=COLORS["text"]).pack(side="left")

        scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=18, pady=(0, 16))

        form = ctk.CTkFrame(scroll, fg_color=COLORS["card"], corner_radius=12,
                            border_width=1, border_color=COLORS["border"])
        form.pack(fill="x", padx=6, pady=(0, 14))
        for i in range(3):
            form.grid_columnconfigure(i, weight=1, uniform="cred")

        def field(row: int, col: int, label: str, placeholder: str = ""):
            box = ctk.CTkFrame(form, fg_color="transparent")
            box.grid(row=row, column=col, sticky="ew", padx=12, pady=8)
            ctk.CTkLabel(box, text=label, font=ctk.CTkFont(size=12, weight="bold"),
                         text_color=COLORS["muted"]).pack(anchor="w")
            e = ctk.CTkEntry(box, height=34, placeholder_text=placeholder)
            e.pack(fill="x", pady=(3, 0))
            return e

        self.ent_nome = field(0, 0, "Nome", "Nome completo")
        self.ent_cpf = field(0, 1, "CPF", "000.000.000-00")
        self.ent_tel = field(0, 2, "Telefone", "(00) 00000-0000")

        self.ent_renda = field(1, 0, "Renda mensal (R$)", "0,00")
        self.ent_tempo = field(1, 1, "Tempo de renda/emprego (meses)", "0")

        clientes = db.list_clientes()
        opcoes = ["— novo cliente (sem dossiê) —"] + [f"#{c['id']:03d} · {c['nome']}" for c in clientes]
        self._mapa_pasta = {f"#{c['id']:03d} · {c['nome']}": c for c in clientes}
        v_box = ctk.CTkFrame(form, fg_color="transparent")
        v_box.grid(row=1, column=2, sticky="ew", padx=12, pady=8)
        ctk.CTkLabel(v_box, text="Vincular dossiê existente",
                     font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=COLORS["muted"]).pack(anchor="w")
        self.cmb_vinc = ctk.CTkOptionMenu(v_box, values=opcoes, height=34,
                                          fg_color=COLORS["primary"],
                                          button_color=COLORS["primary_hover"])
        self.cmb_vinc.set(opcoes[0])
        self.cmb_vinc.pack(fill="x", pady=(3, 0))

        self.ent_valor = field(2, 0, "Valor solicitado (R$)", "0,00")
        self.ent_parcela = field(2, 1, "Parcela estimada (R$)", "0,00")
        self.ent_outros = field(2, 2, "Outros compromissos (R$)", "0,00")

        # Checkboxes de documentos
        docs_row = ctk.CTkFrame(form, fg_color="transparent")
        docs_row.grid(row=3, column=0, columnspan=3, sticky="ew", padx=12, pady=(6, 4))
        self.doc_vars = []
        for lbl in ["Identidade", "CPF", "Residência", "Renda", "Foto/selfie", "Contrato"]:
            v = ctk.BooleanVar(value=True)
            self.doc_vars.append(v)
            ctk.CTkCheckBox(docs_row, text=lbl, variable=v,
                            fg_color=COLORS["primary"],
                            hover_color=COLORS["primary_hover"]).pack(side="left", padx=(0, 14))

        ctk.CTkButton(
            form, text="Analisar crédito", height=38,
            fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._analisar,
        ).grid(row=4, column=0, columnspan=3, sticky="e", padx=12, pady=12)

        self.res_box = ctk.CTkFrame(scroll, fg_color=COLORS["card"], corner_radius=12,
                                    border_width=1, border_color=COLORS["border"])
        self.res_box.pack(fill="x", padx=6, pady=(0, 14))
        ctk.CTkLabel(self.res_box, text="Preencha os dados acima e clique em Analisar crédito.",
                     text_color=COLORS["muted"]).pack(padx=16, pady=16)

        self.hist_box = ctk.CTkFrame(scroll, fg_color=COLORS["card"], corner_radius=12,
                                     border_width=1, border_color=COLORS["border"])
        self.hist_box.pack(fill="x", padx=6, pady=(0, 12))
        self._render_hist()

    def _analisar(self) -> None:
        renda = _parse_float(self.ent_renda.get(), 0.0)
        valor = _parse_float(self.ent_valor.get(), 0.0)
        parcela = _parse_float(self.ent_parcela.get(), 0.0)
        outros = _parse_float(self.ent_outros.get(), 0.0)
        try:
            tempo = int(self.ent_tempo.get().strip() or "0")
        except ValueError:
            tempo = 0

        docs_score = sum(1 for v in self.doc_vars if v.get()) / 6.0
        historico = None
        vinc = self.cmb_vinc.get()
        if vinc in self._mapa_pasta:
            cli = self._mapa_pasta[vinc]
            docs_score = db.docs_score_of(cli["pasta"])
            historico = db.historico_pagamento(cli["id"])

        res = cred.avaliar(
            renda=renda, valor_solicitado=valor, parcela_estimada=parcela,
            outros_compromissos=outros, tempo_emprego_meses=tempo,
            docs_score=docs_score, historico=historico,
        )
        self._last_res = res
        self._last_payload = {
            "nome": self.ent_nome.get().strip(),
            "cpf": self.ent_cpf.get().strip(),
            "telefone": self.ent_tel.get().strip(),
            "renda": renda,
            "valor_solicitado": valor,
            "parcela_estimada": parcela,
            "outros_compromissos": outros,
            "tempo_emprego_meses": tempo,
            "docs_score": docs_score,
            "historico": historico,
        }

        for child in self.res_box.winfo_children():
            child.destroy()

        top = ctk.CTkFrame(self.res_box, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 8))

        bg, fg = _status_colors(res.decisao)
        ctk.CTkLabel(top, text=f"Score: {res.score}/100",
                     font=ctk.CTkFont(size=20, weight="bold"),
                     text_color=COLORS["text"]).pack(side="left")
        ctk.CTkLabel(top, text=res.decisao,
                     font=ctk.CTkFont(size=12, weight="bold"),
                     fg_color=bg, text_color=fg,
                     corner_radius=8, padx=10, pady=4).pack(side="left", padx=12)
        ctk.CTkLabel(top, text=f"Limite sugerido: {brl(res.limite_sugerido)}",
                     font=ctk.CTkFont(size=14, weight="bold"),
                     text_color=COLORS["primary"]).pack(side="right")

        ctk.CTkLabel(
            self.res_box,
            text=(
                f"Capacidade: {res.pts_capacidade}/45  ·  Documentação: {res.pts_docs}/25  ·  "
                f"Estabilidade: {res.pts_estabilidade}/15  ·  Histórico: {res.pts_historico}/15\n"
                f"Comprometimento: {res.comprometimento*100:.0f}%  ·  Motivo: {res.motivo}"
            ),
            font=ctk.CTkFont(size=12), text_color=COLORS["muted"], justify="left",
        ).pack(anchor="w", padx=16, pady=(0, 10))

        ctk.CTkButton(
            self.res_box, text="Salvar análise no histórico",
            fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
            command=self._salvar_analise,
        ).pack(anchor="e", padx=16, pady=(0, 14))

    def _salvar_analise(self) -> None:
        if not self._last_res or not self._last_payload:
            return
        db.add_analise(
            **self._last_payload,
            score=self._last_res.score,
            decisao=self._last_res.decisao,
            motivo=self._last_res.motivo,
        )
        messagebox.showinfo("Salvo", "Análise registrada no histórico.")
        self._render_hist()

    def _render_hist(self) -> None:
        for child in self.hist_box.winfo_children():
            child.destroy()
        ctk.CTkLabel(self.hist_box, text="Histórico de análises",
                     font=ctk.CTkFont(size=15, weight="bold"),
                     text_color=COLORS["text"]).pack(anchor="w", padx=16, pady=(14, 8))
        hist = db.list_analises(50)
        if not hist:
            ctk.CTkLabel(self.hist_box, text="Nenhuma análise registrada ainda.",
                         text_color=COLORS["muted"]).pack(anchor="w", padx=16, pady=(0, 14))
            return
        for h in hist:
            item = ctk.CTkFrame(self.hist_box, fg_color=COLORS["bg"], corner_radius=8)
            item.pack(fill="x", padx=14, pady=3)
            bg, fg = _status_colors(h["decisao"] or "")
            ctk.CTkLabel(
                item,
                text=f"{h['nome'] or 'Sem nome'} ({h['cpf'] or 'Sem CPF'})  ·  Solicitado {brl(h['valor_solicitado'])}  ·  Score {h['score']}/100",
                font=ctk.CTkFont(size=12), text_color=COLORS["text"],
            ).pack(side="left", padx=10, pady=7)
            ctk.CTkLabel(
                item, text=h["decisao"] or "-",
                font=ctk.CTkFont(size=10, weight="bold"),
                fg_color=bg, text_color=fg, corner_radius=6, padx=8, pady=2,
            ).pack(side="right", padx=10)


# ----------------------------- Janela Principal --------------------------- #

class GestaoDesktopApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Gestão de Clientes e Pagamentos")
        self.geometry("1260x760")
        self.minsize(980, 620)
        self.configure(fg_color=COLORS["bg"])

        db.init_db()

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Sidebar
        self.sidebar = ctk.CTkFrame(self, width=210, corner_radius=0,
                                    fg_color=COLORS["sidebar_bg"])
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)

        brand = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand.pack(fill="x", padx=18, pady=(24, 24))
        ctk.CTkLabel(brand, text="Gestão",
                     font=ctk.CTkFont(size=22, weight="bold"),
                     text_color="#FFFFFF").pack(anchor="w")
        ctk.CTkLabel(brand, text="Clientes & Pagamentos",
                     font=ctk.CTkFont(size=12),
                     text_color=COLORS["sidebar_muted"]).pack(anchor="w")

        self.nav_buttons: dict[str, ctk.CTkButton] = {}
        nav_items = [
            ("clientes", "Clientes"),
            ("painel", "Painel"),
            ("pagamentos", "Pagamentos"),
            ("credito", "Análise de crédito"),
        ]
        for key, label in nav_items:
            btn = ctk.CTkButton(
                self.sidebar, text=label, anchor="w", height=40,
                corner_radius=8, font=ctk.CTkFont(size=13, weight="bold"),
                fg_color="transparent", hover_color=COLORS["sidebar_hover"],
                text_color=COLORS["sidebar_text"],
                command=lambda k=key: self.show_view(k),
            )
            btn.pack(fill="x", padx=12, pady=4)
            self.nav_buttons[key] = btn

        ctk.CTkLabel(
            self.sidebar, text=f"Banco: {db.DB_PATH.name}",
            font=ctk.CTkFont(size=11), text_color=COLORS["sidebar_muted"],
        ).pack(side="bottom", anchor="w", padx=18, pady=16)

        # Container de views
        self.content = ctk.CTkFrame(self, fg_color=COLORS["bg"], corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1)

        self.views: dict[str, ctk.CTkFrame] = {}
        self.show_view("clientes")

    def show_view(self, key: str) -> None:
        for k, btn in self.nav_buttons.items():
            btn.configure(fg_color=COLORS["sidebar_active"] if k == key else "transparent")

        for v in self.views.values():
            v.grid_forget()

        if key not in self.views:
            if key == "clientes":
                self.views[key] = ClientesView(self.content)
            elif key == "painel":
                self.views[key] = PainelView(self.content)
            elif key == "pagamentos":
                self.views[key] = PagamentosView(self.content)
            elif key == "credito":
                self.views[key] = CreditoView(self.content)
        else:
            view = self.views[key]
            if hasattr(view, "refresh_list"):
                view.refresh_list()
            elif hasattr(view, "refresh"):
                view.refresh()

        self.views[key].grid(row=0, column=0, sticky="nsew")


if __name__ == "__main__":
    app = GestaoDesktopApp()
    app.mainloop()
