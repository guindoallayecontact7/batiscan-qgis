"""Points de terrain → emprises (SAM)."""

from qgis.core import (
    Qgis,
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsGeometry,
    QgsProject,
    QgsWkbTypes,
)
from qgis.PyQt import sip
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QWidget,
)
from ...core.image_source import SourceImage
from ...core.tasks import TachePoints, champs_emprises, couche_memoire

from ..widgets import AIDE_POINTS, REGULARISATIONS, _aide_repliable, _combo_couche, _spin, _style_emprises


class PagePoints:
    # ----------------------------------------------------- points → emprises
    def _onglet_points(self):
        w = QWidget()
        f = QFormLayout(w)
        aide = QLabel(AIDE_POINTS)
        f.addRow(_aide_repliable(aide))
        self.pt_raster = _combo_couche(Qgis.LayerFilter.RasterLayer)
        self.pt_points = _combo_couche(Qgis.LayerFilter.PointLayer)
        self.pt_selection = QCheckBox("Sélection uniquement")
        self.pt_modele = self._combo_modeles("sam")
        self.pt_res = _spin(0.3, 0.05, 2.0, 0.05, 2, "m/px")
        self.pt_vignette = QSpinBox()
        self.pt_vignette.setRange(96, 512)
        self.pt_vignette.setSingleStep(32)
        self.pt_vignette.setValue(192)
        self.pt_vignette.setSuffix(" px")
        self.pt_vignette.setToolTip("Contexte vu par SAM autour de chaque point. "
                                    "Trop grand : les petites cases sont ignorées.")
        self.pt_voisins = _spin(15, 0, 50, 1, 0, "m")
        self.pt_recherche = _spin(3, 0, 10, 0.5, 1, "m")
        self.pt_amin = _spin(4, 0, 100, 1, 0, "m²")
        self.pt_amax = _spin(600, 20, 10000, 50, 0, "m²")
        self.pt_reg = QComboBox()
        for k, t in REGULARISATIONS:
            self.pt_reg.addItem(t, k)
        btn = QPushButton("Lancer")
        btn.clicked.connect(self._lancer_points)
        f.addRow("Image", self.pt_raster)
        f.addRow("Points bâtiments", self.pt_points)
        f.addRow("", self.pt_selection)
        f.addRow("Modèle SAM", self.pt_modele)
        f.addRow("Résolution de travail", self.pt_res)
        f.addRow("Taille de vignette", self.pt_vignette)
        f.addRow("Rayon des voisins (négatifs)", self.pt_voisins)
        f.addRow("Recherche autour du point", self.pt_recherche)
        f.addRow("Surface minimale", self.pt_amin)
        f.addRow("Surface maximale", self.pt_amax)
        f.addRow("Forme", self.pt_reg)
        f.addRow(btn)
        return self._scroll(w)

    def _lancer_points(self):
        raster, pts = self.pt_raster.currentLayer(), self.pt_points.currentLayer()
        if not raster or not pts:
            self._msg("Choisissez une image et une couche de points.", Qgis.MessageLevel.Warning)
            return
        ch = self._modele_pret(self.pt_modele.currentData())
        if not ch:
            return
        source = SourceImage(raster)
        tr = QgsCoordinateTransform(pts.crs(), source.crs, QgsProject.instance())
        req = QgsFeatureRequest().setNoAttributes()
        it = pts.getSelectedFeatures(req) if self.pt_selection.isChecked() else pts.getFeatures(req)
        points = []
        for ft in it:
            if ft.hasGeometry():
                g = QgsGeometry(ft.geometry())
                g.transform(tr)
                points.append((ft.id(), g.centroid().asPoint()))
        if not points:
            self._msg("Aucun point à traiter.", Qgis.MessageLevel.Warning)
            return
        params = {"resolution": self.pt_res.value(), "vignette": self.pt_vignette.value(),
                  "rayon_voisins": self.pt_voisins.value(), "rayon_recherche": self.pt_recherche.value(),
                  "aire_min": self.pt_amin.value(), "aire_max": self.pt_amax.value(),
                  "regularisation": self.pt_reg.currentData(), "gpu": self._gpu()}
        tache = TachePoints(source, points, pts.crs(), ch, params)
        tache._couche_points = pts
        tache._nom_points = pts.name()  # la couche peut être retirée du projet pendant la tâche
        self._lancer(tache, self._fin_points)

    def _fin_points(self, tache):
        if not self._fin_tache(tache):
            return
        pts = tache._couche_points
        nom = tache._nom_points
        couche = couche_memoire(f"Emprises – {nom}", tache.crs_sortie, "Polygon",
                                champs_emprises(), tache.resultats)
        _style_emprises(couche)
        QgsProject.instance().addMapLayer(couche)
        if tache.echecs and sip.isdeleted(pts):
            self._msg(f"La couche « {nom} » a été retirée pendant le traitement : la couche des "
                      f"{len(tache.echecs)} points sans emprise n'a pas pu être créée.", Qgis.MessageLevel.Warning, 15)
        elif tache.echecs:
            req = QgsFeatureRequest().setFilterFids(tache.echecs)
            nt = couche_memoire(f"Points sans emprise – {nom}", pts.crs(),
                                QgsWkbTypes.displayString(pts.wkbType()), pts.fields(), pts.getFeatures(req))
            QgsProject.instance().addMapLayer(nt)
        s = tache.stats
        n = len(tache.points)
        self._msg(f"{len(tache.resultats)} emprises pour {n} points — directes {s['direct']}, "
                  f"coins {s['coins']}, recherche {s['recherche']}, doublons {s['doublon']}, "
                  f"sans emprise {len(tache.echecs)}.", Qgis.MessageLevel.Success, 15)
