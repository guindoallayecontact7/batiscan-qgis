"""Phase 3 : murs mitoyens et classification par règles."""

import unittest

from commun import carre, qgis

qgis()

from qgis.core import QgsApplication, QgsFeature, QgsVectorLayer  # noqa: E402

from batiscan.core import classement, mitoyens  # noqa: E402
from batiscan.traitements.fournisseur import FournisseurBatiScan  # noqa: E402


def _objets(*geoms):
    return [(g, "rectangle", 0.9) for g in geoms]


class TestMitoyens(unittest.TestCase):
    def test_fente_partagee_sans_chevauchement(self):
        a, b = carre(0, 0, 10), carre(10.4, 0, 10)  # fente de 40 cm sur 10 m
        (ga, *_), (gb, *_) = mitoyens.accrocher(_objets(a, b), 1.0)[0]
        self.assertAlmostEqual(ga.distance(gb), 0.0, places=6)
        self.assertLess(ga.intersection(gb).area(), 1e-6)
        self.assertAlmostEqual(ga.area() + gb.area(), 204.0, delta=0.5)
        # murs extérieurs inchangés
        for g, bb in ((ga, a), (gb, b)):
            self.assertAlmostEqual(g.boundingBox().yMaximum(), 10.0, places=6)
            self.assertAlmostEqual(g.boundingBox().yMinimum(), 0.0, places=6)
        self.assertAlmostEqual(ga.boundingBox().xMinimum(), 0.0, places=6)
        self.assertAlmostEqual(gb.boundingBox().xMaximum(), 20.4, places=6)

    def test_angle_seul_laisse(self):
        a, b = carre(0, 0, 10), carre(10.4, 10.4, 10)  # ne se font face que par un coin
        res, murs = mitoyens.accrocher(_objets(a, b), 1.0)
        self.assertEqual(murs, 0)
        self.assertAlmostEqual(res[0][0].area(), 100.0)

    def test_fente_trop_large_laissee(self):
        res, murs = mitoyens.accrocher(_objets(carre(0, 0, 10), carre(11.5, 0, 10)), 1.0)
        self.assertEqual(murs, 0)

    def test_rangee_de_trois(self):
        geoms = [carre(i * 10.3, 0, 10) for i in range(3)]
        res, murs = mitoyens.accrocher(_objets(*geoms), 1.0)
        self.assertEqual(murs, 2)
        g = [r[0] for r in res]
        for i in range(3):
            for k in range(i + 1, 3):
                self.assertLess(g[i].intersection(g[k]).area(), 1e-6)
        self.assertAlmostEqual(g[0].distance(g[1]), 0.0, places=6)
        self.assertAlmostEqual(g[1].distance(g[2]), 0.0, places=6)


class TestClassement(unittest.TestCase):
    def test_classes_de_taille(self):
        self.assertEqual(classement.classe_taille(12), "petit")
        self.assertEqual(classement.classe_taille(45), "moyen")
        self.assertEqual(classement.classe_taille(100), "grand")
        self.assertEqual(classement.classe_taille(300), "tres_grand")
        self.assertEqual(classement.classe_taille(500), "exceptionnel")

    def test_mitoyens_et_densite(self):
        geoms = [carre(0, 0, 10), carre(10.5, 0, 10), carre(60, 60, 4)]
        r = classement.classer(geoms, 1.0)
        self.assertEqual([x["nb_mitoyens"] for x in r], [1, 1, 0])
        self.assertEqual(r[2]["classe_taille"], "petit")
        # rayon de 50 m : les deux premiers se voient, le troisième (à ~70 m) est seul
        self.assertAlmostEqual(r[0]["densite_ha"], round(2 / 0.785398, 1), delta=0.1)
        self.assertAlmostEqual(r[2]["densite_ha"], round(1 / 0.785398, 1), delta=0.1)

    def test_algorithme_classer(self):
        reg = QgsApplication.processingRegistry()
        if reg.providerById("batiscan") is None:
            reg.addProvider(FournisseurBatiScan())
        c = QgsVectorLayer("Polygon?crs=EPSG:32629&field=surface_m2:double", "b", "memory")
        feats = []
        for g, s in ((carre(500000, 1400000, 10), 100.0), (carre(500010.5, 1400000, 4), 16.0)):
            f = QgsFeature(c.fields())
            f.setGeometry(g)
            f["surface_m2"] = s
            feats.append(f)
        c.dataProvider().addFeatures(feats)
        from qgis.core import QgsProcessingContext, QgsProcessingFeedback, QgsProject
        algo = reg.createAlgorithmById("batiscan:classer")
        ctx = QgsProcessingContext()
        ctx.setProject(QgsProject.instance())
        params = {"INPUT": c, "OUTPUT": "memory:"}
        self.assertTrue(algo.prepare(params, ctx, QgsProcessingFeedback()))
        res = algo.runPrepared(params, ctx, QgsProcessingFeedback())
        out = ctx.getMapLayer(res["OUTPUT"]) if isinstance(res["OUTPUT"], str) else res["OUTPUT"]
        vals = sorted((f["classe_taille"], f["nb_mitoyens"]) for f in out.getFeatures())
        self.assertEqual(vals, [("grand", 1), ("petit", 1)])


if __name__ == "__main__":
    unittest.main()
