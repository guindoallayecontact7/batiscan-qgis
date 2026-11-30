"""Algorithmes Processing : enregistrement du fournisseur, état, détection sur l'image d'essai."""

import os
import tempfile
import unittest

from commun import qgis
from test_integration import IMAGE, _modele, _zone_batie

qgis()

from qgis.analysis import QgsNativeAlgorithms  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsApplication,
    QgsFeature,
    QgsGeometry,
    QgsProcessingContext,
    QgsProcessingFeedback,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
)

from batiscan.core.image_source import SourceImage  # noqa: E402
from batiscan.traitements.algorithmes import _modeles  # noqa: E402
from batiscan.traitements.fournisseur import FournisseurBatiScan  # noqa: E402

FOURNISSEUR = FournisseurBatiScan()
QgsApplication.processingRegistry().addProvider(QgsNativeAlgorithms())
QgsApplication.processingRegistry().addProvider(FOURNISSEUR)


def _lancer(ident, params):
    algo = QgsApplication.processingRegistry().createAlgorithmById(ident)
    ctx = QgsProcessingContext()
    ctx.setProject(QgsProject.instance())
    fb = QgsProcessingFeedback()
    ok = algo.prepare(params, ctx, fb)
    assert ok, ident
    res = algo.runPrepared(params, ctx, fb)
    res = algo.postProcess(ctx, fb) or res
    return res, ctx


class TestFournisseur(unittest.TestCase):
    def test_algorithmes_enregistres(self):
        ids = {a.id() for a in FOURNISSEUR.algorithms()}
        self.assertEqual(ids, {"batiscan:etat", "batiscan:detecter", "batiscan:contour_points", "batiscan:classer"})

    def test_etat(self):
        res, _ = _lancer("batiscan:etat", {})
        self.assertIn(res["PRET"], ("oui", "non"))
        self.assertTrue(res["VERSION"])


@unittest.skipUnless(os.path.isfile(IMAGE), "image d'essai absente")
class TestDetecter(unittest.TestCase):
    def test_detecter_dans_une_zone_polygone(self):
        if not _modele("sahel1"):
            self.skipTest("Sahel 1 absent")
        raster = QgsRasterLayer(IMAGE, "essai")
        QgsProject.instance().addMapLayer(raster)
        zone = _zone_batie(SourceImage(raster))
        lim = QgsVectorLayer(f"Polygon?crs={raster.crs().authid()}", "zone", "memory")
        f = QgsFeature()
        f.setGeometry(QgsGeometry.fromRect(zone))
        lim.dataProvider().addFeatures([f])
        QgsProject.instance().addMapLayer(lim)
        sortie = os.path.join(tempfile.mkdtemp(), "batiments.gpkg")
        res, _ = _lancer("batiscan:detecter", {"INPUT": raster.id(), "ZONE": lim.id(), "MODELE": 0,
                                               "GPU": False, "OUTPUT": sortie})
        self.assertGreater(res["NB_BATIMENTS"], 0)
        out = QgsVectorLayer(res["OUTPUT"], "sortie", "ogr")
        self.assertEqual(out.featureCount(), res["NB_BATIMENTS"])
        self.assertGreaterEqual(out.fields().indexOf("fiabilite"), 0)
        # toutes les emprises restent dans la zone
        self.assertTrue(all(QgsGeometry.fromRect(zone).intersects(g.geometry()) for g in out.getFeatures()))
        # classes et luminosité du toit lue sur l'image
        res3, ctx3 = _lancer("batiscan:classer", {"INPUT": out, "IMAGE": raster.id(), "OUTPUT": "memory:"})
        cl = ctx3.getMapLayer(res3["OUTPUT"])
        lums = [f["luminosite_toit"] for f in cl.getFeatures()] if cl is not None else []
        self.assertTrue(lums and sum(v is not None for v in lums) > 0.9 * len(lums))
        self.assertTrue(all(0 <= v <= 100 for v in lums if v is not None))
        # emprises SAM à partir des centres des bâtiments détectés
        ids_sam = [m for m in ("mobilesam", "sam_vit_b") if _modele(m)]
        if ids_sam:
            pts = QgsVectorLayer(f"Point?crs={out.crs().authid()}", "points", "memory")
            feats = []
            for g in list(out.getFeatures())[:8]:
                p = QgsFeature()
                p.setGeometry(g.geometry().pointOnSurface())
                feats.append(p)
            pts.dataProvider().addFeatures(feats)
            QgsProject.instance().addMapLayer(pts)
            noms = [m["id"] for m in _modeles("sam")]
            res2, _ = _lancer("batiscan:contour_points", {"INPUT": raster.id(), "POINTS": pts.id(),
                                                          "MODELE": noms.index(ids_sam[0]), "GPU": False,
                                                          "OUTPUT": "memory:"})
            self.assertGreater(res2["NB_EMPRISES"], 0)
            self.assertLessEqual(res2["NB_EMPRISES"] + res2["NB_ECHECS"], len(feats))
        QgsProject.instance().removeAllMapLayers()


if __name__ == "__main__":
    unittest.main()
