"""Consignes en français : interprétation et exécution sur une couche mémoire."""

import unittest

from commun import carre, qgis

qgis()

from qgis.core import QgsCoordinateReferenceSystem, QgsFeature, QgsRectangle  # noqa: E402

from batiscan.core import consignes  # noqa: E402
from batiscan.core.tasks import champs_emprises, couche_memoire  # noqa: E402


def _c(interp):
    return [(c.champ, c.operateur, c.valeur) for c in interp.conditions]


class TestInterpretation(unittest.TestCase):
    def test_compter_surface_vue(self):
        i = consignes.interpreter("Combien de bâtiments de plus de 100 m² à l'écran ?")
        self.assertEqual(i.action, "compter")
        self.assertEqual(_c(i), [("surface_m2", ">", 100.0)])
        self.assertEqual(i.portee, "vue")

    def test_selection_a_verifier_petits(self):
        i = consignes.interpreter("sélectionne les objets à vérifier de moins de 15 m2")
        self.assertEqual(i.action, "selectionner")
        self.assertIn(("fiabilite", "=", "a_verifier"), _c(i))
        self.assertIn(("surface_m2", "<", 15.0), _c(i))

    def test_entre(self):
        i = consignes.interpreter("montre les bâtiments entre 20 et 60 mètres carrés")
        self.assertEqual(_c(i), [("surface_m2", ">=", 20.0), ("surface_m2", "<=", 60.0)])

    def test_virgule_et_milliers(self):
        self.assertEqual(_c(consignes.interpreter("compte ceux de plus de 1 000 m²")), [("surface_m2", ">", 1000.0)])
        self.assertEqual(_c(consignes.interpreter("garde au moins 12,5 m2")), [("surface_m2", ">", 12.5)])

    def test_supprimer_et_accepter(self):
        i = consignes.interpreter("Supprime les objets à vérifier de moins de 8 m²")
        self.assertEqual(i.action, "supprimer")
        self.assertTrue(i.comprise)
        i = consignes.interpreter("accepte les bâtiments fiables de plus de 40 m2")
        self.assertEqual(i.action, "accepter")
        self.assertIn(("fiabilite", "=", "haute"), _c(i))

    def test_supprimer_tout_refuse(self):
        i = consignes.interpreter("supprime tout")
        self.assertFalse(i.comprise)

    def test_formes_et_mitoyens(self):
        self.assertIn(("forme", "=", "cercle"), _c(consignes.interpreter("montre les cases rondes")))
        self.assertIn(("nb_mitoyens", ">=", 1), _c(consignes.interpreter("quels bâtiments sont mitoyens ?")))
        self.assertIn(("nb_mitoyens", "=", 0), _c(consignes.interpreter("affiche les bâtiments isolés")))

    def test_classes_et_toits(self):
        self.assertIn(("classe_taille", "=", "grand"), _c(consignes.interpreter("compte les grands bâtiments")))
        i = consignes.interpreter("sélectionne les toits clairs")
        self.assertEqual(i.conditions[0].operateur, "quantile>=")

    def test_plus_grand(self):
        i = consignes.interpreter("zoome sur le plus grand bâtiment")
        self.assertEqual((i.action, i.ordre), ("zoomer", "plus_grand"))
        self.assertEqual(i.conditions, [])  # « grand » n'est pas une classe ici

    def test_autres_actions(self):
        self.assertEqual(consignes.interpreter("annule").action, "annuler")
        self.assertEqual(consignes.interpreter("classe les bâtiments").action, "classer")
        self.assertEqual(consignes.interpreter("détecte les bâtiments ici").action, "detecter")
        self.assertEqual(consignes.interpreter("combien de bâtiments non relus ?").conditions[0].operateur, "vide")

    def test_incomprise(self):
        i = consignes.interpreter("bonjour")
        self.assertFalse(i.comprise)


class TestExecution(unittest.TestCase):
    def setUp(self):
        feats = []
        for k, (x, s, fia, forme) in enumerate(((0, 100, "haute", "rectangle"), (20, 10, "a_verifier", "rectangle"),
                                               (40, 200, "haute", "cercle"), (500, 30, "a_verifier", "rectangle"))):
            f = QgsFeature(champs_emprises())
            f.setGeometry(carre(500000 + x, 1400000, s ** 0.5))
            f.setAttributes([None, 0, "auto", fia, 0.9, forme, float(s), "t", "2026-11-30"])
            feats.append(f)
        self.c = couche_memoire("t", QgsCoordinateReferenceSystem("EPSG:32629"), "Polygon", champs_emprises(), feats)

    def _ids(self, phrase, emprise=None):
        return consignes.objets(self.c, consignes.interpreter(phrase), emprise)

    def test_requetes(self):
        self.assertEqual(len(self._ids("compte les bâtiments de plus de 50 m²")[0]), 2)
        self.assertEqual(len(self._ids("sélectionne les objets à vérifier")[0]), 2)
        self.assertEqual(len(self._ids("montre les cases rondes")[0]), 1)
        vue = QgsRectangle(499990, 1399990, 500100, 1400100)
        self.assertEqual(len(self._ids("combien de bâtiments à l'écran", vue)[0]), 3)
        ids, _ = self._ids("zoome sur le plus grand bâtiment")
        self.assertEqual(self.c.getFeature(ids[0])["surface_m2"], 200.0)
        # classe de taille sans le champ classe_taille : déduite de la surface
        self.assertEqual(len(self._ids("compte les petits bâtiments")[0]), 1)

    def test_champ_manquant(self):
        ids, manquants = self._ids("montre les bâtiments mitoyens")
        self.assertIsNone(ids)
        self.assertEqual(manquants, ["nb_mitoyens"])

    def test_bilan(self):
        ids, _ = self._ids("compte les bâtiments")
        self.assertIn("4 bâtiments, 340 m² au total", consignes.bilan(self.c, ids))


if __name__ == "__main__":
    unittest.main()
