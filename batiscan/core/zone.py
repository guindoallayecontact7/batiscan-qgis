"""Zone de détection autre qu'un rectangle : polygones d'une couche, polygone dessiné, cercle autour d'un point.

La zone est une QgsGeometry dans le SCR de l'image. Les pixels hors de la zone (élargie d'une
marge) sont mis à zéro avant le modèle : les vignettes entièrement vides ne sont pas calculées,
ce qui compte avec l'abonnement. Un bâtiment est gardé si un point de sa surface est dans la zone,
pour ne pas couper les toits à la limite.
"""

import cv2
import numpy as np
from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsProject, QgsWkbTypes

MARGE_M = 30.0  # largeur gardée autour de la zone pour voir les toits qui la chevauchent


class ZoneVide(ValueError):
    pass


def depuis_couche(couche, crs_image, selection=False):
    """Union des polygones d'une couche (ou de sa sélection), dans le SCR de l'image."""
    entites = couche.selectedFeatures() if selection else couche.getFeatures()
    tr = QgsCoordinateTransform(couche.crs(), crs_image, QgsProject.instance())
    geoms = []
    for f in entites:
        g = QgsGeometry(f.geometry())
        if g.isEmpty() or QgsWkbTypes.geometryType(g.wkbType()) != QgsWkbTypes.GeometryType.PolygonGeometry:
            continue
        g.transform(tr)
        geoms.append(g.makeValid())
    if not geoms:
        raise ZoneVide("aucun polygone " + ("sélectionné " if selection else "") + f"dans « {couche.name()} »")
    return QgsGeometry.unaryUnion(geoms)


def depuis_dessin(geom, crs_dessin, crs_image):
    g = QgsGeometry(geom)
    if g.isEmpty() or g.area() <= 0:
        raise ZoneVide("aucun polygone dessiné")
    g.transform(QgsCoordinateTransform(crs_dessin, crs_image, QgsProject.instance()))
    return g.makeValid()


def epsg_utm(point, crs_point):
    """Code EPSG du fuseau UTM WGS 84 qui contient le point."""
    wgs = QgsCoordinateReferenceSystem("EPSG:4326")
    p = QgsCoordinateTransform(crs_point, wgs, QgsProject.instance()).transform(point)
    fuseau = min(60, max(1, int((p.x() + 180) // 6) + 1))
    return f"EPSG:{(32600 if p.y() >= 0 else 32700) + fuseau}"


def cercle(point, crs_point, rayon_m, source):
    """Disque de `rayon_m` mètres autour du point, dans le SCR de l'image.

    Construit dans le fuseau UTM du point : le rayon est juste même si l'image est en degrés
    ou en Web Mercator.
    """
    utm = QgsCoordinateReferenceSystem(epsg_utm(point, crs_point))
    c = QgsCoordinateTransform(crs_point, utm, QgsProject.instance()).transform(point)
    g = QgsGeometry.fromPointXY(c).buffer(rayon_m, 72)
    g.transform(QgsCoordinateTransform(utm, source.crs, QgsProject.instance()))
    return g


def elargir(zone, upm, marge_m=MARGE_M):
    return zone.buffer(marge_m * upm, 8)


def masque(zone, x0, y0, w, h, step):
    """Masque booléen (h, w) des pixels de la fenêtre (coin haut-gauche x0, y0) qui sont dans la zone."""
    m = np.zeros((h, w), bool)
    for poly in zone.asMultiPolygon() if zone.isMultipart() else [zone.asPolygon()]:
        anneaux = []
        for anneau in poly:
            # centre du pixel c = x0 + (c + 0,5) × step ; 4 bits de sous-pixel pour cv2
            pts = np.array([[(p.x() - x0) / step - 0.5, (y0 - p.y()) / step - 0.5] for p in anneau])
            anneaux.append(np.round(pts * 16).astype(np.int32))
        if not anneaux:
            continue
        partie = np.zeros((h, w), np.uint8)
        cv2.fillPoly(partie, anneaux[:1], 1, cv2.LINE_8, 4)
        if len(anneaux) > 1:
            cv2.fillPoly(partie, anneaux[1:], 0, cv2.LINE_8, 4)
        m |= partie.astype(bool)
    return m


class Filtre:
    """Test rapide « ce bâtiment est-il dans la zone ? »."""

    def __init__(self, zone):
        self.moteur = QgsGeometry.createGeometryEngine(zone.constGet())
        self.moteur.prepareGeometry()

    def garde(self, geom):
        return self.moteur.intersects(geom.pointOnSurface().constGet())
