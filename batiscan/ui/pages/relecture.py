"""Relecture et correction des bâtiments détectés, avant enregistrement."""

from qgis.core import Qgis, QgsProject
from qgis.PyQt import sip
from qgis.PyQt.QtWidgets import QFormLayout, QGridLayout, QLabel, QMessageBox, QPushButton, QWidget

from ...core import models
from ...core.image_source import SourceImage
from ...core.relecture import LIBELLES, ContourInteractif, Relecture
from ...core.sam_onnx import SamOnnx
from ..outil_relecture import OutilRelecture
from ..widgets import _aide_repliable, _combo_couche, _spin, _style_relecture

AIDE_RELECTURE = (
    "Relisez les bâtiments détectés avant de les garder. Clic sur un objet : le sélectionne "
    "(Ctrl + clic pour en sélectionner plusieurs). Clic sur un toit oublié : SAM l'ajoute. "
    "Maj + clic : exclut une partie du contour en cours ; Ctrl + Maj + clic : l'étend. "
    "Touches : N objet suivant à vérifier, A accepter, Suppr supprimer, F fusionner, "
    "Ctrl + Z annuler, Ctrl + Y rétablir. Rien n'est écrit avant « Enregistrer » ; "
    "le champ « relecture » garde ce qui a été fait à chaque objet."
)


