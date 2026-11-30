"""Relecture et correction des bâtiments détectés, avant enregistrement."""

from qgis.core import Qgis, QgsCoordinateTransform, QgsFeature, QgsGeometry, QgsProject
from qgis.PyQt import sip
from qgis.PyQt.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QWidget,
)

from ...core import consignes, models
from ...core.image_source import SourceImage
from ...core.jeu_relecture import RELUS, TacheJeuRelecture
from ...core.tasks import couche_memoire
from ...core.relecture import LIBELLES, ContourInteractif, Relecture
from ...core.sam_onnx import SamOnnx
from ..outil_relecture import OutilRelecture
from ..rideau import OutilRideau
from ..widgets import _aide_repliable, _combo_couche, _spin, _style_relecture

AIDE_RELECTURE = (
    "Relisez les bâtiments détectés avant de les garder. Clic sur un objet : le sélectionne "
    "(Ctrl + clic pour en sélectionner plusieurs). Clic sur un toit oublié : SAM l'ajoute. "
    "Maj + clic : exclut une partie du contour en cours ; Ctrl + Maj + clic : l'étend. "
    "Touches : N objet suivant à vérifier, A accepter, Suppr supprimer, F fusionner, "
    "Ctrl + Z annuler, Ctrl + Y rétablir. Rien n'est écrit avant « Enregistrer » ; "
    "le champ « relecture » garde ce qui a été fait à chaque objet."
)


