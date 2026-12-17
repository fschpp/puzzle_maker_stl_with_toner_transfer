#!/usr/bin/env python3
"""Rompecabezas con dibujo por transferencia de tóner (GTK3).
pip install shapely trimesh mapbox_earcut numpy Pillow
(+ PyGObject y pycairo; en Debian/Ubuntu: apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0)
Uso: python3 puzzle_transfer.py            (interfaz)

- Por defecto se usa la imagen completa, sin recortar: la grilla se reparte sobre
  toda la imagen y el alto de la pieza sale de ella (no se deforma nada).
- "Recortar" muestra un rectángulo sobre la imagen completa: se arrastra para
  moverlo y se redimensiona arrastrando las esquinas (o con la rueda). Con
  "Proporción libre" toma cualquier forma (las piezas se adaptan); sin ella
  mantiene la proporción columnas:filas, o sea piezas cuadradas.
- "Bordes rectos": lados rectos y esquinas sin irregularidad, solo la pestaña es curva.
- Si las piezas no entran en una cama, se reparten en varias hojas.
- Holgura configurable, "Pieza de prueba" (3 piezas vecinas para calibrar), mapa de armado
  (mapa_armado.pdf), ajustes de imagen, marco/bandeja (4_marco.3mf), guardar/abrir proyecto
  (.json) y exportación en segundo plano con barra de progreso.
- Idiomas: español, inglés y portugués (selector arriba del panel). Se guarda en
  ~/.config/puzzle_transfer.json; la primera vez toma el idioma del sistema. Para agregar uno,
  sumarlo a LANGS y una columna a cada entrada de TR.
"""
import random, zipfile, os, json, threading
import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageEnhance
from shapely.geometry import Polygon, box
from shapely.geometry.polygon import orient
from shapely import affinity
from shapely.ops import unary_union

# ---- Idiomas (es / en / pt) -------------------------------------------------------------
LANGS = [("es", "Español"), ("en", "English"), ("pt", "Português")]
LANG = "es"
CONFIG = os.path.join(os.path.expanduser("~"), ".config", "puzzle_transfer.json")
# clave: (español, inglés, portugués). Los marcadores {x} se completan con t(clave, x=...).
TR = {
    # --- mensajes del núcleo (errores, información, textos impresos)
    "err_pos": ("Las medidas deben ser mayores que cero",
                "Dimensions must be greater than zero",
                "As medidas devem ser maiores que zero"),
    "err_paper_w": ("El papel ({pw:g} mm de ancho) no entra en la cama ({bw:g} mm): usá un papel más angosto",
                    "The paper ({pw:g} mm wide) does not fit on the bed ({bw:g} mm): use narrower paper",
                    "O papel ({pw:g} mm de largura) não cabe na mesa ({bw:g} mm): use um papel mais estreito"),
    "err_area": ("El área útil sería muy chica ({w:.0f}×{h:.0f} mm): usá una cama más grande o un papel más grande",
                 "The usable area would be too small ({w:.0f}×{h:.0f} mm): use a larger bed or larger paper",
                 "A área útil seria muito pequena ({w:.0f}×{h:.0f} mm): use uma mesa maior ou um papel maior"),
    "info_over": ("La película es más larga que la cama: cortá {cut:.0f} mm arriba (línea de corte impresa; el corte queda a {back:g} mm del fondo de la cama).",
                  "The film is longer than the bed: cut {cut:.0f} mm off the top (cut line is printed; the cut ends up {back:g} mm from the back of the bed).",
                  "O filme é mais comprido que a mesa: corte {cut:.0f} mm em cima (linha de corte impressa; o corte fica a {back:g} mm do fundo da mesa)."),
    "info_fits": ("La película entra entera en la cama.",
                  "The whole film fits on the bed.",
                  "O filme cabe inteiro na mesa."),
    "info_area": ("Área útil: {w:.0f}×{h:.0f} mm.",
                  "Usable area: {w:.0f}×{h:.0f} mm.",
                  "Área útil: {w:.0f}×{h:.0f} mm."),
    "err_too_big": ("Las piezas no entran en una hoja: usá un lado menor",
                    "The pieces do not fit on one sheet: use a smaller side",
                    "As peças não cabem em uma folha: use um lado menor"),
    "film_up": ("ARRIBA (tóner hacia el filamento)",
                "TOP (toner facing the filament)",
                "TOPO (toner voltado para o filamento)"),
    "film_sheet": ("HOJA {k}/{n} - ", "SHEET {k}/{n} - ", "FOLHA {k}/{n} - "),
    "map_sheet": ("hoja {k}", "sheet {k}", "folha {k}"),
    "map_title": ("Mapa de armado", "Assembly map", "Mapa de montagem"),
    "map_sub": ("{n} piezas - {c}x{r} - {w:.0f}x{h:.0f} mm armado",
                "{n} pieces - {c}x{r} - {w:.0f}x{h:.0f} mm assembled",
                "{n} peças - {c}x{r} - {w:.0f}x{h:.0f} mm montado"),
    "err_proj_ver": ("Proyecto de una versión desconocida",
                     "Project from an unknown version",
                     "Projeto de uma versão desconhecida"),
    "err_no_sheets": ("No hay hojas para exportar", "There are no sheets to export",
                      "Não há folhas para exportar"),
    "pos_line": ("{name}: mover el objeto a X={x:.2f}  Y={y:.2f}",
                 "{name}: move the object to X={x:.2f}  Y={y:.2f}",
                 "{name}: mova o objeto para X={x:.2f}  Y={y:.2f}"),
    "tick_marks": ("Marcas", "Marks", "Marcas"),
    "tick_band": ("Banda", "Band", "Banda"),
    "tick_film": ("Película de la hoja {k}/{n}", "Film for sheet {k}/{n}", "Filme da folha {k}/{n}"),
    "tick_pieces": ("Piezas de la hoja {k}/{n}", "Pieces for sheet {k}/{n}", "Peças da folha {k}/{n}"),
    "tick_pdf": ("PDF de la película", "Film PDF", "PDF do filme"),
    "tick_frame": ("Marco", "Frame", "Moldura"),
    "note_frame": ("Marco omitido: {w:.0f}×{h:.0f} mm no entra en la cama",
                   "Frame skipped: {w:.0f}×{h:.0f} mm does not fit on the bed",
                   "Moldura omitida: {w:.0f}×{h:.0f} mm não cabe na mesa"),
    # --- interfaz
    "win_title": ("Rompecabezas transfer", "Transfer puzzle", "Quebra-cabeça transfer"),
    "chooser_title": ("Imagen", "Image", "Imagem"),
    "pick_image": ("Elegí una imagen", "Choose an image", "Escolha uma imagem"),
    "sec_printer": ("Impresora 3D y papel", "3D printer and paper", "Impressora 3D e papel"),
    "lbl_printer": ("Impresora 3D", "3D printer", "Impressora 3D"),
    "lbl_paper": ("Papel / película de la impresora de tóner",
                  "Paper / film for the toner printer",
                  "Papel / filme da impressora a toner"),
    "custom": ("Personalizada", "Custom", "Personalizada"),
    "paper_letter": ("Carta (Letter)", "Letter", "Carta (Letter)"),
    "paper_oficio": ("Oficio", "Folio (Oficio)", "Ofício"),
    "sp_bed_w": ("sp_bed_w", "Bed width (mm)", "Mesa largura (mm)"),
    "sp_bed_d": ("sp_bed_d", "Bed depth (mm)", "Mesa profundidade (mm)"),
    "sp_paper_w": ("sp_paper_w", "Paper width (mm)", "Papel largura (mm)"),
    "sp_paper_h": ("sp_paper_h", "Paper height (mm)", "Papel altura (mm)"),
    "btn_swap": ("Papel: ancho ↔ alto", "Paper: width ↔ height", "Papel: largura ↔ altura"),
    "sec_puzzle": ("Rompecabezas", "Puzzle", "Quebra-cabeça"),
    "btn_square": ("Filas para piezas cuadradas", "Rows for square pieces", "Linhas para peças quadradas"),
    "sp_cols": ("sp_cols", "Columns", "Colunas"),
    "sp_rows": ("sp_rows", "Rows", "Linhas"),
    "sp_side": ("sp_side", "Side (mm)", "sp_side"),
    "sp_thick": ("sp_thick", "Thickness (mm)", "Espessura (mm)"),
    "sp_seed": ("sp_seed", "Seed", "Semente"),
    "btn_shuffle": ("Formas al azar", "Random shapes", "Formas aleatórias"),
    "chk_straight": ("Bordes rectos", "Straight edges", "Bordas retas"),
    "chk_crop": ("Recortar (rectángulo sobre la imagen)", "Crop (rectangle over the image)",
                 "Recortar (retângulo sobre a imagem)"),
    "chk_free": ("Proporción libre", "Free aspect ratio", "Proporção livre"),
    "sec_clear": ("Holgura entre piezas", "Clearance between pieces", "Folga entre peças"),
    "sp_clear": ("sp_clear", "Clearance (mm)", "Folga (mm)"),
    "tip_clear": ("Juego entre piezas vecinas. Más alto = más flojas; más bajo = no encajan. Calibrá con la pieza de prueba.",
                  "Play between neighbouring pieces. Higher = looser; lower = they will not fit. Calibrate with the test piece.",
                  "Folga entre peças vizinhas. Mais alto = mais soltas; mais baixo = não encaixam. Calibre com a peça de teste."),
    "btn_test": ("Pieza de prueba…", "Test piece…", "Peça de teste…"),
    "tip_test": ("Exporta solo 2 o 3 piezas vecinas (en la subcarpeta «prueba»)",
                 "Exports only 2 or 3 neighbouring pieces (in the «prueba» subfolder)",
                 "Exporta apenas 2 ou 3 peças vizinhas (na subpasta «prueba»)"),
    "sec_image": ("Ajustes de imagen", "Image adjustments", "Ajustes de imagem"),
    "sp_bright": ("sp_bright", "Brightness (%)", "Brilho (%)"),
    "sp_contrast": ("sp_contrast", "Contrast (%)", "sp_contrast"),
    "sp_sat": ("sp_sat", "Saturation (%)", "Saturação (%)"),
    "chk_bw": ("Blanco y negro", "Black and white", "Preto e branco"),
    "sec_output": ("Salida", "Output", "Saída"),
    "chk_num": ("Numerar piezas en la película", "Number the pieces on the film",
                "Numerar as peças no filme"),
    "tip_num": ("Ojo: el número se transfiere a la cara de la pieza. Útil para pruebas; para la versión final, apagado.",
                "Careful: the number is transferred onto the face of the piece. Useful for tests; leave it off for the final version.",
                "Atenção: o número é transferido para a face da peça. Útil para testes; desligado na versão final."),
    "chk_frame": ("Marco / bandeja de armado (.3mf)", "Assembly frame / tray (.3mf)",
                  "Moldura / bandeja de montagem (.3mf)"),
    "chk_tray": ("Marco con fondo (bandeja)", "Frame with a floor (tray)", "Moldura com fundo (bandeja)"),
    "chk_only": ("Exportar solo la hoja en vista", "Export only the sheet in view",
                 "Exportar apenas a folha em exibição"),
    "tip_only": ("Para rehacer una hoja que salió mal sin tocar las demás",
                 "To redo a sheet that came out wrong without touching the others",
                 "Para refazer uma folha que saiu errada sem mexer nas outras"),
    "lbl_sheet": ("Hoja (vista)", "Sheet (view)", "Folha (exibição)"),
    "btn_export": ("Exportar…", "Export…", "Exportar…"),
    "sec_project": ("Proyecto", "Project", "Projeto"),
    "btn_save": ("Guardar proyecto…", "Save project…", "Salvar projeto…"),
    "btn_open": ("Abrir proyecto…", "Open project…", "Abrir projeto…"),
    "frame_src": ("Imagen completa", "Full image", "Imagem completa"),
    "frame_sheet": ("Hoja (vista terminada)", "Sheet (finished view)", "Folha (visão final)"),
    "frame_sheet_k": ("Hoja {k}/{n} (vista terminada)", "Sheet {k}/{n} (finished view)",
                      "Folha {k}/{n} (visão final)"),
    "ph_sheet": ("Vista de la hoja", "Sheet view", "Visualização da folha"),
    "sheets_one": ("{n} hoja", "{n} sheet", "{n} folha"),
    "sheets_many": ("{n} hojas", "{n} sheets", "{n} folhas"),
    "info_pieces": ("{n} piezas de {w:.1f}×{h:.1f} mm", "{n} pieces of {w:.1f}×{h:.1f} mm",
                    "{n} peças de {w:.1f}×{h:.1f} mm"),
    "err_small": ("Piezas muy chicas ({w:.0f}×{h:.0f} mm): usá menos filas o más lado",
                  "Pieces too small ({w:.0f}×{h:.0f} mm): use fewer rows or a longer side",
                  "Peças muito pequenas ({w:.0f}×{h:.0f} mm): use menos linhas ou um lado maior"),
    "err_open_img": ("No se pudo abrir la imagen: {e}", "Could not open the image: {e}",
                     "Não foi possível abrir a imagem: {e}"),
    "dlg_out": ("Carpeta de salida", "Output folder", "Pasta de saída"),
    "dlg_cancel": ("Cancelar", "Cancel", "Cancelar"),
    "dlg_save": ("Guardar", "Save", "Salvar"),
    "dlg_open": ("Abrir", "Open", "Abrir"),
    "dlg_save_proj": ("Guardar proyecto", "Save project", "Salvar projeto"),
    "dlg_open_proj": ("Abrir proyecto", "Open project", "Abrir projeto"),
    "flt_proj": ("Proyecto (*.json)", "Project (*.json)", "Projeto (*.json)"),
    "prog_prep": ("Preparando…", "Preparing…", "Preparando…"),
    "st_exporting": ("Exportando…", "Exporting…", "Exportando…"),
    "err_prefix": ("Error: {e}", "Error: {e}", "Erro: {e}"),
    "what_sheet": ("hoja {k}", "sheet {k}", "folha {k}"),
    "what_sheets": ("{n} hoja(s)", "{n} sheet(s)", "{n} folha(s)"),
    "done_export": ("Exportado ({what})", "Exported ({what})", "Exportado ({what})"),
    "done_test": ("Prueba exportada en «prueba» ({n} piezas, holgura {c:.2f} mm)",
                  "Test exported to «prueba» ({n} pieces, clearance {c:.2f} mm)",
                  "Teste exportado em «prueba» ({n} peças, folga {c:.2f} mm)"),
    "msg_saved": ("Proyecto guardado: {name}", "Project saved: {name}", "Projeto salvo: {name}"),
    "err_save": ("No se pudo guardar: {e}", "Could not save: {e}", "Não foi possível salvar: {e}"),
    "err_open_proj": ("No se pudo abrir el proyecto: {e}", "Could not open the project: {e}",
                      "Não foi possível abrir o projeto: {e}"),
    "err_no_img": ("no encuentro la imagen ({name})", "image not found ({name})",
                   "não encontro a imagem ({name})"),
}
PAPER_KEYS = {"Carta (Letter)": "paper_letter", "Oficio": "paper_oficio"}