class PageRelecture:
    def _onglet_relecture(self):
        w = QWidget()
        f = QFormLayout(w)
        f.addRow(_aide_repliable(QLabel(AIDE_RELECTURE)))
        self.rel_couche = _combo_couche(Qgis.LayerFilter.PolygonLayer)
        self.rel_raster = _combo_couche(Qgis.LayerFilter.RasterLayer)
        self.rel_modele = self._combo_modeles("sam")
        self.rel_modele.setToolTip("Modèle SAM utilisé pour ajouter un toit oublié ou corriger un contour.")
        self.rel_res = _spin(0.3, 0.05, 2.0, 0.05, 2, "m/px")
        self.rel_btn = QPushButton("Démarrer la relecture")
        self.rel_btn.setCheckable(True)
        self.rel_btn.setMinimumHeight(34)
        self.rel_btn.toggled.connect(self._basculer_relecture)
        f.addRow("Bâtiments", self.rel_couche)
        f.addRow("Image", self.rel_raster)
        f.addRow("Modèle SAM", self.rel_modele)
        f.addRow("Résolution", self.rel_res)
        f.addRow(self.rel_btn)
        grille = QWidget()
        g = QGridLayout(grille)
        g.setContentsMargins(0, 0, 0, 0)
        self._rel_boutons = []
        for i, (texte, info, nom) in enumerate((
                ("Suivant à vérifier (N)", "Aller à l'objet « à vérifier » suivant", "suivant"),
                ("Accepter (A)", "Accepter la sélection", "accepter"),
                ("Fusionner (F)", "Fusionner les objets sélectionnés", "fusionner"),
                ("Supprimer (Suppr)", "Supprimer la sélection", "supprimer"),
                ("Annuler (Ctrl+Z)", "Annuler le dernier geste", "annuler"),
                ("Rétablir (Ctrl+Y)", "Rétablir le geste annulé", "retablir"))):
            b = QPushButton(texte)
            b.setToolTip(info)
            b.clicked.connect(lambda _=False, n=nom: self._geste_relecture(n))
            g.addWidget(b, i // 2, i % 2)
            self._rel_boutons.append(b)
        f.addRow(grille)
        self.rel_bilan = QLabel("Aucune relecture en cours.")
        self.rel_bilan.setWordWrap(True)
        f.addRow(self.rel_bilan)
        self.rel_enregistrer = QPushButton("Enregistrer les corrections")
        self.rel_enregistrer.clicked.connect(self._enregistrer_relecture)
        self.rel_abandonner = QPushButton("Abandonner les corrections")
        self.rel_abandonner.clicked.connect(self._abandonner_relecture)
        f.addRow(self.rel_enregistrer)
        f.addRow(self.rel_abandonner)
        classer = QPushButton("Classer les bâtiments (taille, mitoyenneté, densité, toit)…")
        classer.setToolTip("Ajoute classe_taille, nb_mitoyens, densite_ha et luminosite_toit dans une nouvelle couche.")
        classer.clicked.connect(lambda: self._ouvrir_classement(self.rel_couche.currentLayer(),
                                                                self.rel_raster.currentLayer()))
        f.addRow(classer)
        self._relecture = None
        self._outil_relecture = None
        self._etat_relecture()
        return self._scroll(w)

    def _ouvrir_classement(self, couche, raster=None):
        """Ouvre l'algorithme batiscan:classer de Processing, prérempli."""
        if couche is None:
            self._msg("Choisissez la couche de bâtiments à classer.", Qgis.MessageLevel.Warning)
            return
        if self._relecture is not None and self._relecture.couche is couche and couche.isModified():
            self._msg("Enregistrez d'abord les corrections : le classement lit la couche enregistrée.",
                      Qgis.MessageLevel.Warning, 8)
            return
        import processing
        params = {"INPUT": couche.id()}
        if raster is not None:
            params["IMAGE"] = raster.id()
        processing.execAlgorithmDialog("batiscan:classer", params)

    def proposer_relecture(self, couche, raster=None):
        """Après une détection : la nouvelle couche est prête à relire."""
        if getattr(self, "rel_couche", None) is None:
            return
        self.rel_couche.setLayer(couche)
        if raster is not None:
            self.rel_raster.setLayer(raster)

    def _etat_relecture(self):
        actif = self._relecture is not None
        for b in self._rel_boutons + [self.rel_enregistrer, self.rel_abandonner]:
            b.setEnabled(actif)
        for c in (self.rel_couche, self.rel_raster, self.rel_modele, self.rel_res):
            c.setEnabled(not actif)

    def _contour_relecture(self, raster):
        modele = self.rel_modele.currentData()
        if raster is None or modele is None:
            return None
        ch = models.chemins(modele)
        if not ch:
            self._modele_pret(modele)  # propose le téléchargement
            return None
        sam = SamOnnx(ch["encodeur"], ch["decodeur"], ch.get("canevas", (682, 1024)), self._gpu())
        return ContourInteractif(SourceImage(raster), sam, self.rel_res.value())

    def _basculer_relecture(self, actif):
        canvas = self.iface.mapCanvas()
        if not actif:
            if self._outil_relecture is not None and canvas.mapTool() is self._outil_relecture:
                canvas.unsetMapTool(self._outil_relecture)
            self.rel_btn.setText("Reprendre la relecture" if self._relecture else "Démarrer la relecture")
            return
        couche = self.rel_couche.currentLayer()
        if couche is None:
            self._msg("Choisissez la couche de bâtiments à relire.", Qgis.MessageLevel.Warning)
            self.rel_btn.setChecked(False)
            return
        if self._relecture is None or self._relecture.couche is not couche:
            self._relecture = Relecture(couche)
            if not self._relecture.demarrer():
                self._msg("Cette couche ne peut pas être modifiée.", Qgis.MessageLevel.Warning)
                self._relecture = None
                self.rel_btn.setChecked(False)
                return
            _style_relecture(couche)
            contour = None
            try:
                contour = self._contour_relecture(self.rel_raster.currentLayer())
            except Exception as exc:  # SAM indisponible : la relecture reste possible sans ajout par clic
                self._msg(f"SAM indisponible ({exc}) : ajout et correction par clic désactivés.",
                          Qgis.MessageLevel.Warning, 8)
            self._outil_relecture = OutilRelecture(self.iface, self._relecture, contour, self._apres_geste)
        self.iface.setActiveLayer(couche)
        canvas.setMapTool(self._outil_relecture)
        canvas.setFocus()
        self.rel_btn.setText("Mettre la relecture en pause")
        self._etat_relecture()
        self._apres_geste("Relecture en cours : N pour aller au premier objet à vérifier.")

    def _geste_relecture(self, nom):
        if self._outil_relecture is not None:
            getattr(self._outil_relecture, nom)()
            self.iface.mapCanvas().setFocus()

    def _apres_geste(self, texte):
        r = self._relecture
        if r is None or sip.isdeleted(r.couche) or QgsProject.instance().mapLayer(r.couche.id()) is None:
            self._fin_relecture()
            return
        b = r.bilan()
        details = ", ".join(f"{LIBELLES[k]} {b[k]}" for k in LIBELLES if b[k])
        self.rel_bilan.setText(f"{b['total']} objets : {details}. "
                               f"Restent {b['a_verifier_restants']} objets « à vérifier » non traités.")
        if texte:
            self.iface.statusBarIface().showMessage("BatiScan : " + texte, 6000)

    def _enregistrer_relecture(self):
        if self._relecture is None:
            return
        ok, erreurs = self._relecture.enregistrer()
        if not ok:
            QMessageBox.warning(self, "BatiScan", "Enregistrement impossible :\n" + "\n".join(erreurs[:10]))
            return
        self._msg("Corrections enregistrées dans « " + self._relecture.couche.name() + " ».",
                  Qgis.MessageLevel.Success, 8)
        self._fin_relecture()

    def _abandonner_relecture(self):
        if self._relecture is None:
            return
        rep = QMessageBox.question(self, "BatiScan", "Abandonner toutes les corrections non enregistrées ?")
        if rep != QMessageBox.StandardButton.Yes:
            return
        self._relecture.abandonner()
        self._fin_relecture()

    def _fin_relecture(self):
        canvas = self.iface.mapCanvas()
        if self._outil_relecture is not None and canvas.mapTool() is self._outil_relecture:
            canvas.unsetMapTool(self._outil_relecture)
        self._relecture = None
        self._outil_relecture = None
        self.rel_btn.blockSignals(True)
        self.rel_btn.setChecked(False)
        self.rel_btn.blockSignals(False)
        self.rel_btn.setText("Démarrer la relecture")
        self.rel_bilan.setText("Aucune relecture en cours.")
        self._etat_relecture()
