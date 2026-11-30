"""Phase 4 : corrections réutilisées pour réentraîner, fiches de modèles, rideau."""

import glob
import os
import tempfile
import unittest

import numpy as np

from commun import carre, qgis

qgis()

import cv2  # noqa: E402
from qgis.core import QgsCoordinateReferenceSystem, QgsFeature, QgsRasterLayer  # noqa: E402

from batiscan.core import jeu_relecture, relecture  # noqa: E402
from batiscan.core.image_source import SourceImage  # noqa: E402
from batiscan.core.tasks import champs_emprises, couche_memoire  # noqa: E402
from test_integration import IMAGE, _zone_batie  # noqa: E402


class TestMasque(unittest.TestCase):
    def test_valeurs(self):
        m = jeu_relecture.masque([carre(10, -30, 10)], [carre(40, -30, 6)], [carre(10, -60, 8)],
                                 0.0, 0.0, 100, 1.0, 1.0)
        self.assertEqual(m[25, 15], 1)  # intérieur du bâtiment relu
        self.assertEqual(m[25, 43], 3)  # faux positif
        self.assertEqual(m[56, 14], 255)  # objet non relu
        self.assertEqual(m[95, 95], 255)  # loin de tout : ignoré
        self.assertEqual(m[25, 7], 0)  # à 3 m d'un objet relu : fond
        self.assertEqual(m[25, 3], 255)  # à 7 m : au-delà des abords, ignoré
        self.assertIn(2, np.unique(m))  # contour

    def test_supprimes_gardes_a_l_enregistrement(self):
        feats = []
        for i in range(3):
            f = QgsFeature(champs_emprises())
            f.setGeometry(carre(500000 + 15 * i, 1400000, 10))
            f.setAttributes([None, 0, "auto", "a_verifier", 0.5, "rectangle", 100.0, "t", "2026-11-30"])
            feats.append(f)
        c = couche_memoire("t", QgsCoordinateReferenceSystem("EPSG:32629"), "Polygon", champs_emprises(), feats)
        r = relecture.Relecture(c)
        r.demarrer()
        ids = sorted(c.allFeatureIds())
        r.supprimer([ids[2]])
        r.accepter([ids[0]])
        ok, _ = r.enregistrer()
        self.assertTrue(ok)
        self.assertEqual(len(r.supprimes), 1)
        self.assertAlmostEqual(r.supprimes[0].area(), 100.0)


@unittest.skipUnless(os.path.isfile(IMAGE), "image d'essai absente")
class TestJeuReel(unittest.TestCase):
    def test_export(self):
        src = SourceImage(QgsRasterLayer(IMAGE, "abidjan"))
        z = _zone_batie(src, 80)
        c = z.center()
        upm = src.units_per_meter(c)
        relus = [carre(c.x() - 10 * upm, c.y(), 8 * upm)]
        faux = [carre(c.x() + 10 * upm, c.y(), 5 * upm)]
        d = tempfile.mkdtemp()
        t = jeu_relecture.TacheJeuRelecture(src, relus, faux, [], d, "essai abidjan", 0.3, 256)
        self.assertTrue(t.run())
        self.assertGreater(t.n, 0)
        msk = sorted(glob.glob(os.path.join(t.dossier, "msk_*.png")))
        self.assertEqual(len(msk), t.n)
        self.assertEqual(len(glob.glob(os.path.join(t.dossier, "img_*.png"))), t.n)
        valeurs = set()
        for p in msk:
            valeurs |= set(np.unique(cv2.imread(p, cv2.IMREAD_UNCHANGED)).tolist())
        self.assertTrue({1, 2, 3, 255} <= valeurs, valeurs)
        self.assertTrue(os.path.isfile(os.path.join(t.dossier, "LISEZMOI.txt")))


class TestFichesConseil(unittest.TestCase):
    def test_fiche(self):
        from batiscan.core import fiches
        self.assertIn("0,70", fiches.texte({"id": "sahel1", "description": "x"}))
        self.assertIn("0,60", fiches.texte({"id": "prive_orthophoto"}))
        self.assertEqual(fiches.texte({"id": "inconnu"}), "")

    @unittest.skipUnless(os.path.isfile(IMAGE), "image d'essai absente")
    def test_modele_conseille_drone(self):
        from batiscan.core import conseils
        c = QgsRasterLayer(IMAGE, "drone")
        self.assertEqual(conseils.modele_conseille(c, {"id": "sahel1"}, ["sahel1", "orthophoto"]), "orthophoto")
        self.assertIsNone(conseils.modele_conseille(c, {"id": "sahel1"}, ["sahel1"]))
        self.assertIsNone(conseils.modele_conseille(c, {"id": "deepness_ramp"}, ["orthophoto"]))


@unittest.skipUnless(os.path.isfile(IMAGE), "image d'essai absente")
class TestRideau(unittest.TestCase):
    def test_rideau(self):
        from qgis.core import QgsProject
        from qgis.gui import QgsMapCanvas

        from batiscan.ui.rideau import OutilRideau
        r = QgsRasterLayer(IMAGE, "drone")
        QgsProject.instance().addMapLayer(r)
        canvas = QgsMapCanvas()
        canvas.resize(400, 300)
        canvas.setDestinationCrs(r.crs())
        canvas.setLayers([r])
        canvas.setExtent(_zone_batie(SourceImage(r), 100))
        fini = []
        outil = OutilRideau(canvas, r, lambda: fini.append(True))
        canvas.setMapTool(outil)
        noeud = QgsProject.instance().layerTreeRoot().findLayer(r.id())
        self.assertFalse(noeud.itemVisibilityChecked())
        outil.job.waitForFinished()
        outil.calque.image = outil.job.renderedImage()
        self.assertFalse(outil.calque.image.isNull())
        outil._placer(120)
        self.assertEqual(outil.calque.x, 120)
        canvas.unsetMapTool(outil)
        self.assertTrue(noeud.itemVisibilityChecked())
        self.assertEqual(fini, [True])
        QgsProject.instance().removeAllMapLayers()


if __name__ == "__main__":
    unittest.main()
