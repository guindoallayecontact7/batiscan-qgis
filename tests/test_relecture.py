"""Relecture : gestes, statuts, annulation et enregistrement sur une couche mémoire."""

import unittest

from commun import carre, qgis

qgis()

from qgis.core import QgsCoordinateReferenceSystem, QgsFeature  # noqa: E402

from batiscan.core import relecture  # noqa: E402
from batiscan.core.tasks import champs_emprises, couche_memoire  # noqa: E402

UTM = QgsCoordinateReferenceSystem("EPSG:32629")
X0, Y0 = 500000.0, 1400000.0


def _couche():
    feats = []
    for i, (dx, fia) in enumerate(((0, "haute"), (12, "a_verifier"), (12.4 + 10, "a_verifier"))):
        f = QgsFeature(champs_emprises())
        f.setGeometry(carre(X0 + dx, Y0, 10))
        f.setAttributes([None, 0, "auto", fia, 0.8, "rectangle", 100.0, "test", "2026-11-30"])
        feats.append(f)
    return couche_memoire("test", UTM, "Polygon", champs_emprises(), feats)


class TestRelecture(unittest.TestCase):
    def setUp(self):
        self.c = _couche()
        self.r = relecture.Relecture(self.c)
        self.assertTrue(self.r.demarrer())
        self.ids = sorted(f.id() for f in self.c.getFeatures())

    def test_champ_ajoute_et_bilan(self):
        self.assertGreaterEqual(self.c.fields().indexOf(relecture.CHAMP), 0)
        b = self.r.bilan()
        self.assertEqual(b["total"], 3)
        self.assertEqual(b["a_verifier_restants"], 2)

    def test_accepter_puis_annuler(self):
        self.r.accepter([self.ids[1]])
        self.assertEqual(self.c.getFeature(self.ids[1])[relecture.CHAMP], relecture.ACCEPTE)
        self.assertEqual(self.r.bilan()["a_verifier_restants"], 1)
        self.c.undoStack().undo()
        self.assertIn(self.c.getFeature(self.ids[1])[relecture.CHAMP], (None, ""))

    def test_ajouter_sans_superposition(self):
        fid = self.r.ajouter(carre(X0 + 5, Y0 + 5, 10))  # déborde sur le premier bâtiment
        self.assertIsNotNone(fid)
        g = self.c.getFeature(fid).geometry()
        self.assertLess(g.intersection(self.c.getFeature(self.ids[0]).geometry()).area(), 0.01)
        self.assertEqual(self.c.getFeature(fid)[relecture.CHAMP], relecture.AJOUTE)
        self.assertGreater(self.c.getFeature(fid)["perimetre_m"], 0)

    def test_ajout_entierement_couvert_refuse(self):
        self.assertIsNone(self.r.ajouter(carre(X0 + 2, Y0 + 2, 5)))

    def test_fusion_et_annulation(self):
        n = self.c.featureCount()
        garde = self.r.fusionner(self.ids[1:])  # 0,4 m d'écart : comblé
        self.assertIsNotNone(garde)
        self.assertEqual(self.c.featureCount(), n - 1)
        self.assertAlmostEqual(self.c.getFeature(garde).geometry().area(), 204.0, delta=6.0)
        self.c.undoStack().undo()
        self.assertEqual(self.c.featureCount(), n)

    def test_fusion_refusee_si_eloignes(self):
        self.assertIsNone(self.r.fusionner([self.ids[0], self.ids[2]]))

    def test_supprimer_et_enregistrer(self):
        self.r.supprimer([self.ids[2]])
        self.r.remplacer(self.ids[0], carre(X0, Y0, 9))
        ok, erreurs = self.r.enregistrer()
        self.assertTrue(ok, erreurs)
        self.assertEqual(self.c.featureCount(), 2)
        f = self.c.getFeature(self.ids[0])
        self.assertEqual(f[relecture.CHAMP], relecture.CORRIGE)
        self.assertAlmostEqual(f["surface_m2"], 81.0, delta=1.0)


if __name__ == "__main__":
    unittest.main()
