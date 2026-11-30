"""Contrôle qualité."""

from qgis.core import (
    Qgis,
    QgsFeature,
    QgsFeatureRequest,
    QgsField,
    QgsFields,
    QgsProject,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QMetaType
from qgis.PyQt.QtWidgets import QCheckBox, QFormLayout, QLabel, QPlainTextEdit, QPushButton, QWidget
from ...core import qc
from ...core.tasks import couche_memoire

from ..widgets import _aide_repliable, _combo_couche, _spin


class PageControle:
    # --------------------------------------------------------------- contrôle
    def _onglet_qc(self):
        w = QWidget()
        f = QFormLayout(w)
        self.qc_points = _combo_couche(Qgis.LayerFilter.PointLayer)
        self.qc_poly = _combo_couche(Qgis.LayerFilter.PolygonLayer)
        self.qc_tol = _spin(2, 0, 20, 0.5, 1, "m")
        self.qc_couche = QCheckBox("Couche des points non couverts")
        self.qc_couche.setChecked(True)
        self.qc_txt = QPlainTextEdit()
        self.qc_txt.setReadOnly(True)
        btn = QPushButton("Comparer")
        btn.clicked.connect(self._lancer_qc)
        f.addRow("Points de terrain", self.qc_points)
        f.addRow("Emprises", self.qc_poly)
        f.addRow("Tolérance", self.qc_tol)
        f.addRow("", self.qc_couche)
        f.addRow(btn)
        f.addRow(self.qc_txt)
        titre = QLabel("<b>Contrôle géométrique des emprises</b>")
        f.addRow(titre)
        aide = QLabel("Validité, chevauchements, doublons, débris et motifs de contrôle de la couche "
                      "« Emprises » ci-dessus. Les objets ne sont pas modifiés.")
        f.addRow(_aide_repliable(aide))
        self.qc_geo_couche = QCheckBox("Couche des anomalies")
        self.qc_geo_couche.setChecked(True)
        btn_geo = QPushButton("Contrôler la géométrie")
        btn_geo.clicked.connect(self._lancer_qc_geo)
        f.addRow("", self.qc_geo_couche)
        f.addRow(btn_geo)
        classer = QPushButton("Classer les bâtiments (taille, mitoyenneté, densité, toit)…")
        classer.clicked.connect(lambda: self._ouvrir_classement(self.qc_poly.currentLayer()))
        f.addRow(classer)
        return self._scroll(w)

    def _lancer_qc_geo(self):
        poly = self.qc_poly.currentLayer()
        if not poly:
            return
        r, anomalies = qc.controle_geometrique(poly)
        self.qc_txt.setPlainText(qc.rapport_geometrique(r, poly.name()))
        if self.qc_geo_couche.isChecked() and anomalies:
            champs = QgsFields(poly.fields())
            champs.append(QgsField("anomalies", QMetaType.Type.QString))
            feats = []
            for ft in poly.getFeatures(QgsFeatureRequest().setFilterFids(list(anomalies))):
                nf = QgsFeature(champs)
                nf.setGeometry(ft.geometry())
                nf.setAttributes(ft.attributes() + [",".join(anomalies[ft.id()])])
                feats.append(nf)
            QgsProject.instance().addMapLayer(couche_memoire(f"Anomalies – {poly.name()}", poly.crs(),
                                                             QgsWkbTypes.displayString(poly.wkbType()),
                                                             champs, feats))

    def _lancer_qc(self):
        pts, poly = self.qc_points.currentLayer(), self.qc_poly.currentLayer()
        if not pts or not poly:
            return
        r, manquants = qc.controler(pts, poly, self.qc_tol.value())
        self.qc_txt.setPlainText(qc.rapport_texte(r, pts.name(), poly.name()))
        if self.qc_couche.isChecked() and manquants:
            req = QgsFeatureRequest().setFilterFids(manquants)
            nt = couche_memoire(f"Non couverts – {pts.name()}", pts.crs(),
                                QgsWkbTypes.displayString(pts.wkbType()), pts.fields(), pts.getFeatures(req))
            QgsProject.instance().addMapLayer(nt)
