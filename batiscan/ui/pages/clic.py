"""Un clic par toit (SAM)."""

from qgis.core import Qgis, QgsProject
from qgis.PyQt import sip
from qgis.PyQt.QtWidgets import QComboBox, QFormLayout, QLabel, QPushButton, QWidget
from ...core import models
from ...core.image_source import SourceImage
from ...core.sam_onnx import SamOnnx
from ...core.tasks import champs_emprises, couche_memoire
from ..outil_clic import OutilClic

from ..widgets import REGULARISATIONS, _aide_repliable, _combo_couche, _spin, _style_emprises


class PageClic:
    # ------------------------------------------------------------------ clic
    def _onglet_clic(self):
        w = QWidget()
        f = QFormLayout(w)
        aide = QLabel("Cliquez au centre d'un toit pour ajouter son emprise dans la couche "
                      "« BatiScan – saisie ». Clic droit : annule le dernier ajout. "
                      "Pratique pour compléter les points sans emprise.")
        f.addRow(_aide_repliable(aide))
        self.clic_raster = _combo_couche(Qgis.LayerFilter.RasterLayer)
        self.clic_modele = self._combo_modeles("sam")
        self.clic_res = _spin(0.3, 0.05, 2.0, 0.05, 2, "m/px")
        self.clic_reg = QComboBox()
        for k, t in REGULARISATIONS:
            self.clic_reg.addItem(t, k)
        self.clic_btn = QPushButton("Activer l'outil de clic")
        self.clic_btn.setCheckable(True)
        self.clic_btn.toggled.connect(self._basculer_outil)
        f.addRow("Image", self.clic_raster)
        f.addRow("Modèle SAM", self.clic_modele)
        f.addRow("Résolution", self.clic_res)
        f.addRow("Forme", self.clic_reg)
        f.addRow(self.clic_btn)
        return self._scroll(w)

    def _contexte_clic(self):
        raster = self.clic_raster.currentLayer()
        if not raster:
            self._msg("Choisissez une image.", Qgis.MessageLevel.Warning)
            return None
        modele = self.clic_modele.currentData()
        ch = models.chemins(modele)
        if not ch:
            self.clic_btn.setChecked(False)
            self._modele_pret(modele)
            return None
        cle = (raster.id(), modele["id"], self._gpu())
        if self._sam_interactif is None or self._sam_interactif[0] != cle:
            self._sam_interactif = (cle, SourceImage(raster),
                                    SamOnnx(ch["encodeur"], ch["decodeur"], ch.get("canevas", (682, 1024)), self._gpu()))
        if (self._couche_saisie is None or sip.isdeleted(self._couche_saisie)
                or QgsProject.instance().mapLayer(self._couche_saisie.id()) is None):
            crs = QgsProject.instance().crs()
            if crs.isGeographic():
                crs = self._sam_interactif[1].crs
            self._couche_saisie = couche_memoire("BatiScan – saisie", crs, "Polygon", champs_emprises())
            _style_emprises(self._couche_saisie)
            QgsProject.instance().addMapLayer(self._couche_saisie)
        return {"source": self._sam_interactif[1], "sam": self._sam_interactif[2], "couche": self._couche_saisie,
                "params": {"vignette": 192, "resolution": self.clic_res.value(), "aire_min": 2.0,
                           "aire_max": 2000.0, "regularisation": self.clic_reg.currentData()}}

    def _basculer_outil(self, actif):
        canvas = self.iface.mapCanvas()
        if actif:
            if self._outil is None:
                self._outil = OutilClic(self.iface, self._contexte_clic)
            canvas.setMapTool(self._outil)
            self.clic_btn.setText("Désactiver l'outil de clic")
        else:
            if self._outil and canvas.mapTool() is self._outil:
                canvas.unsetMapTool(self._outil)
            self.clic_btn.setText("Activer l'outil de clic")