def t(key, **kw):
    """Texto en el idioma activo (LANG); si falta la clave devuelve la clave."""
    row = TR.get(key)
    if row is None:
        return key
    s = row[[c for c, _ in LANGS].index(LANG)]
    return s.format(**kw) if kw else s

def pname(name):
    """Nombre de papel traducido (los que no están en la tabla, como A4, quedan igual)."""
    return t(PAPER_KEYS[name]) if name in PAPER_KEYS else name

def set_lang(code):
    global LANG
    if code in [c for c, _ in LANGS]:
        LANG = code

def load_lang():
    """Idioma guardado; si no hay, el del sistema (es / en / pt); por defecto español."""
    try:
        with open(CONFIG, encoding="utf-8") as f:
            code = json.load(f).get("lang")
        if code in [c for c, _ in LANGS]:
            return code
    except (OSError, ValueError):
        pass
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        code = os.environ.get(var, "")[:2].lower()
        if code in ("en", "pt"):
            return code
    return "es"

def save_lang(code):
    try:
        os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
        with open(CONFIG, "w", encoding="utf-8") as f:
            json.dump({"lang": code}, f)
    except OSError:
        pass


PPMM = 300 / 25.4
CLEAR, BLEED = 0.15, 1.0
TAB = 0.29        # altura de la pestaña / lado más corto de la pieza
MIN_PIECE = 12    # mm, lado mínimo de la pieza más chica
WALL, FLOOR = 3.0, 0.8   # marco: pared y fondo (mm)
PROJECT_SPINS = {"sp_cols": "columnas", "sp_rows": "filas", "sp_side": "lado_mm",
                 "sp_thick": "espesor_mm", "sp_seed": "semilla", "sp_clear": "holgura_mm",
                 "sp_bright": "brillo", "sp_contrast": "contraste", "sp_sat": "saturacion",
                 "sp_bed_w": "cama_ancho_mm", "sp_bed_d": "cama_fondo_mm",
                 "sp_paper_w": "papel_ancho_mm", "sp_paper_h": "papel_alto_mm"}


# ---- Cama de la impresora 3D y hoja de papel ------------------------------------------
# Valores medidos del flujo original (Bambu Lab A1 + A4) que se conservan para cualquier medida:
FRONT, BACK_CUT = 8.25, 7.0          # película a 8,25 mm del frente; si sobra, se corta a 7 mm del fondo
CROSS_SIDE, CROSS_TOP, CROSS_BOT = 7.0, 7.0, 7.25   # cruces de registro: distancia a los bordes de la película
AREA_SIDE, AREA_TOP_GAP, AREA_BOT_GAP = 10.0, 2.75, 3.75   # área de piezas dentro de las cruces
BAND_OUT = 6.0                       # la banda sobresale 6 mm de la película
# (nombre, ancho X, fondo Y) en mm; son medidas nominales de la cama: verificá la tuya.
PRINTERS = [("Bambu Lab A1", 256, 256), ("Bambu Lab A1 mini", 180, 180),
            ("Bambu Lab P1P / P1S / X1C", 256, 256), ("Creality Ender-3 / V2 / Neo", 220, 220),
            ("Creality Ender-3 V3 SE / KE", 220, 220), ("Creality K1 / K1C", 220, 220),
            ("Creality K1 Max", 300, 300), ("Creality CR-10", 300, 300),
            ("Prusa MK4 / MK3S+", 250, 210), ("Prusa MINI+", 180, 180), ("Prusa XL", 360, 360),
            ("Anycubic Kobra 3", 250, 250), ("Elegoo Neptune 4 / Pro", 225, 225),
            ("Elegoo Neptune 4 Max", 420, 420), ("Sovol SV06", 220, 220),
            ("Voron 2.4 (300)", 300, 300), ("Voron 2.4 (350)", 350, 350)]
