"""Tests des fonctions de géométrie : masques, instances, formes, zones."""

import unittest

import numpy as np

from commun import carre, qgis

qgis()

from batiscan.core import formes, vectorize  # noqa: E402
from batiscan.core import zone as zones  # noqa: E402


class TestVectorize(unittest.TestCase):
    def test_masque_en_polygone_garde_la_surface(self):
        m = np.zeros((40, 40), bool)
        m[10:30, 5:25] = True  # 20 × 20 pixels
        geoms = vectorize.mask_to_geometries(m, (0.0, 40.0, 1.0, 1.0))
        self.assertEqual(len(geoms), 1)
        self.assertAlmostEqual(geoms[0].area(), 400.0, delta=8.0)

    def test_masque_avec_trou(self):
        m = np.zeros((40, 40), bool)
        m[5:35, 5:35] = True
        m[15:25, 15:25] = False
        g = vectorize.mask_to_geometries(m, (0.0, 40.0, 1.0, 1.0))[0]
        self.assertAlmostEqual(g.area(), 900 - 100, delta=20.0)

    def test_graines_separent_deux_maisons_accolees(self):
        prob = np.zeros((20, 40), np.float32)
        prob[5:15, 5:35] = 0.9  # une seule tache « bâtiment »
        interieur = np.zeros_like(prob)
        interieur[7:13, 7:18] = 0.9  # deux intérieurs séparés par un contour
        interieur[7:13, 22:33] = 0.9
        lab = vectorize.etiqueter(prob, interieur, 0.5)
        self.assertEqual(len(set(np.unique(lab)) - {0}), 2)

    def test_sans_interieur_une_tache_un_batiment(self):
        prob = np.zeros((20, 40), np.float32)
        prob[5:15, 5:15] = 0.9
        prob[5:15, 25:35] = 0.9
        lab = vectorize.etiqueter(prob, None, 0.5)
        self.assertEqual(len(set(np.unique(lab)) - {0}), 2)

    def test_regularisation_rectangle(self):
        g, forme = vectorize.regularize(carre(0, 0, 10), "auto", tolerance=0.3)
        self.assertEqual(forme, "rectangle")
        self.assertAlmostEqual(g.area(), 100.0, delta=1.0)


class TestFormes(unittest.TestCase):
    def test_aucun_chevauchement(self):
        # deux toits qui se recouvrent de 1 m : les formes finales ne se superposent plus
        items = [(carre(0, 0, 10), 0.9), (carre(9, 0, 10), 0.8), (carre(40, 40, 8), 0.95)]
        objets = formes.construire(items, 1.0)
        self.assertGreaterEqual(len(objets), 2)
        for i, (a, _, _) in enumerate(objets):
            for b, _, _ in objets[i + 1:]:
                self.assertLess(a.intersection(b).area(), 0.01)

    def test_debris_supprimes(self):
        objets = formes.construire([(carre(0, 0, 1.5), 0.9)], 1.0)  # 2,25 m² : sous la surface minimale
        self.assertEqual(objets, [])


class TestZone(unittest.TestCase):
    def test_masque_de_zone(self):
        z = carre(0, 0, 10)
        m = zones.masque(z, 0.0, 10.0, 20, 20, 1.0)
        # les pixels dont le centre tombe sur le bord sont comptés (bord inclus)
        self.assertTrue(100 <= int(m.sum()) <= 121, int(m.sum()))

    def test_filtre(self):
        f = zones.Filtre(carre(0, 0, 10))
        self.assertTrue(f.garde(carre(2, 2, 3)))
        self.assertFalse(f.garde(carre(20, 20, 3)))


if __name__ == "__main__":
    unittest.main()
