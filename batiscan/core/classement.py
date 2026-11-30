"""Classes par règles : taille, mitoyenneté, densité du voisinage, luminosité du toit.

Ce sont des mesures, pas une interprétation : le module ne dit pas si un bâtiment est une
habitation ou une annexe, ni en quoi est son toit. Les seuils de taille suivent la distribution des
112 940 bâtiments détectés sur 60 villages du Mali (Sahel 1, 12/11/2026) : moins de 20 m² 17 %,
20 à 60 m² 51 %, 60 à 150 m² 26 %, 150 à 400 m² 5 %, plus de 400 m² 0,2 %. Les seuils de 20 et
400 m² sont ceux du marquage « à vérifier » et du motif « grand_fusion_possible ».
"""

import math

import cv2
import numpy as np
from qgis.core import QgsField, QgsRectangle, QgsSpatialIndex
from qgis.PyQt.QtCore import QMetaType

CLASSES_TAILLE = ((20.0, "petit"), (60.0, "moyen"), (150.0, "grand"), (400.0, "tres_grand"), (math.inf, "exceptionnel"))
CONTACT_M = 1.0  # deux bâtiments à moins de 1 m se touchent (mur mitoyen ou fente de séparation)
RAYON_DENSITE_M = 50.0
CHAMPS = (("classe_taille", QMetaType.Type.QString), ("nb_mitoyens", QMetaType.Type.Int),
          ("densite_ha", QMetaType.Type.Double), ("luminosite_toit", QMetaType.Type.Double))


def champs():
    return [QgsField(n, t) for n, t in CHAMPS]


def classe_taille(surface_m2):
    for seuil, nom in CLASSES_TAILLE:
        if surface_m2 < seuil:
            return nom
    return CLASSES_TAILLE[-1][1]


def classer(geoms, upm, source=None, surfaces_m2=None, annule=None, progression=None):
    """geoms : géométries dans un SCR métrique (upm unités par mètre) ; source : core.image_source.SourceImage
    dans le même SCR, optionnelle (luminosité du toit). Renvoie une liste de dict alignée sur geoms."""
    n = len(geoms)
    index = QgsSpatialIndex()
    centres = []
    for i, g in enumerate(geoms):
        index.addFeature(i, g.boundingBox())
        centres.append(g.centroid().asPoint())
    index_c = QgsSpatialIndex()
    for i, c in enumerate(centres):
        index_c.addFeature(i, QgsRectangle(c.x(), c.y(), c.x(), c.y()))
    contact, r = CONTACT_M * upm, RAYON_DENSITE_M * upm
    surface_cercle_ha = math.pi * RAYON_DENSITE_M ** 2 / 1e4
    sortie = []
    for i, g in enumerate(geoms):
        if annule and annule():
            return None
        bb = QgsRectangle(g.boundingBox())
        bb.grow(contact)
        voisins = sum(1 for j in index.intersects(bb) if j != i and geoms[j].distance(g) <= contact)
        c = centres[i]
        proches = sum(1 for j in index_c.intersects(QgsRectangle(c.x() - r, c.y() - r, c.x() + r, c.y() + r))
                      if math.hypot(centres[j].x() - c.x(), centres[j].y() - c.y()) <= r)
        s = surfaces_m2[i] if surfaces_m2 is not None else g.area() / upm ** 2
        sortie.append({"classe_taille": classe_taille(s), "nb_mitoyens": voisins,
                       "densite_ha": round(proches / surface_cercle_ha, 1), "luminosite_toit": None})
        if progression and i % 200 == 0:
            progression(50.0 * i / max(n, 1))
    if source is not None:
        for i, l in enumerate(luminosites(source, geoms, upm, annule)):
            sortie[i]["luminosite_toit"] = l
            if progression and i % 200 == 0:
                progression(50.0 + 50.0 * i / max(n, 1))
    return sortie


def luminosites(source, geoms, upm, annule=None, res_m=0.3, bloc_m=150.0):
    """Luminosité moyenne L* (0 noir, 100 blanc) des pixels de chaque toit, lue par blocs d'image."""
    out = [None] * len(geoms)
    if not geoms:
        return out
    pas, cote = res_m * upm, bloc_m * upm
    paquets = {}
    for i, g in enumerate(geoms):
        c = g.centroid().asPoint()
        paquets.setdefault((math.floor(c.x() / cote), math.floor(c.y() / cote)), []).append(i)
    for (bx, by), ids in paquets.items():
        if annule and annule():
            break
        bb = QgsRectangle()
        for i in ids:
            bb.combineExtentWith(geoms[i].boundingBox())
        x0, y1 = bb.xMinimum() - pas, bb.yMaximum() + pas
        w = int(math.ceil(bb.width() / pas)) + 2
        h = int(math.ceil(bb.height() / pas)) + 2
        img = source.read(QgsRectangle(x0, y1 - h * pas, x0 + w * pas, y1), w, h)
        if img is None or not img.any():
            continue
        lab = cv2.cvtColor(img, cv2.COLOR_RGB2LAB)
        for i in ids:
            m = np.zeros((h, w), np.uint8)
            for part in _parties(geoms[i]):
                pts = np.array([[(p.x() - x0) / pas, (y1 - p.y()) / pas] for p in part[0]], np.int32)
                cv2.fillPoly(m, [pts], 1)
            if m.any():
                out[i] = round(float(lab[..., 0][m > 0].mean()) * 100.0 / 255.0, 1)
    return out


def _parties(g):
    return g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]