AIDE_CONSIGNES = (
    "Écrivez une consigne en français ; BatiScan montre ce qu'il a compris avant d'agir.\n"
    "Exemples :\n"
    "  combien de bâtiments de plus de 100 m² à l'écran ?\n"
    "  sélectionne les objets à vérifier de moins de 15 m²\n"
    "  accepte les bâtiments fiables de plus de 40 m²\n"
    "  supprime les objets à vérifier de moins de 8 m²\n"
    "  montre les cases rondes ; zoome sur le plus grand bâtiment\n"
    "  compte les grands bâtiments mitoyens (après « Classer »)\n"
    "  classe les bâtiments ; détecte les bâtiments ici ; annule\n"
    "Conditions comprises : surface, petits, moyens, grands, très grands, à vérifier, fiables, "
    "non relus, ajoutés, corrigés, ronds, rectangulaires, mitoyens, isolés, densité, score, toits clairs ou "
    "sombres. Portée : à l'écran, dans la sélection, sinon toute la couche."
)
CHAMPS_CLASSEMENT = {"classe_taille", "nb_mitoyens", "densite_ha", "luminosite_toit"}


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
        ligne = QWidget()
        lh = QHBoxLayout(ligne)
        lh.setContentsMargins(0, 0, 0, 0)
        self.rel_consigne = QLineEdit()
        self.rel_consigne.setPlaceholderText("Consigne : combien de bâtiments de plus de 100 m² à l'écran ?")
        self.rel_consigne.setToolTip(AIDE_CONSIGNES)
        self.rel_consigne.returnPressed.connect(self._executer_consigne)
        b = QPushButton("Exécuter")
        b.clicked.connect(self._executer_consigne)
        lh.addWidget(self.rel_consigne, 1)
        lh.addWidget(b)
        f.addRow(ligne)
        self.rel_reponse = QLabel()
        self.rel_reponse.setWordWrap(True)
        self.rel_reponse.setVisible(False)
        f.addRow(self.rel_reponse)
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
        jeu = QPushButton("Exporter les corrections pour réentraîner le modèle…")
        jeu.setToolTip("Vignettes image + masque au format des scripts d'entraînement : bâtiments relus, "
                       "objets supprimés comme faux positifs, le reste ignoré.")
        jeu.clicked.connect(self._exporter_corrections)
        f.addRow(jeu)
        self.rideau_couche = _combo_couche(Qgis.LayerFilter.All)
        self.rideau_btn = QPushButton("Rideau de comparaison")
        self.rideau_btn.setCheckable(True)
        self.rideau_btn.setToolTip("La couche choisie n'est dessinée qu'à gauche d'une ligne que l'on fait glisser "
                                   "sur la carte : comparer deux détections, une détection et l'image, deux dates. "
                                   "Échap ou un nouveau clic sur le bouton pour arrêter.")
        self.rideau_btn.toggled.connect(self._basculer_rideau)
        f.addRow("Comparer", self.rideau_couche)
        f.addRow(self.rideau_btn)
        self._outil_rideau = None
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

    def _repondre(self, texte, attention=False):
        couleur = "#b35806" if attention else "#2c7bb6"
        self.rel_reponse.setText(f"<span style='color:{couleur}'>●</span> {texte}")
        self.rel_reponse.setVisible(True)

    def _executer_consigne(self):
        it = consignes.interpreter(self.rel_consigne.text())
        if not it.comprise:
            raison = "; ".join(it.erreurs) or "consigne non comprise"
            self._repondre(f"Je n'ai pas compris ({raison}). Survolez la zone de saisie pour voir des exemples.", True)
            return
        compris = f"Compris : {it.description()}."
        canvas = self.iface.mapCanvas()
        if it.action == "annuler":
            couche = self._relecture.couche if self._relecture is not None else self.rel_couche.currentLayer()
            if couche is not None and couche.isEditable() and couche.undoStack().canUndo():
                couche.undoStack().undo()
                self._repondre(compris + " Dernier geste annulé.")
                self._apres_geste(None)
            else:
                self._repondre(compris + " Rien à annuler.", True)
            return
        if it.action == "detecter":
            raster = self.rel_raster.currentLayer() or self.auto_raster.currentLayer()
            if raster is None:
                self._repondre(compris + " Choisissez d'abord une image.", True)
                return
            self.auto_raster.setLayer(raster)
            self.auto_type_zone.setCurrentIndex(self.auto_type_zone.findData("rectangle"))
            self.auto_emprise.setOutputExtentFromUser(canvas.extent(), canvas.mapSettings().destinationCrs())
            self._repondre(compris + " Détection lancée sur la vue, avec les réglages de l'onglet Détecter.")
            self._lancer_auto()
            return
        couche = self.rel_couche.currentLayer()
        if couche is None:
            self._repondre(compris + " Choisissez d'abord la couche de bâtiments.", True)
            return
        if it.action == "classer":
            self._repondre(compris)
            self._ouvrir_classement(couche, self.rel_raster.currentLayer())
            return
        vue = QgsCoordinateTransform(canvas.mapSettings().destinationCrs(), couche.crs(),
                                     QgsProject.instance()).transformBoundingBox(canvas.extent())
        ids, manquants = consignes.objets(couche, it, vue)
        if manquants:
            conseil = (" Lancez d'abord « Classer les bâtiments » et relisez la couche classée."
                       if set(manquants) & CHAMPS_CLASSEMENT else "")
            self._repondre(compris + " Champ absent de la couche : " + ", ".join(manquants) + "." + conseil, True)
            return
        if it.action == "compter":
            self._repondre(compris + " " + consignes.bilan(couche, ids))
            return
        if not ids:
            self._repondre(compris + " Aucun objet ne correspond.", True)
            return
        if it.action in ("selectionner", "zoomer"):
            couche.selectByIds(ids)
            canvas.zoomToSelected(couche)
            if it.action == "zoomer" or len(ids) == 1:
                canvas.zoomScale(max(canvas.scale(), 500))
            canvas.refresh()
            self._repondre(compris + f" {len(ids)} objet{'s' if len(ids) > 1 else ''} sélectionné"
                           f"{'s' if len(ids) > 1 else ''}. " + consignes.bilan(couche, ids))
            return
        # accepter ou supprimer : toujours confirmé, et annulable par Ctrl+Z tant que rien n'est enregistré
        rep = QMessageBox.question(self, "BatiScan", f"{compris}\n\n{len(ids)} objet(s) concerné(s). Continuer ?\n"
                                   "(Ctrl+Z annule ; rien n'est écrit avant « Enregistrer les corrections ».)")
        if rep != QMessageBox.StandardButton.Yes:
            self._repondre(compris + " Abandonné.")
            return
        if self._relecture is None or self._relecture.couche is not couche:
            self.rel_btn.setChecked(True)
        if self._relecture is None:
            self._repondre(compris + " La relecture n'a pas pu démarrer sur cette couche.", True)
            return
        n = (self._relecture.accepter(ids) if it.action == "accepter" else self._relecture.supprimer(ids))
        self._apres_geste(None)
        self._repondre(compris + f" {n} objet(s) {'accepté' if it.action == 'accepter' else 'supprimé'}(s). "
                       "Ctrl+Z pour annuler.")

    def _basculer_rideau(self, actif):
        canvas = self.iface.mapCanvas()
        if not actif:
            if self._outil_rideau is not None and canvas.mapTool() is self._outil_rideau:
                canvas.unsetMapTool(self._outil_rideau)
            self._outil_rideau = None
            return
        couche = self.rideau_couche.currentLayer()
        if couche is None:
            self.rideau_btn.setChecked(False)
            return

        def fin():
            self.rideau_btn.blockSignals(True)
            self.rideau_btn.setChecked(False)
            self.rideau_btn.blockSignals(False)

        self._outil_rideau = OutilRideau(canvas, couche, fin)
        canvas.setMapTool(self._outil_rideau)
        canvas.setFocus()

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
        couche = self._relecture.couche
        if self._relecture.supprimes:
            faux = couche_memoire(f"Faux positifs – {couche.name()}", couche.crs(), "Polygon")
            feats = []
            for g in self._relecture.supprimes:
                ft = QgsFeature()
                ft.setGeometry(g)
                feats.append(ft)
            faux.dataProvider().addFeatures(feats)
            faux.updateExtents()
            ancien = self._couche_faux(couche)
            if ancien is not None:  # une relecture précédente : on cumule
                faux.dataProvider().addFeatures(list(ancien.getFeatures()))
                QgsProject.instance().removeMapLayer(ancien.id())
            QgsProject.instance().addMapLayer(faux, False)
            QgsProject.instance().layerTreeRoot().insertLayer(0, faux).setItemVisibilityChecked(False)
        self._msg(f"Corrections enregistrées dans « {couche.name()} »"
                  + (f" ; {len(self._relecture.supprimes)} faux positifs gardés pour réentraîner le modèle."
                     if self._relecture.supprimes else "."), Qgis.MessageLevel.Success, 8)
        self._fin_relecture()

    @staticmethod
    def _couche_faux(couche):
        nom = f"Faux positifs – {couche.name()}"
        return next((c for c in QgsProject.instance().mapLayersByName(nom)), None)

    def _exporter_corrections(self):
        couche, raster = self.rel_couche.currentLayer(), self.rel_raster.currentLayer()
        if couche is None or raster is None:
            self._msg("Choisissez la couche relue et son image.", Qgis.MessageLevel.Warning)
            return
        if couche.isEditable() and couche.isModified():
            self._msg("Enregistrez d'abord les corrections.", Qgis.MessageLevel.Warning)
            return
        i = couche.fields().indexOf("relecture")
        if i < 0:
            self._msg("Cette couche n'a pas encore été relue (champ « relecture » absent).", Qgis.MessageLevel.Warning)
            return
        dossier = QFileDialog.getExistingDirectory(self, "Dossier du jeu d'entraînement")
        if not dossier:
            return
        source = SourceImage(raster)
        tr = QgsCoordinateTransform(couche.crs(), source.crs, QgsProject.instance())
        relus, autres = [], []
        for ft in couche.getFeatures():
            if not ft.hasGeometry():
                continue
            g = QgsGeometry(ft.geometry())
            g.transform(tr)
            (relus if ft[i] in RELUS else autres).append(g)
        faux = []
        fc = self._couche_faux(couche)
        if fc is not None:
            trf = QgsCoordinateTransform(fc.crs(), source.crs, QgsProject.instance())
            for ft in fc.getFeatures():
                g = QgsGeometry(ft.geometry())
                g.transform(trf)
                faux.append(g)
        if not relus and not faux:
            self._msg("Aucun objet relu à exporter.", Qgis.MessageLevel.Warning)
            return
        tache = TacheJeuRelecture(source, relus, faux, autres, dossier, f"{couche.name()}_{raster.name()}",
                                  self.rel_res.value())
        self._lancer(tache, self._fin_export_corrections)

    def _fin_export_corrections(self, tache):
        if self._fin_tache(tache):
            self._msg(f"{tache.n} vignettes écrites dans {tache.dossier} ({len(tache.relus)} bâtiments relus, "
                      f"{len(tache.faux)} faux positifs).", Qgis.MessageLevel.Success, 12)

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
