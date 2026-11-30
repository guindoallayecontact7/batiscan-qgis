"""Phase 2 : reprise après interruption, estimation de la durée, conseils."""

import os
import unittest

from commun import carre, qgis

qgis()

from qgis.core import QgsRasterLayer  # noqa: E402

from batiscan.core import conseils, estimation, reprise  # noqa: E402
from batiscan.core.image_source import SourceImage  # noqa: E402
from batiscan.core.tasks import TacheAuto  # noqa: E402
from test_integration import IMAGE, _modele, _zone_batie  # noqa: E402


class TestReprise(unittest.TestCase):
    def test_ecrire_relire_effacer(self):
        r = reprise.Reprise(reprise.cle("essai", 1), "essai")
        r.effacer()
        self.assertIsNone(r.objets((0, 0)))
        r.ecrire((0, 0), [(carre(0, 0, 10), 0.9)])
        r.ecrire((1, 0), [])
        r2 = reprise.Reprise(reprise.cle("essai", 1))
        self.assertEqual(r2.nb_faits(), 2)
        g, s = r2.objets((0, 0))[0]
        self.assertAlmostEqual(g.area(), 100.0)
        self.assertAlmostEqual(s, 0.9)
        self.assertEqual(r2.objets((1, 0)), [])
        r2.effacer()
        self.assertEqual(reprise.Reprise(reprise.cle("essai", 1)).nb_faits(), 0)

    def test_ligne_coupee_ignoree(self):
        r = reprise.Reprise(reprise.cle("coupe"))
        r.effacer()
        r.ecrire((0, 0), [(carre(0, 0, 5), 0.5)])
        with open(r.chemin, "a", encoding="utf-8") as f:
            f.write('{"bloc": [1, 0], "objets": [["01')  # interruption pendant l'écriture
        self.assertEqual(reprise.Reprise(reprise.cle("coupe")).nb_faits(), 1)
        r.effacer()

    def test_cle_stable(self):
        self.assertEqual(reprise.cle("a", {"x": 1, "y": 2}), reprise.cle("a", {"y": 2, "x": 1}))
        self.assertNotEqual(reprise.cle("a", 1), reprise.cle("a", 2))


class TestEstimationConseils(unittest.TestCase):
    def test_vitesse_apprise(self):
        estimation.apprendre("essai_test", False, 10.0, 20)
        self.assertAlmostEqual(estimation.vitesse("essai_test", False), 0.5, delta=0.26)
        self.assertEqual(estimation.texte_duree(30), "moins d'une minute")
        self.assertEqual(estimation.texte_duree(3 * 3600 + 600), "environ 3 h 10")

    def test_conseils_apres(self):
        self.assertEqual(conseils.apres(0, 0)[0][0], "attention")
        self.assertEqual(conseils.apres(100, 60)[0][0], "attention")
        self.assertEqual(conseils.apres(100, 20)[0][0], "info")

    @unittest.skipUnless(os.path.isfile(IMAGE), "image d'essai absente")
    def test_conseil_drone(self):
        couche = QgsRasterLayer(IMAGE, "drone")
        nat = conseils.resolution_native_m(couche)
        self.assertLess(nat, 0.1)
        c = conseils.avant(couche, {"id": "sahel1"}, 0.3, modeles_installes=["sahel1", "orthophoto"])
        self.assertTrue(any("Orthophoto" in t for _, t in c))
        c = conseils.avant(couche, {"id": "sahel1"}, 0.3, 1.2, 40, 600, ["sahel1"])
        self.assertTrue(any("40 vignettes" in t and "environ 10 min" in t for _, t in c))


@unittest.skipUnless(os.path.isfile(IMAGE), "image d'essai absente")
class TestRepriseReelle(unittest.TestCase):
    """Un calcul interrompu puis repris donne exactement le même résultat qu'un calcul d'une traite."""

    def test_interruption_puis_reprise(self):
        ch = _modele("sahel1")
        if not ch:
            self.skipTest("Sahel 1 absent")
        src = SourceImage(QgsRasterLayer(IMAGE, "essai"))
        zone = _zone_batie(src, 120)
        params = {"resolution": None, "seuil": None, "aire_min": 6, "regularisation": "batiment", "gpu": False}
        ancien_bloc = TacheAuto.BLOC
        TacheAuto.BLOC = 128  # plusieurs blocs sur une petite zone
        try:
            ref = TacheAuto(src, zone, src.crs, ch["onnx"], params)
            ref.preparer_reprise().effacer()
            self.assertTrue(ref._run())
            attendu = sorted(round(f.geometry().area(), 3) for f in ref.resultats)

            t1 = TacheAuto(src, zone, src.crs, ch["onnx"], params)
            rep = t1.preparer_reprise()
            ecrire = rep.ecrire
            compte = {"n": 0}

            def ecrire_puis_couper(bloc, objets):
                ecrire(bloc, objets)
                compte["n"] += 1

            rep.ecrire = ecrire_puis_couper
            t1.isCanceled = lambda: compte["n"] >= 2  # interruption après deux blocs
            self.assertFalse(t1._run())
            self.assertEqual(reprise.Reprise(rep.chemin.split(os.sep)[-1][:-6]).nb_faits(), 2)

            t2 = TacheAuto(src, zone, src.crs, ch["onnx"], params)
            t2.preparer_reprise()
            self.assertTrue(t2._run())
            self.assertEqual(t2.blocs_repris, 2)
            self.assertEqual(sorted(round(f.geometry().area(), 3) for f in t2.resultats), attendu)
            self.assertEqual(t2.reprise.nb_faits(), 0, "le fichier de reprise doit être effacé à la fin")
        finally:
            TacheAuto.BLOC = ancien_bloc


if __name__ == "__main__":
    unittest.main()
