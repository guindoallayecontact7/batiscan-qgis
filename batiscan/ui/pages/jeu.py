"""Jeu d'entraînement."""

from qgis.core import (
    Qgis,
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsGeometry,
    QgsProject,
)
from qgis.gui import QgsFileWidget
from qgis.PyQt.QtWidgets import QCheckBox, QFormLayout, QLabel, QPushButton, QSpinBox, QWidget
from ...core.image_source import SourceImage
from ...core.tasks import TacheJeuEntrainement

from ..widgets import _aide_repliable, _combo_couche, _spin


class PageJeu:
    # ----------------------------------------------------------- entraînement
    def _onglet_jeu(self):
        w = QWidget()
        f = QFormLayout(w)
        aide = QLabel("Exporte des vignettes image + masque à partir d'emprises vérifiées. "
                      "Ce jeu sert à entraîner un modèle adapté à votre zone (voir le dossier "
                      "« entrainement » du dépôt), à recharger ensuite dans l'onglet Modèles.")
        f.addRow(_aide_repliable(aide))
        self.jeu_raster = _combo_couche(Qgis.LayerFilter.RasterLayer)
        self.jeu_poly = _combo_couche(Qgis.LayerFilter.PolygonLayer)
        self.jeu_filtre = QCheckBox("Fiabilité « haute » uniquement")
        self.jeu_filtre.setChecked(True)
        self.jeu_res = _spin(0.3, 0.05, 2, 0.05, 2, "m/px")
        self.jeu_taille = QSpinBox()
        self.jeu_taille.setRange(128, 1024)
        self.jeu_taille.setSingleStep(64)
        self.jeu_taille.setValue(256)
        self.jeu_taille.setSuffix(" px")
        self.jeu_dossier = QgsFileWidget()
        self.jeu_dossier.setStorageMode(QgsFileWidget.StorageMode.GetDirectory)
        btn = QPushButton("Exporter")
        btn.clicked.connect(self._lancer_jeu)
        f.addRow("Image", self.jeu_raster)
        f.addRow("Emprises", self.jeu_poly)
        f.addRow("", self.jeu_filtre)
        f.addRow("Résolution", self.jeu_res)
        f.addRow("Taille des vignettes", self.jeu_taille)
        f.addRow("Dossier de sortie", self.jeu_dossier)
        f.addRow(btn)
        return self._scroll(w)

    def _lancer_jeu(self):
        raster, poly = self.jeu_raster.currentLayer(), self.jeu_poly.currentLayer()
        dossier = self.jeu_dossier.filePath()
        if not raster or not poly or not dossier:
            self._msg("Choisissez l'image, les emprises et le dossier.", Qgis.MessageLevel.Warning)
            return
        source = SourceImage(raster)
        tr = QgsCoordinateTransform(poly.crs(), source.crs, QgsProject.instance())
        req = QgsFeatureRequest()
        if self.jeu_filtre.isChecked() and poly.fields().indexOf("fiabilite") >= 0:
            req.setFilterExpression("\"fiabilite\" = 'haute'")
        geoms = []
        for ft in poly.getFeatures(req):
            if ft.hasGeometry():
                g = QgsGeometry(ft.geometry())
                g.transform(tr)
                geoms.append(g)
        if not geoms:
            self._msg("Aucune emprise à exporter.", Qgis.MessageLevel.Warning)
            return
        tache = TacheJeuEntrainement(source, geoms, dossier,
                                     {"resolution": self.jeu_res.value(), "taille": self.jeu_taille.value()})
        self._lancer(tache, self._fin_jeu)

    def _fin_jeu(self, tache):
        if self._fin_tache(tache):
            self._msg(f"{tache.n} vignettes écrites dans {tache.dossier}.", Qgis.MessageLevel.Success, 10)
