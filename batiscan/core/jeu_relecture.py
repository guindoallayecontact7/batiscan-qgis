"""Jeu d'entraînement tiré d'une relecture : chaque correction devient un exemple pour le modèle.

Format des scripts du dossier « entrainement » (03_entrainer.py) : un dossier <nom>_<source> avec des
paires img_LLL_CCC.png (RVB) et msk_LLL_CCC.png, valeurs du masque :
  1 intérieur d'un bâtiment relu (accepté, ajouté, corrigé, fusionné), 2 son contour ;
  3 objet supprimé à la relecture (faux positif : fond que le modèle prenait pour du bâti) ;
  0 fond, seulement à moins de ABORDS_M d'un objet relu ou supprimé ;
  255 ignoré : objets non relus et tout le reste, où un toit oublié pourrait se cacher.
"""

import math
import os
import re
import traceback
from datetime import date

import cv2
import numpy as np
from qgis.core import QgsRectangle, QgsSpatialIndex, QgsTask
from qgis.PyQt.QtCore import pyqtSignal

ABORDS_M = 5.0
IGNORE = 255
RELUS = ("accepte", "ajoute", "corrige", "fusionne")


def _anneaux(g, x0, y1, pas):
    for poly in (g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]):
        if poly:
            yield [np.array([[(p.x() - x0) / pas, (y1 - p.y()) / pas] for p in r], np.int32) for r in poly]


def _remplir(m, g, x0, y1, pas, val):
    for a in _anneaux(g, x0, y1, pas):
        cv2.fillPoly(m, [a[0]], val)
        for trou in a[1:]:
            cv2.fillPoly(m, [trou], 0)


def masque(relus, faux, autres, x0, y1, taille, pas, upm):
    """Masque (taille × taille) d'une vignette dont le coin haut-gauche est (x0, y1)."""
    inst = np.zeros((taille, taille), np.int32)
    for k, g in enumerate(relus):
        _remplir(inst, g, x0, y1, pas, k + 1)
    fx = np.zeros((taille, taille), np.uint8)
    for g in faux:
        _remplir(fx, g, x0, y1, pas, 1)
    ign = np.zeros((taille, taille), np.uint8)
    for g in autres:
        _remplir(ign, g, x0, y1, pas, 1)
    bat = inst > 0
    noyau = np.ones((3, 3), np.uint8)
    lab = inst.astype(np.float32)
    bord = (cv2.dilate(lab, noyau) != cv2.erode(lab, noyau))
    bord = cv2.dilate(bord.astype(np.uint8), noyau).astype(bool) & cv2.dilate(bat.astype(np.uint8), noyau).astype(bool)
    r = max(1, int(round(ABORDS_M * upm / pas)))
    disque = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    connu = cv2.dilate((bat | (fx > 0)).astype(np.uint8), disque)
    m = np.full((taille, taille), IGNORE, np.uint8)
    m[connu > 0] = 0
    m[(fx > 0) & ~bat] = 3
    m[cv2.dilate(ign, noyau, iterations=2) > 0] = IGNORE
    m[bat] = 1
    m[bord] = 2
    return m


class TacheJeuRelecture(QgsTask):
    termine = pyqtSignal(object)

    def __init__(self, source, relus, faux, autres, dossier, nom, res_m=0.3, taille=512):
        """Géométries dans le SCR de l'image ; relus : bâtiments vérifiés ; faux : objets supprimés ;
        autres : objets non relus (ignorés)."""
        super().__init__("BatiScan : jeu d'entraînement depuis la relecture", QgsTask.Flag.CanCancel)
        self.source, self.relus, self.faux, self.autres = source, relus, faux, autres
        self.res, self.T = res_m, taille
        propre = re.sub(r"[^A-Za-z0-9_-]+", "_", nom).strip("_") or "relecture"
        self.dossier = os.path.join(dossier, f"{propre}_{date.today().strftime('%Y%m%d')}")
        self.n = 0
        self.erreur = None

    def run(self):
        try:
            return self._run()
        except Exception:
            self.erreur = traceback.format_exc()
            return False

    def finished(self, ok):
        self.termine.emit(self)

    def _run(self):
        cibles = self.relus + self.faux
        if not cibles:
            return True
        bb = QgsRectangle()
        for g in cibles:
            bb.combineExtentWith(g.boundingBox())
        upm = self.source.units_per_meter(bb.center())
        pas = self.res * upm
        cote = self.T * pas
        index = {}
        for nom, liste in (("relus", self.relus), ("faux", self.faux), ("autres", self.autres)):
            ix = QgsSpatialIndex()
            for i, g in enumerate(liste):
                ix.addFeature(i, g.boundingBox())
            index[nom] = ix
        os.makedirs(self.dossier, exist_ok=True)
        nx, ny = math.ceil(bb.width() / cote), math.ceil(bb.height() / cote)
        for j in range(ny):
            for i in range(nx):
                if self.isCanceled():
                    return False
                x0, y1 = bb.xMinimum() + i * cote, bb.yMaximum() - j * cote
                ext = QgsRectangle(x0, y1 - cote, x0 + cote, y1)
                r = [self.relus[k] for k in index["relus"].intersects(ext)]
                f = [self.faux[k] for k in index["faux"].intersects(ext)]
                if not r and not f:
                    continue
                a = [self.autres[k] for k in index["autres"].intersects(ext)]
                img = self.source.read(ext, self.T, self.T)
                if not img.any():
                    continue
                m = masque(r, f, a, x0, y1, self.T, pas, upm)
                cv2.imwrite(os.path.join(self.dossier, f"img_{j:03d}_{i:03d}.png"), img[..., ::-1])
                cv2.imwrite(os.path.join(self.dossier, f"msk_{j:03d}_{i:03d}.png"), m)
                self.n += 1
            self.setProgress(100.0 * (j + 1) / ny)
        with open(os.path.join(self.dossier, "LISEZMOI.txt"), "w", encoding="utf-8") as fh:
            fh.write(f"Jeu d'entraînement BatiScan tiré d'une relecture\nImage : {self.source.name}\n"
                     f"Résolution : {self.res} m/px ; vignettes de {self.T} px : {self.n}\n"
                     f"Bâtiments relus : {len(self.relus)} ; objets supprimés (faux positifs) : {len(self.faux)} ; "
                     f"objets non relus (ignorés) : {len(self.autres)}\n"
                     "Masques : 0 fond (abords des objets relus), 1 intérieur, 2 contour, 3 faux positif, 255 ignoré.\n"
                     "Utilisable avec entrainement/03_entrainer.py (option --jeux-sup).\n")
        return True
