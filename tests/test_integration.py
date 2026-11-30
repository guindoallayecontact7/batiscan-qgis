"""Essais sur une vraie image (ignorés si l'image ou les modèles manquent).

BATISCAN_IMAGE_ESSAI : GeoTIFF RVB (par défaut l'orthophoto d'Abidjan du dossier de travail)
BATISCAN_MODELES : dossier des modèles téléchargés (SAM), par défaut celui du profil QGIS Allaye
"""

import os
import unittest

from commun import qgis

TRAVAIL = os.path.expanduser("~/Documents/BatiScan_travail")
IMAGE = os.environ.get("BATISCAN_IMAGE_ESSAI",
                       os.path.join(TRAVAIL, "drone_abidjan_20261113/odm/resultats/odm_orthophoto.tif"))
os.environ.setdefault("BATISCAN_MODELES", os.path.expandvars(
    r"%APPDATA%\QGIS\QGIS3\profiles\Allaye\batiscan\modeles"))

qgis()

import numpy as np  # noqa: E402
from qgis.core import QgsGeometry, QgsPointXY, QgsRasterLayer, QgsRectangle  # noqa: E402

from batiscan.core import models, relecture  # noqa: E402
from batiscan.core.image_source import SourceImage  # noqa: E402
from batiscan.core.sam_onnx import SamOnnx  # noqa: E402
from batiscan.core.tasks import TacheAuto  # noqa: E402


def _modele(ident):
    m = next((m for m in models.tous() if m["id"] == ident), None)
    return models.chemins(m) if m else None


def _zone_batie(source, cote_m=60):
    """Petite zone au centre de la partie de l'image qui contient des pixels."""
    ext = source.extent
    img = source.read(ext, 200, 200)
    ys, xs = np.nonzero(img.max(axis=2) > 0)
    i = len(ys) // 2
    ordre = np.argsort(ys * 1000 + xs)
    y, x = ys[ordre[i]], xs[ordre[i]]
    cx = ext.xMinimum() + (x + 0.5) * ext.width() / 200
    cy = ext.yMaximum() - (y + 0.5) * ext.height() / 200
    d = cote_m / 2 * source.units_per_meter(QgsPointXY(cx, cy))
    return QgsRectangle(cx - d, cy - d, cx + d, cy + d)


@unittest.skipUnless(os.path.isfile(IMAGE), "image d'essai absente")
class TestImageReelle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.couche = QgsRasterLayer(IMAGE, "essai")
        assert cls.couche.isValid()
        cls.source = SourceImage(cls.couche)
        cls.zone = _zone_batie(cls.source)

    def _detecter(self):
        ch = _modele("sahel1")
        if not ch:
            self.skipTest("modèle Sahel 1 absent")
        t = TacheAuto(self.source, self.zone, self.source.crs, ch["onnx"],
                      {"resolution": None, "seuil": None, "aire_min": 6, "regularisation": "batiment", "gpu": False})
        self.assertTrue(t._run(), getattr(t, "erreur", ""))
        return t.resultats

    def test_detection_puis_contour_sam(self):
        res = self._detecter()
        self.assertGreater(len(res), 0)
        ch = _modele("mobilesam") or _modele("sam_vit_b")
        if not ch:
            self.skipTest("modèle SAM absent")
        sam = SamOnnx(ch["encodeur"], ch["decodeur"], ch.get("canevas", (682, 1024)), False)
        contour = relecture.ContourInteractif(self.source, sam, 0.3)
        reussis = 0
        for f in sorted(res, key=lambda f: -f.geometry().area())[:5]:
            g = f.geometry()  # même SCR que l'image ici
            contour.effacer()
            r = contour.cliquer(g.pointOnSurface().asPoint(), True)
            if r is None:
                continue
            geom = r[0]
            iou = geom.intersection(g).area() / geom.combine(g).area()
            if iou > 0.3:
                reussis += 1
            # un clic négatif juste à côté du toit corrige sans planter et garde un contour
            bb = g.boundingBox()
            r2 = contour.cliquer(QgsPointXY(bb.xMaximum() + 1.0, bb.center().y()), False)
            self.assertTrue(r2 is None or isinstance(r2[0], QgsGeometry))
        self.assertGreater(reussis, 0, "SAM ne retrouve aucun des bâtiments détectés")


if __name__ == "__main__":
    unittest.main()
