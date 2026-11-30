"""Onglet Relire et outil de carte, pilotés comme par l'utilisateur, sur l'image d'essai."""

import os
import unittest

from commun import qgis
from test_integration import IMAGE, _modele, _zone_batie

qgis()

from qgis.core import QgsProject, QgsRasterLayer  # noqa: E402
from qgis.gui import QgsMapMouseEvent  # noqa: E402
from qgis.PyQt.QtCore import QEvent, QPoint, Qt  # noqa: E402
from qgis.PyQt.QtGui import QKeyEvent  # noqa: E402

from batiscan.core import prive, relecture  # noqa: E402
from batiscan.core.image_source import SourceImage  # noqa: E402
from batiscan.core.tasks import TacheAuto, champs_emprises, couche_memoire  # noqa: E402
from test_dock import FauxIface  # noqa: E402


class FauxIfaceRelecture(FauxIface):
    def setActiveLayer(self, couche):
        self.active = couche


@unittest.skipUnless(os.path.isfile(IMAGE), "image d'essai absente")
class TestRelectureUI(unittest.TestCase):
    def setUp(self):
        if not _modele("sahel1") or not (_modele("mobilesam") or _modele("sam_vit_b")):
            self.skipTest("modèles absents")
        self.anc = prive.actif, prive.catalogue
        prive.actif, prive.catalogue = (lambda: False), (lambda: [])
        self.raster = QgsRasterLayer(IMAGE, "essai")
        QgsProject.instance().addMapLayer(self.raster)
        src = SourceImage(self.raster)
        zone = _zone_batie(src)
        t = TacheAuto(src, zone, src.crs, _modele("sahel1")["onnx"],
                      {"resolution": None, "seuil": None, "aire_min": 6, "regularisation": "batiment", "gpu": False})
        self.assertTrue(t._run())
        self.couche = couche_memoire("détection", src.crs, "Polygon", champs_emprises(), t.resultats)
        QgsProject.instance().addMapLayer(self.couche)
        from batiscan.ui.dock import DockBatiScan
        self.iface = FauxIfaceRelecture()
        c = self.iface.canvas
        c.resize(800, 800)
        c.setDestinationCrs(src.crs)
        c.setLayers([self.couche, self.raster])
        c.setExtent(zone)
        c.refresh()
        self.dock = DockBatiScan(self.iface)
        self.dock.proposer_relecture(self.couche, self.raster)
        i = next(i for i in range(self.dock.rel_modele.count())
                 if self.dock.rel_modele.itemData(i)["id"] in ("mobilesam", "sam_vit_b") and
                 _modele(self.dock.rel_modele.itemData(i)["id"]))
        self.dock.rel_modele.setCurrentIndex(i)

    def tearDown(self):
        prive.actif, prive.catalogue = self.anc
        QgsProject.instance().removeAllMapLayers()

    def _clic(self, outil, pt, mods=Qt.KeyboardModifier.NoModifier):
        px = self.iface.canvas.getCoordinateTransform().transform(pt)
        e = QgsMapMouseEvent(self.iface.canvas, QEvent.Type.MouseButtonRelease, QPoint(int(px.x()), int(px.y())),
                             Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, mods)
        outil.canvasReleaseEvent(e)

    def _touche(self, outil, k, mods=Qt.KeyboardModifier.NoModifier):
        outil.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, k, mods))

    def test_parcours_complet(self):
        d = self.dock
        self.assertEqual(d.rel_couche.currentLayer(), self.couche)
        d.rel_btn.setChecked(True)
        outil = d._outil_relecture
        self.assertIsNotNone(outil)
        self.assertIsNotNone(outil.contour, "SAM non chargé")
        n0 = self.couche.featureCount()
        ids = sorted(self.couche.allFeatureIds())
        # clic sur un objet : sélection
        g0 = self.couche.getFeature(ids[0]).geometry()
        self._clic(outil, g0.pointOnSurface().asPoint())
        self.assertEqual(list(self.couche.selectedFeatureIds()), [ids[0]])
        # A : accepter, puis Ctrl+Z
        self._touche(outil, Qt.Key.Key_A)
        self.assertEqual(self.couche.getFeature(ids[0])[relecture.CHAMP], relecture.ACCEPTE)
        self._touche(outil, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertIn(self.couche.getFeature(ids[0])[relecture.CHAMP], (None, ""))
        # Maj + clic : correction SAM de l'objet en cours (clic négatif au bord)
        self._clic(outil, g0.pointOnSurface().asPoint())
        bb = g0.boundingBox()
        from qgis.core import QgsPointXY
        self._clic(outil, QgsPointXY(bb.xMaximum() - 0.3, bb.center().y()), Qt.KeyboardModifier.ShiftModifier)
        # Suppr sur le deuxième objet
        g1 = self.couche.getFeature(ids[1]).geometry()
        self._clic(outil, g1.pointOnSurface().asPoint())
        self._touche(outil, Qt.Key.Key_Delete)
        self.assertEqual(self.couche.featureCount(), n0 - 1)
        # N : objet suivant à vérifier (s'il en reste)
        self._touche(outil, Qt.Key.Key_N)
        self.assertIn("objets", d.rel_bilan.text())
        # enregistrer
        d._enregistrer_relecture()
        self.assertFalse(self.couche.isEditable())
        self.assertEqual(self.couche.featureCount(), n0 - 1)
        self.assertIsNone(d._relecture)


    def test_consignes(self):
        from qgis.PyQt.QtWidgets import QMessageBox
        d = self.dock
        n = self.couche.featureCount()
        nv = sum(1 for f in self.couche.getFeatures() if f["fiabilite"] == "a_verifier")
        d.rel_consigne.setText("combien de bâtiments à l'écran ?")
        d._executer_consigne()
        self.assertIn("Compris : compter", d.rel_reponse.text())
        self.assertIn("bâtiment", d.rel_reponse.text())
        d.rel_consigne.setText("sélectionne les objets à vérifier")
        d._executer_consigne()
        self.assertEqual(self.couche.selectedFeatureCount(), nv)
        d.rel_consigne.setText("bonjour")
        d._executer_consigne()
        self.assertIn("pas compris", d.rel_reponse.text())
        ancien = QMessageBox.question
        QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
        try:
            d.rel_consigne.setText("supprime les objets à vérifier")
            d._executer_consigne()
        finally:
            QMessageBox.question = ancien
        self.assertEqual(self.couche.featureCount(), n - nv)
        d.rel_consigne.setText("annule")
        d._executer_consigne()
        self.assertEqual(self.couche.featureCount(), n)
        d.rel_consigne.setText("montre les bâtiments mitoyens")
        d._executer_consigne()
        self.assertIn("Classer", d.rel_reponse.text())

        self.couche.rollBack()


if __name__ == "__main__":
    unittest.main()