# (nombre, ancho, alto) en mm, hoja vertical.
PAPERS = [("A3", 297, 420), ("A4", 210, 297), ("A5", 148, 210), ("A6", 105, 148),
          ("B5 (ISO)", 176, 250), ("Carta (Letter)", 215.9, 279.4), ("Oficio", 216, 330),
          ("Legal", 215.9, 355.6), ("Tabloid", 279.4, 431.8), ("Executive", 184.2, 266.7)]

class Setup:
    """Geometría derivada de la cama (bed_w × bed_d) y del papel (paper_w × paper_h).
    La película va centrada en X. Si es más larga que la cama (descontando FRONT y BACK_CUT)
    se apoya a FRONT mm del frente y se corta a BACK_CUT mm del fondo; si no, va centrada.
    Coordenadas de película/hoja: (x, y) en mm desde la esquina superior izquierda."""
    def __init__(self, bed_w=256, bed_d=256, paper_w=210, paper_h=297):
        self.bed_w, self.bed_d = float(bed_w), float(bed_d)
        self.paper_w, self.paper_h = float(paper_w), float(paper_h)
        if min(self.bed_w, self.bed_d, self.paper_w, self.paper_h) <= 0:
            raise ValueError(t("err_pos"))
        self.film_x0 = (self.bed_w - self.paper_w)/2
        if self.film_x0 < 3:
            raise ValueError(t("err_paper_w", pw=self.paper_w, bw=self.bed_w))
        room = self.bed_d - FRONT - BACK_CUT              # largo de película que cabe sobre la cama
        self.over = self.paper_h > room + 1e-9
        self.film_y0 = FRONT if self.over else (self.bed_d - self.paper_h)/2   # Y de cama del borde inferior
        self.film_y1 = self.film_y0 + self.paper_h                             # Y de cama del borde superior
        self.cut_y = self.film_y1 - (self.bed_d - BACK_CUT) if self.over else 0.0
        self.cx = (CROSS_SIDE, self.paper_w - CROSS_SIDE)
        self.cy = (self.cut_y + CROSS_TOP, self.paper_h - CROSS_BOT)
        self.area_x, self.area_w = AREA_SIDE, self.paper_w - 2*AREA_SIDE
        self.area_y = self.cy[0] + AREA_TOP_GAP
        self.area_h = self.cy[1] - AREA_BOT_GAP - self.area_y
        if self.area_w < 40 or self.area_h < 40:
            raise ValueError(t("err_area", w=self.area_w, h=self.area_h))

    def to_bed(self, x, y):
        """Punto de la hoja (cara terminada) -> cama: espejo en X e inversión de Y."""
        return self.film_x0 + self.paper_w - x, self.film_y1 - y

    def crosses(self):
        """Centros de las cruces de registro en la cama."""
        return [(self.film_x0 + x, self.film_y1 - y) for x in self.cx for y in self.cy]

    def marks(self):
        return [(unary_union([box(x-5, y-.6, x+5, y+.6), box(x-.6, y-5, x+.6, y+5)]), 0, .2)
                for x, y in self.crosses()]

    def band(self):
        """Banda que sujeta la película, con las cruces libres. -> [(polígono, z0, z1)]"""
        cr = self.crosses()
        xs, ys = [c[0] for c in cr], [c[1] for c in cr]
        outer = box(max(.5, self.film_x0 - BAND_OUT), max(.5, self.film_y0 - 5.75),
                    min(self.bed_w - .5, self.film_x0 + self.paper_w + BAND_OUT),
                    min(self.bed_d - 1, self.film_y1 + BAND_OUT))
        frame = outer.difference(box(min(xs)-1, min(ys)-1, max(xs)+1, max(ys)+1))
        for x, y in cr:                              # dejar libres las cruces
            frame = frame.difference(box(x-6, y-6, x+6, y+6))
        parts = [(g, .1, .4) for g in getattr(frame, "geoms", [frame])]
        x0, y0, x1, y1 = outer.bounds
        ax = x0 - 2.75
        if ax >= .2:                                 # ancla fuera del film
            ym = (y0+y1)/2
            parts.append((box(ax, ym-1, ax+2, ym+1), 0, .4))
        return parts

    def info(self):
        if self.over:
            head = t("info_over", cut=self.cut_y, back=BACK_CUT)
        else:
            head = t("info_fits")
        return f"{head} {t('info_area', w=self.area_w, h=self.area_h)}"

DEFAULT_SETUP = Setup()

px = lambda mm: int(round(mm*PPMM))

def bezier(p, n=20):
    t = np.linspace(0, 1, n)[:, None]
    return (1-t)**3*p[0] + 3*(1-t)**2*t*p[1] + 3*(1-t)*t**2*p[2] + t**3*p[3]

def edge(a, b, sign, rnd, c=1.0, straight=False):
    """Borde de a hasta b; sign 0 = recto, ±1 = pestaña/hueco con forma al azar.
    c < 1 achica la pestaña (piezas no cuadradas: sigue al lado más corto).
    straight: el borde es una recta y solo la pestaña es curva."""
    a, b = np.array(a, float), np.array(b, float)
    if not sign:
        return [a, b]
    t = rnd.uniform(.085, .10)                    # tamaño de la cabeza
    u, v, w, x, y = (rnd.uniform(-.03, .03) for _ in range(5))
    w = abs(w)                                    # w<0 crea bucles en el cuello
    p = [(0, 0), (.2, u), (.5+v+x, t-w), (.5-t+v, t+w), (.5-2*t+v-x, 3*t+w),
         (.5+2*t+v-x, 3*t+w), (.5+t+v, t+w), (.5+v+x, t-w), (.8, y), (1, 0)]
    if straight:
        s, e = .5-t+v-.1, .5+t+v+.1
        p[0], p[1], p[8], p[9] = (s, 0), (s+.07, 0), (e-.07, 0), (e, 0)
        p = [(.5+(q[0]-.5)*c, q[1]*c) for q in p]
    elif c != 1:
        p = [q if k in (0, 1, 8, 9) else (.5+(q[0]-.5)*c, q[1]*c) for k, q in enumerate(p)]
    pts = np.vstack([bezier(np.array(p[k:k+4]), 30)[1 if k else 0:] for k in (0, 3, 6)])
    if straight:
        pts = np.vstack([[0, 0], pts, [1, 0]])
    d = b - a
    nrm = np.array([-d[1], d[0]])
    return [a + d*px_ + nrm*py*sign for px_, py in pts]

def pieces(cols, rows, cw, ch, seed=1, straight=False, clear=CLEAR):
    """Piezas en coordenadas del rompecabezas (celdas de cw × ch mm)."""
    rnd = random.Random(seed)
    m = min(cw, ch)
    def vertex(i, j):                             # esquinas interiores irregulares
        k = .04*m if 0 < i < cols and 0 < j < rows and not straight else 0
        return (i*cw + rnd.uniform(-k, k), j*ch + rnd.uniform(-k, k))
    G = [[vertex(i, j) for i in range(cols+1)] for j in range(rows+1)]
    H = [[edge(G[j][i], G[j][i+1], rnd.choice((-1, 1)) if 0 < j < rows else 0, rnd, m/cw, straight)
          for i in range(cols)] for j in range(rows+1)]
    V = [[edge(G[j][i], G[j+1][i], rnd.choice((-1, 1)) if 0 < i < cols else 0, rnd, m/ch, straight)
          for i in range(cols+1)] for j in range(rows)]
    for j in range(rows):
        for i in range(cols):
            ring = H[j][i] + V[j][i+1][1:] + H[j+1][i][::-1][1:] + V[j][i][::-1][1:-1]
            yield i, j, Polygon(ring).buffer(-clear)

GAP = 3.0         # mm mínimos entre las cajas de dos piezas vecinas (> 2*BLEED)

def _dims(ps, chunk):
    """Ancho de cada columna y alto de cada fila de la hoja, según el tamaño REAL
    de cada pieza (con sus pestañas). chunk = [(i, j, col, fila), ...]"""
    cwid, rhei = {}, {}
    for i, j, c, r in chunk:
        x0, y0, x1, y1 = ps[i, j].bounds
        cwid[c] = max(cwid.get(c, 0), x1-x0)
        rhei[r] = max(rhei.get(r, 0), y1-y0)
    return cwid, rhei

def _fits(ps, chunk, cfg):
    cwid, rhei = _dims(ps, chunk)
    return (sum(cwid.values()) + GAP*(len(cwid)-1) <= cfg.area_w + 1e-6 and
            sum(rhei.values()) + GAP*(len(rhei)-1) <= cfg.area_h + 1e-6)

