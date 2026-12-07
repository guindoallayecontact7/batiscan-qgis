"""Le panneau se construit dans les deux éditions, avec les mêmes onglets qu'avant le découpage."""

import unittest

from commun import qgis

qgis()

from qgis.gui import QgsMapCanvas, QgsMessageBar  # noqa: E402
from qgis.PyQt.QtWidgets import QStatusBar, QTabWidget  # noqa: E402

from batiscan.core import prive  # noqa: E402


class _Barre:
    def __init__(self):
        self.b = QStatusBar()

    def showMessage(self, *a):
        self.b.showMessage(*a[:1])


class FauxIface:
    def __init__(self):
        self.canvas = QgsMapCanvas()
        self.barre = QgsMessageBar()
        self.statut = _Barre()

    def mapCanvas(self):
        return self.canvas

    def messageBar(self):
        return self.barre

    def statusBarIface(self):
        return self.statut

    def mainWindow(self):
        return None


def _onglets(dock):
    t = dock.findChildren(QTabWidget)
    return [t[0].tabText(i) for i in range(t[0].count())] if t else []


class TestDock(unittest.TestCase):
    def setUp(self):
        from batiscan.ui import dock
        self.dock = dock
        self.actif, self.catalogue = prive.actif, prive.catalogue
        prive.catalogue = lambda: []

    def tearDown(self):
        prive.actif, prive.catalogue = self.actif, self.catalogue

    def test_edition_personnelle(self):
        prive.actif = lambda: True
        d = self.dock.DockBatiScan(FauxIface())
        onglets = _onglets(d)
        for nom in ("Auto", "Points", "Clic", "Multi", "Contrôle", "Jeu", "Modèles"):
            self.assertIn(nom, onglets)
        for attr in ("auto_raster", "pt_raster", "clic_raster", "multi_raster", "qc_poly", "jeu_poly", "liste_modeles"):
            self.assertTrue(hasattr(d, attr), attr)

    def test_edition_publique(self):
        prive.actif = lambda: False
        d = self.dock.DockBatiScan(FauxIface())
        self.assertTrue(hasattr(d, "auto_raster"))
        self.assertFalse(hasattr(d, "pt_raster"))

    def test_pro_cache_sans_serveur(self):
        from qgis.core import QgsSettings

        from batiscan.core import abonnement, models
        prive.actif = lambda: False
        ancien = QgsSettings().value(abonnement.CLE_URL, "")
        try:
            QgsSettings().setValue(abonnement.CLE_URL, "")
            d = self.dock.DockBatiScan(FauxIface())
            self.assertFalse(d.bandeau.isVisibleTo(d))
            self.assertFalse(any(m.get("distant") for m in models.tous()))
            QgsSettings().setValue(abonnement.CLE_URL, "http://serveur.test")
            self.assertTrue(any(m.get("distant") for m in models.tous()))
        finally:
            QgsSettings().setValue(abonnement.CLE_URL, ancien)


if __name__ == "__main__":
    unittest.main()