def plan(ps, cols, rows, cfg=None):
    """Reparte las piezas en hojas sin que se pisen.
    -> [[(i, j, col, fila), ...], ...]; col/fila = casillero en la hoja."""
    cfg = cfg or DEFAULT_SETUP
    seq = [(i, j) for j in range(rows) for i in range(cols)]
    whole = [[(i, j, i, j) for i, j in seq]]
    if _fits(ps, whole[0], cfg):
        return whole
    minw = min(p.bounds[2]-p.bounds[0] for p in ps.values())
    minh = min(p.bounds[3]-p.bounds[1] for p in ps.values())
    max_c = min(cols, max(1, int((cfg.area_w+GAP)//(minw+GAP))))   # cotas para no probar de más
    max_r = max(1, int((cfg.area_h+GAP)//(minh+GAP)))
    best = None
    for mc in range(max_c, 0, -1):
        for mr in range(max_r, 0, -1):
            cap = mc*mr
            if cap > len(seq):
                continue
            groups = [[(i, j, n % mc, n//mc) for n, (i, j) in enumerate(seq[k:k+cap])]
                      for k in range(0, len(seq), cap)]
            if best and len(groups) >= len(best):
                continue
            if all(_fits(ps, g, cfg) for g in groups):
                best = groups
    if best is None:
        raise ValueError(t("err_too_big"))
    return best

def _place(ps, g, cfg):
    """Una hoja: columnas y filas dimensionadas con el tamaño real de las piezas."""
    cwid, rhei = _dims(ps, g)
    X, acc = {}, 0.0
    for c in sorted(cwid):
        X[c] = acc; acc += cwid[c] + GAP
    Y, acc = {}, 0.0
    for r in sorted(rhei):
        Y[r] = acc; acc += rhei[r] + GAP
    items = []
    for i, j, c, r in g:
        x0, y0, x1, y1 = ps[i, j].bounds
        tx = X[c] + (cwid[c]-(x1-x0))/2               # centrada en su casillero
        ty = Y[r] + (rhei[r]-(y1-y0))/2
        items.append((ps[i, j], tx - x0, ty - y0))
    x0 = min(p.bounds[0]+dx for p, dx, dy in items)
    x1 = max(p.bounds[2]+dx for p, dx, dy in items)
    y0 = min(p.bounds[1]+dy for p, dx, dy in items)
    y1 = max(p.bounds[3]+dy for p, dx, dy in items)
    sx = cfg.area_x + cfg.area_w/2 - (x0+x1)/2                # centrar el conjunto en el área
    sy = cfg.area_y + cfg.area_h/2 - (y0+y1)/2
    return [(p, dx+sx, dy+sy) for p, dx, dy in items]

def layout(cols, rows, cw, ch, seed=1, straight=False, clear=CLEAR, cfg=None):
    """-> (hojas, ids). Hoja = [(polígono del rompecabezas, dx, dy)], con (dx, dy) la
    traslación (mm) hasta su lugar en la hoja A4 (cara terminada); ids[k] = [(i, j), ...]
    en el mismo orden. Las piezas nunca se superponen. cfg = Setup (cama y papel)."""
    cfg = cfg or DEFAULT_SETUP
    ps = {(i, j): p for i, j, p in pieces(cols, rows, cw, ch, seed, straight, clear)}
    groups = plan(ps, cols, rows, cfg)
    return [_place(ps, g, cfg) for g in groups], [[(i, j) for i, j, _, _ in g] for g in groups]

def test_layout(cols, rows, cw, ch, seed=1, straight=False, clear=CLEAR, cfg=None):
    """Hoja de prueba: una pieza con su vecina de la derecha y la de abajo (2 o 3 piezas),
    tomadas hacia el centro para que tengan pestañas y huecos de verdad."""
    cfg = cfg or DEFAULT_SETUP
    ps = {(i, j): p for i, j, p in pieces(cols, rows, cw, ch, seed, straight, clear)}
    i0, j0 = min((cols-1)//2, max(cols-2, 0)), min((rows-1)//2, max(rows-2, 0))
    cells = [(0, 0)] + ([(1, 0)] if cols > 1 else []) + ([(0, 1)] if rows > 1 else [])
    g = [(i0+a, j0+b, a, b) for a, b in cells]
    return [_place(ps, g, cfg)], [[(i, j) for i, j, _, _ in g]]

def piece_labels(idl, cols):
    """Número de pieza (1, 2, 3… en orden de lectura) para cada (i, j)."""
    return [str(j*cols + i + 1) for i, j in idl]

def adjust(img, bright=1.0, contrast=1.0, sat=1.0, bw=False):
    """Ajustes previos a la transferencia (1.0 = sin cambio)."""
    im = img.convert("RGB")
    if bw:
        im = ImageOps.grayscale(im).convert("RGB")
    elif abs(sat-1) > 1e-3:
        im = ImageEnhance.Color(im).enhance(sat)
    if abs(contrast-1) > 1e-3:
        im = ImageEnhance.Contrast(im).enhance(contrast)
    if abs(bright-1) > 1e-3:
        im = ImageEnhance.Brightness(im).enhance(bright)
    return im

def prepare(img, cols, rows, cw, ch):
    """Imagen (ya recortada) a 300 dpi con margen replicado. -> (margen px, imagen)."""
    src = img.convert("RGB").resize((px(cols*cw), px(rows*ch)), Image.LANCZOS,
                                    reducing_gap=3.0)
    m = px(TAB*min(cw, ch) + BLEED) + 2
    return m, Image.fromarray(np.pad(np.array(src), ((m, m), (m, m), (0, 0)), mode="edge"))

def render(sheet, src, m, labels=None, cfg=None):
    """Hoja A4 vista por la cara terminada. labels: un texto por pieza (se imprime
    sobre la cara de la pieza)."""
    cfg = cfg or DEFAULT_SETUP
    page = Image.new("RGB", (px(cfg.paper_w), px(cfg.paper_h)), "white")
    for p, dx, dy in sheet:
        b = p.buffer(BLEED)
        x0, y0 = b.bounds[0], b.bounds[1]
        size = (px(b.bounds[2]-x0), px(b.bounds[3]-y0))
        crop = src.crop((m+px(x0), m+px(y0), m+px(x0)+size[0], m+px(y0)+size[1]))
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).polygon(
            [((x-x0)*PPMM, (y-y0)*PPMM) for x, y in b.exterior.coords], fill=255)
        page.paste(crop, (px(x0+dx), px(y0+dy)), mask)
    if labels:
        d = ImageDraw.Draw(page)
        font = ImageFont.load_default(size=px(3.2))
        for (p, dx, dy), text in zip(sheet, labels):
            c = p.representative_point()
            d.text(((c.x+dx)*PPMM, (c.y+dy)*PPMM), text, fill="black", anchor="mm",
                   font=font, stroke_width=3, stroke_fill="white")
    return page

def to_bed(p, cfg=None):
    """Hoja (cara terminada) -> cama: espejo en X e inversión de Y."""
    cfg = cfg or DEFAULT_SETUP
    return orient(Polygon([cfg.to_bed(x, y) for x, y in p.exterior.coords]))

def film_page(page, label="", cfg=None):
    cfg = cfg or DEFAULT_SETUP
    film = ImageOps.mirror(page)
    d = ImageDraw.Draw(film)
    P = lambda x, y: (x*PPMM, y*PPMM)
    if cfg.over:
        for x in range(0, int(cfg.paper_w), 6):     # línea de corte
            d.line([P(x, cfg.cut_y), P(min(x+3, cfg.paper_w), cfg.cut_y)], fill="black", width=3)
    for x in cfg.cx:                                # cruces de registro
        for y in cfg.cy:
            d.line([P(x-5, y), P(x+5, y)], fill="black", width=3)
            d.line([P(x, y-5), P(x, y+5)], fill="black", width=3)
    d.text(P(cfg.paper_w/2, cfg.cut_y + 4.75), label + t("film_up"),
           fill="black", anchor="mm", font=ImageFont.load_default(size=40))
    return film

def film_pdf(films, out):
    """Un PDF con una página por hoja."""
    films[0].save(out, save_all=True, append_images=films[1:], resolution=300)

def save_3mf(out, parts):
    """parts: [(polígono, z0, z1)] -> un solo objeto. Devuelve el centro X,Y."""
    meshes = []
    for poly, z0, z1 in parts:
        mesh = trimesh.creation.extrude_polygon(poly, z1-z0)
        mesh.apply_translation((0, 0, z0))
        meshes.append(mesh)
    m = trimesh.util.concatenate(meshes)
    v = "".join(f'<vertex x="{x:.4f}" y="{y:.4f}" z="{z:.4f}"/>' for x, y, z in m.vertices)
    t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in m.faces)
    model = ('<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             f'<resources><object id="1" type="model"><mesh><vertices>{v}</vertices>'
             f'<triangles>{t}</triangles></mesh></object></resources>'
             '<build><item objectid="1"/></build></model>')
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        z.writestr("_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="r0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)
    return m.bounds.mean(axis=0)[:2]

def assembly_map(sheets, ids, src, m, cols, rows, cw, ch):
    """Página A4 con la imagen completa, la grilla y el número (y hoja) de cada pieza."""
    DPI = 150
    mm = lambda v: int(round(v*DPI/25.4))
    page = Image.new("RGB", (mm(210), mm(297)), "white")
    W, H = cols*cw, rows*ch
    k = min(190/W, 245/H)
    ox, oy = (210-W*k)/2, 38
    base = src.crop((m, m, m+px(W), m+px(H))).resize((mm(W*k), mm(H*k)), Image.LANCZOS)
    base = Image.blend(base.convert("RGB"), Image.new("RGB", base.size, "white"), .45)
    page.paste(base, (mm(ox), mm(oy)))
    over = Image.new("RGBA", page.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    palette = [(220, 40, 40), (30, 110, 220), (30, 160, 70), (230, 140, 0),
               (150, 60, 200), (0, 160, 170), (200, 60, 130), (110, 110, 110)]
    S = lambda x, y: (mm(ox + x*k), mm(oy + y*k))
    big = ImageFont.load_default(size=max(12, mm(min(cw, ch)*k*.30)))
    small = ImageFont.load_default(size=max(10, mm(min(cw, ch)*k*.17)))
    multi = len(sheets) > 1
    for si, (sheet, idl) in enumerate(zip(sheets, ids)):
        col = palette[si % len(palette)]
        for (p, _, _), (i, j) in zip(sheet, idl):
            pts = [S(x, y) for x, y in p.exterior.coords]
            d.polygon(pts, fill=col + (60,))
            d.line(pts, fill=col + (255,), width=4)
            tx, ty = S((i+.5)*cw, (j+.5)*ch)
            off = mm(min(cw, ch)*k*.12)
            d.text((tx, ty - (off if multi else 0)), str(j*cols + i + 1), anchor="mm", font=big,
                   fill="black", stroke_width=3, stroke_fill="white")
            if multi:
                d.text((tx, ty + off*1.3), t("map_sheet", k=si+1), anchor="mm", font=small,
                       fill="black", stroke_width=2, stroke_fill="white")
    page = Image.alpha_composite(page.convert("RGBA"), over).convert("RGB")
    d = ImageDraw.Draw(page)
    d.text((mm(105), mm(10)), t("map_title"), anchor="mm", fill="black",
           font=ImageFont.load_default(size=mm(7)))
    d.text((mm(105), mm(18)), t("map_sub", n=cols*rows, c=cols, r=rows, w=W, h=H),
           anchor="mm", fill="black", font=ImageFont.load_default(size=mm(3.5)))
    if multi:
        for si in range(len(sheets)):
            x = mm(15 + si*24)
            d.rectangle([x, mm(25), x+mm(5), mm(30)], fill=palette[si % len(palette)])
            d.text((x+mm(7), mm(27.5)), t("map_sheet", k=si+1), anchor="lm", fill="black",
                   font=ImageFont.load_default(size=mm(3.5)))
    return page

def frame_parts(W, H, thick, tray=True, cfg=None):
    """Marco (o bandeja con fondo) con hueco exacto W×H, centrado en la cama.
    -> [(polígono, z0, z1)] o None si no entra en la cama (deja 3 mm libres por lado)."""
    cfg = cfg or DEFAULT_SETUP
    if W + 2*WALL > cfg.bed_w - 6 or H + 2*WALL > cfg.bed_d - 6:
        return None
    cx, cy = cfg.bed_w/2, cfg.bed_d/2
    outer = box(cx-W/2-WALL, cy-H/2-WALL, cx+W/2+WALL, cy+H/2+WALL)
    ring = outer.difference(box(cx-W/2, cy-H/2, cx+W/2, cy+H/2))
    return [(outer, 0, FLOOR), (ring, FLOOR, FLOOR+thick)] if tray else [(ring, 0, thick)]

def project_save(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

def project_load(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    if d.get("version") != 1:
        raise ValueError(t("err_proj_ver"))
    return d

def export(folder, sheets, ids, src, m, thick, opts=None, progress=None, only=None):
    """Marcas y banda son iguales para todas las hojas; película y piezas, una por hoja.
    only: conjunto de hojas (1, 2…) a exportar, o None para todas.
    opts: number (números en la película), map, frame, tray, dims=(cols, rows, cw, ch).
    progress(fracción, texto) se llama desde el mismo hilo que exporta. -> [avisos]"""
    opts = opts or {}
    cfg = opts.get("setup") or DEFAULT_SETUP
    n = len(sheets)
    sel = [k for k in range(1, n+1) if only is None or k in only]
    if not sel:
        raise ValueError(t("err_no_sheets"))
    steps = 3 + 2*len(sel) + bool(opts.get("map")) + bool(opts.get("frame"))
    count = [0]
    def tick(text):
        count[0] += 1
        if progress:
            progress(count[0]/steps, text)
    notes, lines = [], []
    def write(name, parts):
        x, y = save_3mf(os.path.join(folder, name), parts)
        lines.append(t("pos_line", name=name, x=x, y=y))
    marks, band = cfg.marks(), cfg.band()
    write("1_marcas.3mf", marks)
    tick(t("tick_marks"))
    write("2_banda.3mf", band)
    tick(t("tick_band"))
    films = []
    cols = opts.get("dims", (1, 1, 0, 0))[0]
    for k in sel:
        labels = piece_labels(ids[k-1], cols) if opts.get("number") else None
        films.append(film_page(render(sheets[k-1], src, m, labels, cfg),
                               t("film_sheet", k=k, n=n) if n > 1 else "", cfg))
        tick(t("tick_film", k=k, n=n))
        name = "3_piezas.3mf" if n == 1 else f"3_piezas_hoja{k}.3mf"
        write(name, [(to_bed(affinity.translate(p, dx, dy), cfg), 0, thick) for p, dx, dy in sheets[k-1]])
        tick(t("tick_pieces", k=k, n=n))
    pdf = "pelicula.pdf" if only is None else "pelicula_hoja" + "_".join(map(str, sel)) + ".pdf"
    film_pdf(films, os.path.join(folder, pdf))
    tick(t("tick_pdf"))
    if opts.get("map"):
        c, r, cw, ch = opts["dims"]
        assembly_map(sheets, ids, src, m, c, r, cw, ch).save(
            os.path.join(folder, "mapa_armado.pdf"), resolution=150)
        tick(t("map_title"))
    if opts.get("frame"):
        c, r, cw, ch = opts["dims"]
        parts = frame_parts(c*cw, r*ch, thick, opts.get("tray", True), cfg)
        if parts is None:
            notes.append(t("note_frame", w=c*cw + 2*WALL, h=r*ch + 2*WALL))
        else:
            write("4_marco.3mf", parts)
        tick(t("tick_frame"))
    pos = "posiciones.txt" if only is None else "posiciones_hoja" + "_".join(map(str, sel)) + ".txt"
    with open(os.path.join(folder, pos), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return notes

def gui():
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gtk, Gdk, GdkPixbuf, GLib
    import cairo

    set_lang(load_lang())
    win = Gtk.Window(border_width=10)
    win.set_default_size(1280, 800)
    root = Gtk.Box(spacing=12)
    side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, border_width=4)
    status = Gtk.Label(wrap=True, max_width_chars=30, xalign=0)
    progress = Gtk.ProgressBar(show_text=True, no_show_all=True)
    chooser = Gtk.FileChooserButton()
    spins = {}
    state = {}
    tr_items, tr_tips = [], []      # widgets y sus claves de traducción (se refrescan al cambiar de idioma)

    def reg(w, key, kind="label"):
        tr_items.append((w, key, kind))
        return w

    def tip(w, key):
        tr_tips.append((w, key))
        return w

    # Selector de idioma (rotulado en dos idiomas a propósito, para poder encontrarlo siempre)
    lang_row = Gtk.Box(spacing=6)
    lang_row.pack_start(Gtk.Label(label="Idioma / Language", xalign=0), True, True, 0)
    lang_cb = Gtk.ComboBoxText()
    for code, name_ in LANGS:
        lang_cb.append(code, name_)
    lang_cb.set_active_id(LANG)
    lang_row.pack_start(lang_cb, False, False, 0)
    side.pack_start(lang_row, False, False, 0)
    side.pack_start(chooser, False, False, 0)

    # Cada sección es un Gtk.Expander; los widgets nuevos se agregan a su caja interior
    cur = {"box": side}

    def add_spin(key, val, lo, hi, step=1, digits=0):
        cur["box"].pack_start(reg(Gtk.Label(xalign=0), key), False, False, 0)
        spins[key] = Gtk.SpinButton.new_with_range(lo, hi, step)
        spins[key].set_digits(digits)
        spins[key].set_value(val)
        cur["box"].pack_start(spins[key], False, False, 0)

    def add_check(key, active=False, tip_key=None, sensitive=True):
        c = reg(Gtk.CheckButton(active=active, sensitive=sensitive), key, "button")
        if tip_key:
            tip(c, tip_key)
        cur["box"].pack_start(c, False, False, 0)
        return c

    def add_button(key, sensitive=True, tip_key=None):
        b = reg(Gtk.Button(sensitive=sensitive), key, "button")
        if tip_key:
            tip(b, tip_key)
        cur["box"].pack_start(b, False, False, 0)
        return b

    def section(key, expanded=False):
        exp = reg(Gtk.Expander(use_markup=True, expanded=expanded), key, "expander")
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                        margin_start=8, margin_top=4, margin_bottom=6)
        exp.add(inner)
        side.pack_start(exp, False, False, 2)
        cur["box"] = inner

    section("sec_printer")
    cur["box"].pack_start(reg(Gtk.Label(xalign=0), "lbl_printer"), False, False, 0)
    printer_cb = Gtk.ComboBoxText()               # las listas se llenan en fill_combos()
    cur["box"].pack_start(printer_cb, False, False, 0)
    add_spin("sp_bed_w", 256, 60, 1000, 1, 1)
    add_spin("sp_bed_d", 256, 60, 1000, 1, 1)
    cur["box"].pack_start(reg(Gtk.Label(xalign=0), "lbl_paper"), False, False, 0)
    paper_cb = Gtk.ComboBoxText()
    cur["box"].pack_start(paper_cb, False, False, 0)
    add_spin("sp_paper_w", 210, 50, 1000, 1, 1)
    add_spin("sp_paper_h", 297, 50, 1000, 1, 1)
    swap_btn = add_button("btn_swap")
    film_info = Gtk.Label(wrap=True, max_width_chars=30, xalign=0)
    cur["box"].pack_start(film_info, False, False, 2)
    section("sec_puzzle", True)

    square = add_button("btn_square", False)
    add_spin("sp_cols", 4, 1, 10)
    add_spin("sp_rows", 4, 1, 10)
    add_spin("sp_side", 30, 18, 90)
    add_spin("sp_thick", 2, 1, 6)
    add_spin("sp_seed", random.randint(1, 999), 1, 999)
    shuffle = add_button("btn_shuffle")
    shuffle.connect("clicked", lambda *_: spins["sp_seed"].set_value(random.randint(1, 999)))
    straight_chk = add_check("chk_straight")
    crop_chk = add_check("chk_crop")
    free_chk = add_check("chk_free", active=True, sensitive=False)

    section("sec_clear")
    add_spin("sp_clear", CLEAR, 0, 0.6, 0.01, 2)
    tip(spins["sp_clear"], "tip_clear")
    test_btn = add_button("btn_test", False, "tip_test")

    section("sec_image")
    add_spin("sp_bright", 100, 20, 250, 5)
    add_spin("sp_contrast", 100, 20, 300, 5)
    add_spin("sp_sat", 100, 0, 300, 5)
    bw_chk = add_check("chk_bw")

    section("sec_output", True)
    num_chk = add_check("chk_num", tip_key="tip_num")
    frame_chk = add_check("chk_frame", active=True)
    tray_chk = add_check("chk_tray", active=True)
    only_chk = add_check("chk_only", tip_key="tip_only")
    cur["box"].pack_start(reg(Gtk.Label(xalign=0), "lbl_sheet"), False, False, 0)
    sheet_spin = Gtk.SpinButton.new_with_range(1, 1, 1)
    sheet_spin.set_sensitive(False)
    cur["box"].pack_start(sheet_spin, False, False, 0)
    button = add_button("btn_export", False)

    section("sec_project")
    save_btn = add_button("btn_save", False)
    open_btn = add_button("btn_open")

    scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
    scroll.set_size_request(270, -1)
    scroll.add(side)
    side_outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    side_outer.pack_start(scroll, True, True, 0)
    side_outer.pack_start(progress, False, False, 0)
    side_outer.pack_start(status, False, False, 0)

    # Los dos paneles ocupan siempre su espacio, haya o no imagen cargada
    src_area = Gtk.DrawingArea(hexpand=True, vexpand=True)
    sheet_area = Gtk.DrawingArea(hexpand=True, vexpand=True)
    src_area.set_size_request(360, 500)
    sheet_area.set_size_request(360, 500)
    src_frame = reg(Gtk.Frame(), "frame_src", "button")
    src_frame.add(src_area)
    sheet_frame = Gtk.Frame(label=t("frame_sheet"))
    sheet_frame.add(sheet_area)
    views = Gtk.Box(spacing=12, homogeneous=True)
    views.pack_start(src_frame, True, True, 0)
    views.pack_start(sheet_frame, True, True, 0)

    def crop_on():
        return crop_chk.get_active()

    def to_pixbuf(im):
        im = im.convert("RGB")
        return GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(im.tobytes()), GdkPixbuf.Colorspace.RGB, False, 8,
            im.width, im.height, im.width*3)

    # ---- rectángulo de recorte (coordenadas en px de la imagen original)
    def crop_free():
        return free_chk.get_active()

    def fit_aspect(r, asp):
        """Achica el rectángulo r (alrededor de su centro) a la proporción asp."""
        x0, y0, x1, y1 = r
        w, h = x1-x0, y1-y0
        cx, cy = (x0+x1)/2, (y0+y1)/2
        if w/h > asp:
            w = h*asp
        else:
            h = w/asp
        return cx-w/2, cy-h/2, cx+w/2, cy+h/2

    def crop_rect():
        iw, ih = state["img"].size
        r = state.get("crop") or (0, 0, iw, ih)
        if not crop_free():                           # proporción bloqueada: columnas:filas
            r = fit_aspect(r, spins["sp_cols"].get_value() / spins["sp_rows"].get_value())
        state["crop"] = r
        return r

    def placeholder(area, cr, text):
        W, H = area.get_allocated_width(), area.get_allocated_height()
        cr.set_source_rgb(.55, .55, .55)
        cr.set_font_size(15)
        xb, yb, tw, th = cr.text_extents(text)[:4]
        cr.move_to((W-tw)/2 - xb, (H-th)/2 - yb)
        cr.show_text(text)

    def draw_src(area, cr):
        if state.get("img") is None:
            placeholder(area, cr, t("pick_image"))
            return False
        W, H = area.get_allocated_width(), area.get_allocated_height()
        iw, ih = state["img"].size
        k = min(W/iw, H/ih)
        ox, oy = (W-iw*k)/2, (H-ih*k)/2
        state["view"] = (k, ox, oy)
        pix = state["thumb"]
        cr.translate(ox, oy)
        cr.scale(k, k)
        cr.save()
        cr.scale(iw/pix.get_width(), ih/pix.get_height())
        Gdk.cairo_set_source_pixbuf(cr, pix, 0, 0)
        cr.paint()
        cr.restore()
        if crop_on():
            x0, y0, x1, y1 = crop_rect()
            cr.set_source_rgba(0, 0, 0, .55)                  # oscurecer lo que queda afuera
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.rectangle(0, 0, iw, ih)
            cr.rectangle(x0, y0, x1-x0, y1-y0)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(2/k)
            cr.rectangle(x0, y0, x1-x0, y1-y0)
            cr.stroke()
            cr.set_source_rgb(0, 0, 0)
            cr.set_line_width(1/k)
            cr.set_dash([6/k, 6/k])
            cr.rectangle(x0, y0, x1-x0, y1-y0)
            cr.stroke()
            cr.set_dash([])
            hs = 5/k                                          # asas de las esquinas
            for hx, hy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
                cr.rectangle(hx-hs, hy-hs, 2*hs, 2*hs)
                cr.set_source_rgb(1, 1, 1)
                cr.fill_preserve()
                cr.set_source_rgb(0, 0, 0)
                cr.set_line_width(1/k)
                cr.stroke()
        return False

    def draw_sheet(area, cr):
        pix = state.get("sheet_pix")
        if pix is None:
            placeholder(area, cr, t("ph_sheet"))
            return False
        W, H = area.get_allocated_width(), area.get_allocated_height()
        pw, ph = pix.get_width(), pix.get_height()
        k = min(W/pw, H/ph)
        cr.translate((W-pw*k)/2, (H-ph*k)/2)
        cr.scale(k, k)
        Gdk.cairo_set_source_pixbuf(cr, pix, 0, 0)
        cr.paint()
        return False

    src_area.connect("draw", draw_src)
    sheet_area.connect("draw", draw_sheet)

    # ---- mouse sobre la imagen: arrastrar mueve el rectángulo, la rueda lo achica/agranda
    src_area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.BUTTON1_MOTION_MASK | Gdk.EventMask.SCROLL_MASK
                        | Gdk.EventMask.SMOOTH_SCROLL_MASK)

    def to_img(ev):
        k, ox, oy = state["view"]
        return (ev.x-ox)/k, (ev.y-oy)/k

    def on_press(w, ev):
        if state.get("busy") or state.get("img") is None or not crop_on() or "view" not in state:
            return False
        iw, ih = state["img"].size
        x, y = to_img(ev)
        x0, y0, x1, y1 = crop_rect()
        tol = 12/state["view"][0]
        for hx, hy, ax, ay in ((x0, y0, x1, y1), (x1, y0, x0, y1),
                               (x0, y1, x1, y0), (x1, y1, x0, y0)):
            if abs(x-hx) <= tol and abs(y-hy) <= tol:     # esquina: redimensionar
                state["drag"] = ("resize", ax, ay)
                return True
        w_, h_ = x1-x0, y1-y0
        if not (x0 <= x <= x1 and y0 <= y <= y1):     # clic afuera: centrar ahí
            x0 = min(max(x - w_/2, 0), iw - w_)
            y0 = min(max(y - h_/2, 0), ih - h_)
            state["crop"] = (x0, y0, x0+w_, y0+h_)
        state["drag"] = ("move", x-x0, y-y0)
        src_area.queue_draw()
        return True

    def on_motion(w, ev):
        if "drag" not in state or "view" not in state:
            return False
        iw, ih = state["img"].size
        x, y = to_img(ev)
        x, y = min(max(x, 0), iw), min(max(y, 0), ih)
        d = state["drag"]
        if d[0] == "move":
            x0, y0, x1, y1 = state["crop"]
            nx = min(max(x - d[1], 0), iw - (x1-x0))
            ny = min(max(y - d[2], 0), ih - (y1-y0))
            state["crop"] = (nx, ny, nx + x1-x0, ny + y1-y0)
        else:                                         # redimensionar con la esquina opuesta fija
            _, ax, ay = d
            sx = 1 if x >= ax else -1
            sy = 1 if y >= ay else -1
            avail_w = (iw-ax) if sx > 0 else ax
            avail_h = (ih-ay) if sy > 0 else ay
            mw, mh = .05*iw, .05*ih
            if crop_free():
                w_ = min(max(abs(x-ax), mw), avail_w)
                h_ = min(max(abs(y-ay), mh), avail_h)
            else:                                     # mantiene columnas:filas
                asp = spins["sp_cols"].get_value() / spins["sp_rows"].get_value()
                w_ = min(max(abs(x-ax), abs(y-ay)*asp, mw, mh*asp), avail_w, avail_h*asp)
                h_ = w_/asp
            state["crop"] = (min(ax, ax+sx*w_), min(ay, ay+sy*h_),
                             max(ax, ax+sx*w_), max(ay, ay+sy*h_))
        src_area.queue_draw()
        return True

    def on_release(w, ev):
        if state.pop("drag", None) is not None:
            recompute()
        return True

    def on_scroll(w, ev):
        if state.get("busy") or state.get("img") is None or not crop_on():
            return False
        iw, ih = state["img"].size
        up = ev.direction == Gdk.ScrollDirection.UP or (
            ev.direction == Gdk.ScrollDirection.SMOOTH and ev.delta_y < 0)
        x0, y0, x1, y1 = crop_rect()
        cx, cy = (x0+x1)/2, (y0+y1)/2
        f = .95 if up else 1.05                       # rueda: achica/agranda manteniendo la forma
        w_, h_ = (x1-x0)*f, (y1-y0)*f
        k = min(1, iw/w_, ih/h_)
        w_, h_ = w_*k, h_*k
        k = max(1, .05*iw/w_, .05*ih/h_)
        w_, h_ = w_*k, h_*k
        cx, cy = min(max(cx, w_/2), iw-w_/2), min(max(cy, h_/2), ih-h_/2)
        state["crop"] = (cx-w_/2, cy-h_/2, cx+w_/2, cy+h_/2)
        recompute()
        return True

    src_area.connect("button-press-event", on_press)
    src_area.connect("motion-notify-event", on_motion)
    src_area.connect("button-release-event", on_release)
    src_area.connect("scroll-event", on_scroll)

    # ---- cálculo y vista previa
    def reset_views():
        for k in ("sheets", "src", "sheet_pix"):
            state.pop(k, None)
        button.set_sensitive(False)
        test_btn.set_sensitive(False)
        sheet_spin.set_sensitive(False)
        sheet_frame.set_label(t("frame_sheet"))
        src_area.queue_draw()
        sheet_area.queue_draw()

    def show_sheet():
        n = len(state["sheets"])
        k = min(int(sheet_spin.get_value()), n)
        sheet = state["sheets"][k-1]
        labels = (piece_labels(state["ids"][k-1], state["dims"][0])
                  if num_chk.get_active() else None)
        cfg = state["cfg"]
        page = render(sheet, state["src"], state["m"], labels, cfg)
        d = ImageDraw.Draw(page)                      # contornos solo en la vista
        for p, dx, dy in sheet:
            q = affinity.translate(p, dx, dy)
            d.line([(x*PPMM, y*PPMM) for x, y in q.exterior.coords], fill=(220, 0, 0), width=6)
        im = page.crop((px(cfg.area_x), px(cfg.area_y), px(cfg.area_x+cfg.area_w),
                        px(cfg.area_y+cfg.area_h)))
        im.thumbnail((900, 1000))
        state["sheet_pix"] = to_pixbuf(im)
        sheet_frame.set_label(t("frame_sheet_k", k=k, n=n))
        status.set_text(f"{state['info']}\n{t('sheets_many' if n > 1 else 'sheets_one', n=n)}")
        sheet_area.queue_draw()

    DIMS = ((printer_cb, PRINTERS, "sp_bed_w", "sp_bed_d"),
            (paper_cb, PAPERS, "sp_paper_w", "sp_paper_h"))

    def fill_combos():
        """Llena las listas de impresoras y papeles (los papeles con nombre traducido)."""
        state["syncing"] = True
        for cb, presets, a, b in DIMS:
            cb.remove_all()
            for p in presets:
                cb.append_text(pname(p[0]))
            cb.append_text(t("custom"))
        state["syncing"] = False
        sync_combos()

    def apply_lang():
        """Aplica el idioma activo a todos los textos de la interfaz."""
        win.set_title(t("win_title"))
        chooser.set_title(t("chooser_title"))
        for w, key, kind in tr_items:
            txt_ = t(key)
            if kind == "label":
                w.set_text(txt_)
            elif kind == "expander":
                w.set_label(f"<b>{txt_}</b>")
            else:
                w.set_label(txt_)
        for w, key in tr_tips:
            w.set_tooltip_text(t(key))
        fill_combos()
        src_area.queue_draw()
        sheet_area.queue_draw()

    def on_lang(cb):
        code = cb.get_active_id()
        if code and code != LANG:
            set_lang(code)
            save_lang(code)
            apply_lang()
            recompute()                               # refresca estado, información y vista

    def sync_combos():
        """Muestra el nombre del preset que coincide con las medidas, o «Personalizada»."""
        state["syncing"] = True
        for cb, presets, a, b in DIMS:
            w, d = spins[a].get_value(), spins[b].get_value()
            cb.set_active(next((k for k, p in enumerate(presets)
                                if abs(p[1]-w) < .05 and abs(p[2]-d) < .05), len(presets)))
        state["syncing"] = False

    def on_preset(cb, presets, a, b):
        k = cb.get_active()
        if state.get("syncing") or k < 0 or k >= len(presets):   # «Personalizada»: no cambia nada
            return
        state["syncing"] = True
        spins[a].set_value(presets[k][1])
        spins[b].set_value(presets[k][2])
        state["syncing"] = False
        recompute()

    def on_swap(_):
        a, b = spins["sp_paper_w"], spins["sp_paper_h"]
        w, h = a.get_value(), b.get_value()
        state["syncing"] = True
        a.set_value(h)
        b.set_value(w)
        state["syncing"] = False
        sync_combos()
        recompute()

    def recompute(*_):
        if state.get("noloop") or state.get("syncing"):
            return
        reset_views()
        has = state.get("img") is not None
        save_btn.set_sensitive(has)
        square.set_sensitive(has and (not crop_on() or crop_free()))
        try:
            cfg = Setup(spins["sp_bed_w"].get_value(), spins["sp_bed_d"].get_value(),
                        spins["sp_paper_w"].get_value(), spins["sp_paper_h"].get_value())
        except ValueError as e:
            film_info.set_text(str(e))
            status.set_text(str(e))
            return
        film_info.set_text(cfg.info())
        if not has:
            status.set_text(t("pick_image"))
            return
        cols, rows = int(spins["sp_cols"].get_value()), int(spins["sp_rows"].get_value())
        cw = spins["sp_side"].get_value()
        clear = spins["sp_clear"].get_value()
        seed, straight = int(spins["sp_seed"].get_value()), straight_chk.get_active()
        iw, ih = state["img"].size
        x0, y0, x1, y1 = crop_rect() if crop_on() else (0, 0, iw, ih)
        ch = cw * (y1-y0)/(x1-x0) * cols/rows        # sin recorte: alto según la imagen
        try:
            if min(cw, ch) < MIN_PIECE:
                raise ValueError(t("err_small", w=cw, h=ch))
            key = (cols, rows, round(cw, 4), round(ch, 4), seed, straight, round(clear, 3),
                   (cfg.bed_w, cfg.bed_d, cfg.paper_w, cfg.paper_h))
            if state.get("lkey") != key:                  # las formas no dependen de la imagen
                state["lval"] = layout(cols, rows, cw, ch, seed, straight, clear, cfg)
                state["lkey"] = key
            sheets, ids = state["lval"]
            region = state["img"].crop(tuple(int(round(v)) for v in (x0, y0, x1, y1)))
            region = adjust(region, spins["sp_bright"].get_value()/100,
                            spins["sp_contrast"].get_value()/100,
                            spins["sp_sat"].get_value()/100, bw_chk.get_active())
            m, src = prepare(region, cols, rows, cw, ch)
        except Exception as e:
            status.set_text(str(e))
            return
        state.update(sheets=sheets, ids=ids, src=src, m=m, cfg=cfg, dims=(cols, rows, cw, ch, clear),
                     info=t("info_pieces", n=cols*rows, w=cw, h=ch))
        state["lock"] = True
        sheet_spin.set_range(1, len(sheets))
        state["lock"] = False
        sheet_spin.set_sensitive(len(sheets) > 1)
        show_sheet()
        button.set_sensitive(True)
        test_btn.set_sensitive(True)

    def load(*_, crop=None):
        for k in ("img", "thumb", "view", "drag"):
            state.pop(k, None)
        reset_views()
        path = chooser.get_filename()
        if not path:
            status.set_text(t("pick_image"))
            return
        try:
            img = ImageOps.exif_transpose(Image.open(path))
            if img.mode in ("RGBA", "LA", "P"):       # transparencia -> fondo blanco
                img = img.convert("RGBA")
                bg = Image.new("RGB", img.size, "white")
                bg.paste(img, mask=img.getchannel("A"))
                img = bg
            img = img.convert("RGB")
        except Exception as e:
            status.set_text(t("err_open_img", e=e))
            return
        thumb = img.copy()
        thumb.thumbnail((1400, 1400))
        state.update(img=img, thumb=to_pixbuf(thumb), path=path,
                     crop=crop or (0, 0, img.width, img.height))
        recompute()

    def on_square(_):
        if state.get("img") is None or (crop_on() and not crop_free()):
            return
        iw, ih = state["img"].size
        x0, y0, x1, y1 = crop_rect() if crop_on() else (0, 0, iw, ih)
        spins["sp_rows"].set_value(max(1, round(spins["sp_cols"].get_value() * (y1-y0)/(x1-x0))))

    def on_crop_toggle(*_):
        free_chk.set_sensitive(crop_on())
        recompute()

    def ask_folder():
        dlg = Gtk.FileChooserDialog(title=t("dlg_out"), transient_for=win,
                                    action=Gtk.FileChooserAction.SELECT_FOLDER)
        dlg.add_buttons(t("dlg_cancel"), Gtk.ResponseType.CANCEL, t("dlg_save"), Gtk.ResponseType.OK)
        folder = dlg.get_filename() if dlg.run() == Gtk.ResponseType.OK else None
        dlg.destroy()
        return folder

    def set_busy(b):
        state["busy"] = b
        scroll.set_sensitive(not b)
        lang_cb.set_sensitive(not b)
        progress.set_visible(b)

    def start_export(folder, sheets, ids, only, opts, done_msg):
        """Exporta en un hilo aparte; la interfaz sigue viva y muestra el avance."""
        src, m = state["src"], state["m"]
        thick = spins["sp_thick"].get_value()
        set_busy(True)
        progress.set_fraction(0)
        progress.set_text(t("prog_prep"))
        status.set_text(t("st_exporting"))

        def on_prog(frac, text):
            progress.set_fraction(min(frac, 1.0))
            progress.set_text(text)
            return False

        def on_done(err, notes):
            set_busy(False)
            status.set_text(t("err_prefix", e=err) if err else "\n".join([done_msg] + notes))
            return False

        def worker():
            err, notes = None, []
            try:
                notes = export(folder, sheets, ids, src, m, thick, opts,
                               lambda f, t: GLib.idle_add(on_prog, f, t), only)
            except Exception as e:
                err = e
            GLib.idle_add(on_done, err, notes)

        threading.Thread(target=worker, daemon=True).start()

    def export_opts(full):
        cols, rows, cw, ch, clear = state["dims"]
        return dict(number=num_chk.get_active(), map=full, frame=full and frame_chk.get_active(),
                    tray=tray_chk.get_active(), dims=(cols, rows, cw, ch),
                    setup=state["cfg"])

    def on_export(_):
        if "sheets" not in state:
            return
        folder = ask_folder()
        if not folder:
            return
        n = len(state["sheets"])
        only = {min(int(sheet_spin.get_value()), n)} if only_chk.get_active() else None
        what = t("what_sheet", k=min(only)) if only else t("what_sheets", n=n)
        start_export(folder, state["sheets"], state["ids"], only, export_opts(True),
                     t("done_export", what=what))

    def on_test(_):
        if "sheets" not in state:
            return
        folder = ask_folder()
        if not folder:
            return
        sub = os.path.join(folder, "prueba")
        os.makedirs(sub, exist_ok=True)
        cols, rows, cw, ch, clear = state["dims"]
        sheets, ids = test_layout(cols, rows, cw, ch, int(spins["sp_seed"].get_value()),
                                  straight_chk.get_active(), clear, state["cfg"])
        start_export(sub, sheets, ids, None, export_opts(False),
                     t("done_test", n=len(sheets[0]), c=clear))

    def file_dialog(title, action, button_label):
        dlg = Gtk.FileChooserDialog(title=title, transient_for=win, action=action)
        dlg.add_buttons(t("dlg_cancel"), Gtk.ResponseType.CANCEL, button_label, Gtk.ResponseType.OK)
        flt = Gtk.FileFilter()
        flt.set_name(t("flt_proj"))
        flt.add_pattern("*.json")
        dlg.add_filter(flt)
        if action == Gtk.FileChooserAction.SAVE:
            dlg.set_do_overwrite_confirmation(True)
            dlg.set_current_name("puzzle.json")
        path = dlg.get_filename() if dlg.run() == Gtk.ResponseType.OK else None
        dlg.destroy()
        return path

    def on_save_project(_):
        if state.get("img") is None:
            return
        path = file_dialog(t("dlg_save_proj"), Gtk.FileChooserAction.SAVE, t("dlg_save"))
        if not path:
            return
        img = state["path"]
        data = {"version": 1, "imagen": img,
                "imagen_rel": os.path.relpath(img, os.path.dirname(os.path.abspath(path))),
                "recorte": list(state["crop"]) if state.get("crop") else None,
                "recorte_activo": crop_on(), "proporcion_libre": crop_free(),
                "bordes_rectos": straight_chk.get_active(), "blanco_negro": bw_chk.get_active(),
                "numerar_pelicula": num_chk.get_active(), "marco": frame_chk.get_active(),
                "marco_con_fondo": tray_chk.get_active(),
                "impresora": printer_cb.get_active_text(), "papel": paper_cb.get_active_text()}
        data.update({key: spins[name].get_value() for name, key in PROJECT_SPINS.items()})
        try:
            project_save(path, data)
            status.set_text(t("msg_saved", name=os.path.basename(path)))
        except Exception as e:
            status.set_text(t("err_save", e=e))

    def on_open_project(_):
        path = file_dialog(t("dlg_open_proj"), Gtk.FileChooserAction.OPEN, t("dlg_open"))
        if not path:
            return
        try:
            d = project_load(path)
            base = os.path.dirname(os.path.abspath(path))
            cands = [d.get("imagen", ""), os.path.join(base, d.get("imagen_rel", ""))]
            img = next((c for c in cands if c and os.path.isfile(c)), None)
            if img is None:
                raise FileNotFoundError(t("err_no_img", name=os.path.basename(cands[0])))
        except Exception as e:
            status.set_text(t("err_open_proj", e=e))
            return
        state["noloop"] = True                        # no recalcular mientras se cargan los valores
        for name, key in PROJECT_SPINS.items():
            if key in d:
                spins[name].set_value(d[key])
        for chk, key in ((straight_chk, "bordes_rectos"), (bw_chk, "blanco_negro"),
                         (num_chk, "numerar_pelicula"), (frame_chk, "marco"),
                         (tray_chk, "marco_con_fondo"), (crop_chk, "recorte_activo"),
                         (free_chk, "proporcion_libre")):
            if key in d:
                chk.set_active(bool(d[key]))
        free_chk.set_sensitive(crop_on())
        sync_combos()
        state["noloop"] = False
        chooser.set_filename(img)
        load(crop=tuple(d["recorte"]) if d.get("recorte") else None)

    chooser.connect("file-set", load)
    for s in spins.values():
        s.connect("value-changed", recompute)
    sheet_spin.connect("value-changed",
                       lambda *_: None if state.get("lock") or "sheets" not in state else show_sheet())
    square.connect("clicked", on_square)
    crop_chk.connect("toggled", on_crop_toggle)
    straight_chk.connect("toggled", recompute)
    free_chk.connect("toggled", recompute)
    for cb, presets, a, b in DIMS:
        cb.connect("changed", on_preset, presets, a, b)
        for name in (a, b):
            spins[name].connect("value-changed", lambda *_: None if state.get("syncing") else sync_combos())
    swap_btn.connect("clicked", on_swap)
    apply_lang()
    lang_cb.connect("changed", on_lang)
    recompute()                                   # muestra el área útil desde el arranque
    button.connect("clicked", on_export)
    test_btn.connect("clicked", on_test)
    save_btn.connect("clicked", on_save_project)
    open_btn.connect("clicked", on_open_project)
    bw_chk.connect("toggled", recompute)
    num_chk.connect("toggled", recompute)
    root.pack_start(side_outer, False, False, 0)
    root.pack_start(views, True, True, 0)
    win.add(root)
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()

if __name__ == "__main__":
    gui()
