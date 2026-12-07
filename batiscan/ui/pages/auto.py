"""Détection automatique sur une zone."""

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsGeometry,
    QgsProject,
    QgsWkbTypes,
)
from qgis.gui import QgsExtentWidget
from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QToolButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from ...core import abonnement, conseils, estimation, models
from ...core import zone as zones
from ...core.abonnement import ouvrir as ouvrir_segmenteur
from ...core.image_source import SourceImage
from ...core.tasks import TacheAuto, _mesureur, champs_emprises, couche_memoire
from ..compte import date_heure_fr, ouvrir_pro
from ..outil_zone import OutilPoint, OutilPolygone, bande

from ..widgets import REGULARISATIONS, _aide_repliable, _combo_couche, _spin, _style_emprises


class PageAuto:
    # ------------------------------------------------------------ automatique
    def _onglet_auto(self):
        w = QWidget()
        f = QFormLayout(w)
        aide = QLabel("Détection sans points sur une emprise. Le modèle « Sahel 1 » a été "
                      "entraîné sur des villages du Mali et des emprises ouvertes d'Afrique de l'Ouest "
                      "(30 cm/px), des cases rondes aux toits en tôle. Les objets au score faible ou de moins "
                      "de 20 m² sont marqués « à vérifier » : environ un sur trois est une fausse détection, "
                      "à relire sans les supprimer en bloc. Le champ « controle » donne la raison. "
                      "Le modèle « Orthophoto » convient aux quartiers denses de maisons en tôle, sur orthophoto "
                      "de drone ou image satellite. Tout modèle ONNX au format Deepness peut aussi être ajouté "
                      "(onglet Modèles).")
        f.addRow(_aide_repliable(aide))
        self.auto_raster = _combo_couche(Qgis.LayerFilter.RasterLayer)
        self.auto_modele = self._combo_modeles("segmenteur")
        self.auto_emprise = QgsExtentWidget()
        self.auto_emprise.setMapCanvas(self.iface.mapCanvas())
        self.auto_emprise.setOriginalExtent(self.iface.mapCanvas().extent(),
                                            self.iface.mapCanvas().mapSettings().destinationCrs())
        self.auto_emprise.setCurrentExtent(self.iface.mapCanvas().extent(),
                                           self.iface.mapCanvas().mapSettings().destinationCrs())
        self.auto_type_zone = QComboBox()
        self.auto_type_zone.addItem("Dessiner la zone sur la carte", "dessin")
        self.auto_type_zone.addItem("Rayon autour d'un point", "rayon")
        self.auto_type_zone.addItem("Limites : couche de polygones", "couche")
        self.auto_type_zone.addItem("Emprise (rectangle)", "rectangle")
        self.auto_type_zone.setToolTip("Zone de détection : dessin sur la carte, cercle autour d'un point, "
                                       "limites d'une couche de polygones ou rectangle. Tous les modèles.")
        self.auto_pages_zone = QStackedWidget()
        self._pages_zone = {"rectangle": self.auto_emprise}
        self.auto_pages_zone.addWidget(self.auto_emprise)
        page = QWidget()
        pv = QVBoxLayout(page)
        pv.setContentsMargins(0, 0, 0, 0)
        self.auto_limites = _combo_couche(Qgis.LayerFilter.PolygonLayer)
        self.auto_limites_sel = QCheckBox("Entités sélectionnées seulement")
        pv.addWidget(self.auto_limites)
        pv.addWidget(self.auto_limites_sel)
        self._pages_zone["couche"] = page
        self.auto_pages_zone.addWidget(page)
        page = QWidget()
        pv = QVBoxLayout(page)
        pv.setContentsMargins(0, 0, 0, 0)
        ligne = QWidget()
        lh = QHBoxLayout(ligne)
        lh.setContentsMargins(0, 0, 0, 0)
        b = QPushButton("Dessiner la zone")
        b.setMinimumHeight(30)
        b.setToolTip("Comme pour dessiner un polygone dans QGIS : clic gauche pour chaque sommet, clic droit "
                     "pour fermer, Retour arrière pour retirer le dernier sommet, Échap pour annuler.")
        b.clicked.connect(self._dessiner_zone)
        lh.addWidget(b, 1)
        b = QPushButton("Effacer")
        b.clicked.connect(self._effacer_zone)
        lh.addWidget(b)
        pv.addWidget(ligne)
        self.auto_dessin_txt = QLabel("Aucune zone dessinée.")
        self.auto_dessin_txt.setWordWrap(True)
        pv.addWidget(self.auto_dessin_txt)
        self._pages_zone["dessin"] = page
        self.auto_pages_zone.addWidget(page)
        page = QWidget()
        pv = QVBoxLayout(page)
        pv.setContentsMargins(0, 0, 0, 0)
        b = QPushButton("Choisir le point sur la carte")
        b.clicked.connect(self._choisir_point_zone)
        self.auto_rayon = _spin(500, 10, 20000, 50, 0, "m")
        self.auto_rayon.valueChanged.connect(self._montrer_zone)
        self.auto_point_txt = QLabel("Aucun point choisi.")
        pv.addWidget(b)
        pv.addWidget(self.auto_rayon)
        pv.addWidget(self.auto_point_txt)
        self._pages_zone["rayon"] = page
        self.auto_pages_zone.addWidget(page)
        self.auto_type_zone.currentIndexChanged.connect(self._changer_type_zone)
        self._zone_dessin = None  # (géométrie, SCR de la carte)
        self._zone_point = None   # (point, SCR de la carte)
        self._bande_zone = None
        self._outil_avant_zone = None
        self._changer_type_zone(lancer_dessin=False)
        self.auto_res = _spin(0, 0, 5, 0.05, 2, "m/px")
        self.auto_res.setSpecialValueText("celle du modèle")
        self.auto_seuil = _spin(0, 0, 1, 0.05, 2)
        self.auto_seuil.setSpecialValueText("celui du modèle")
        self.auto_amin = _spin(6, 0, 200, 1, 0, "m²")
        self.auto_reg = QComboBox()
        self.auto_reg.addItem("Bâtiment (formes droites, sans superposition)", "batiment")
        for k, t in REGULARISATIONS:
            self.auto_reg.addItem(t, k)
        btn = QPushButton("Lancer la détection")
        btn.clicked.connect(self._lancer_auto)
        f.addRow("Image", self.auto_raster)
        f.addRow("Modèle", self.auto_modele)
        f.addRow("Zone", self.auto_type_zone)
        f.addRow("", self.auto_pages_zone)
        # réglages fins repliés : la plupart des utilisateurs gardent ceux du modèle
        avance = QToolButton()
        avance.setText("Options avancées")
        avance.setCheckable(True)
        avance.setAutoRaise(True)
        options = QWidget()
        fo = QFormLayout(options)
        fo.setContentsMargins(0, 0, 0, 0)
        fo.addRow("Résolution", self.auto_res)
        fo.addRow("Seuil de probabilité", self.auto_seuil)
        fo.addRow("Surface minimale", self.auto_amin)
        fo.addRow("Forme", self.auto_reg)
        self.auto_mitoyens = QCheckBox("Murs mitoyens communs (quartiers denses)")
        self.auto_mitoyens.setToolTip("Deux bâtiments séparés par une fente de moins de 1 m sur au moins 2 m "
                                      "reçoivent un mur commun, sans chevauchement. Utile pour un plan parcellaire ; "
                                      "sans effet sur le comptage. Mode Bâtiment seulement.")
        fo.addRow("", self.auto_mitoyens)
        options.setVisible(False)
        avance.toggled.connect(options.setVisible)
        f.addRow(avance)
        f.addRow(options)
        self.auto_conseils = QLabel()
        self.auto_conseils.setWordWrap(True)
        self.auto_conseils.setTextFormat(Qt.TextFormat.RichText)
        f.addRow(self.auto_conseils)
        self.auto_conseille = QPushButton()
        self.auto_conseille.setVisible(False)
        self.auto_conseille.clicked.connect(self._prendre_modele_conseille)
        f.addRow(self.auto_conseille)
        self.auto_raster.layerChanged.connect(self._maj_conseils_auto)
        self.auto_modele.currentIndexChanged.connect(self._maj_conseils_auto)
        self._maj_conseils_auto()
        btn.setMinimumHeight(34)
        f.addRow(btn)
        return self._scroll(w)

    @staticmethod
    def _installes():
        return [m["id"] for m in models.tous("segmenteur") if not m.get("distant") and models.chemins(m)]

    def _maj_conseils_auto(self, *_):
        """Conseils immédiats (sans charger le modèle) : image, résolution, type de modèle."""
        try:
            c = conseils.avant(self.auto_raster.currentLayer(), self.auto_modele.currentData(),
                               modeles_installes=self._installes())
        except Exception:  # un conseil ne doit jamais empêcher de travailler
            c = []
        self.auto_conseils.setText(conseils.html(c))
        self.auto_conseils.setVisible(bool(c))
        try:
            rec = conseils.modele_conseille(self.auto_raster.currentLayer(), self.auto_modele.currentData(),
                                            self._installes())
        except Exception:
            rec = None
        i = next((k for k in range(self.auto_modele.count())
                  if rec and (self.auto_modele.itemData(k) or {}).get("id") == rec), -1)
        self._conseille_index = i
        if i >= 0:
            self.auto_conseille.setText(f"Utiliser le modèle conseillé : {self.auto_modele.itemText(i)}")
        self.auto_conseille.setVisible(i >= 0)

    def _prendre_modele_conseille(self):
        if getattr(self, "_conseille_index", -1) >= 0:
            self.auto_modele.setCurrentIndex(self._conseille_index)

    def _estimer(self, tache, ch, modele, params, km2, raster):
        """Nombre de vignettes et durée estimée (si la vitesse de ce poste est connue) ; affiche les conseils."""
        n = s = None
        res_m = None
        if not abonnement.est_distant(ch["onnx"]):
            try:
                seg = ouvrir_segmenteur(ch["onnx"], params["gpu"])  # session gardée en cache pour la tâche
                res_m = params["resolution"] or seg.resolution_m
                n = tache.vignettes_prevues(seg.tile, seg.overlap, res_m)
                v = estimation.vitesse(modele["id"], params["gpu"])
                s = n * v if v else None
            except Exception:
                n = s = None
        c = conseils.avant(raster, modele, res_m, km2, n, s, self._installes())
        self.auto_conseils.setText(conseils.html(c))
        self.auto_conseils.setVisible(bool(c))
        return n, s

    def _lancer_auto(self):
        raster = self.auto_raster.currentLayer()
        if not raster:
            self._msg("Choisissez une image.", Qgis.MessageLevel.Warning)
            return
        ch = self._modele_pret(self.auto_modele.currentData())
        if not ch:
            return
        source = SourceImage(raster)
        mode = self.auto_type_zone.currentData()
        zone = None
        if mode == "rectangle":
            ext = self.auto_emprise.outputExtent()
            tr = QgsCoordinateTransform(self.auto_emprise.outputCrs(), source.crs, QgsProject.instance())
            ext = tr.transformBoundingBox(ext)
        else:
            try:
                zone = self._zone_auto(source)
            except zones.ZoneVide as e:
                self._msg(f"Zone : {e}.", Qgis.MessageLevel.Warning)
                return
            ext = zone.boundingBox()
        crs_sortie = QgsProject.instance().crs()
        if crs_sortie.isGeographic() or not crs_sortie.isValid():
            crs_sortie = source.crs
        modele = self.auto_modele.currentData()
        params = {"resolution": self.auto_res.value() or None, "seuil": self.auto_seuil.value() or None,
                  "aire_min": self.auto_amin.value(), "regularisation": self.auto_reg.currentData(),
                  "gpu": self._gpu(), "modele_id": modele["id"], "mitoyens": self.auto_mitoyens.isChecked()}
        upm = source.units_per_meter(ext.center())
        km2 = (zone.area() if zone is not None else ext.width() * ext.height()) / (upm * upm) / 1e6
        tache = TacheAuto(source, ext, crs_sortie, ch["onnx"], params, zone)
        n, secondes = self._estimer(tache, ch, modele, params, km2, raster)
        if (secondes and secondes > 900) or (secondes is None and km2 > 25):
            duree = estimation.texte_duree(secondes) if secondes else "plusieurs heures possibles"
            rep = QMessageBox.question(self, "BatiScan", f"La zone couvre {km2:.1f} km²"
                                       + (f" ({n} vignettes)" if n else "") + f" : {duree}. Continuer ?")
            if rep != QMessageBox.StandardButton.Yes:
                return
        if abonnement.est_distant(ch["onnx"]) and not self._credit_suffisant(tache):
            return
        if not self._reprendre(tache.preparer_reprise(), "blocs d'image"):
            return
        self._lancer(tache, self._fin_auto)

    def _reprendre(self, rep, unite):
        """Calcul interrompu sur la même zone : propose de repartir des blocs déjà faits.
        Renvoie False si l'utilisateur annule le lancement."""
        n = rep.nb_faits()
        if not n:
            return True
        q = QMessageBox(self)
        q.setWindowTitle("BatiScan")
        q.setIcon(QMessageBox.Icon.Question)
        q.setText(f"Un calcul interrompu sur la même image, avec les mêmes réglages, a déjà traité {n} {unite}.")
        q.setInformativeText("Reprendre là où il s'est arrêté, ou tout recalculer ?")
        reprendre = q.addButton("Reprendre", QMessageBox.ButtonRole.AcceptRole)
        tout = q.addButton("Tout recalculer", QMessageBox.ButtonRole.DestructiveRole)
        q.addButton(QMessageBox.StandardButton.Cancel)
        q.exec()
        if q.clickedButton() is tout:
            rep.effacer()
            return True
        return q.clickedButton() is reprendre

    def _credit_suffisant(self, tache):
        """Modèle en ligne : compare le coût estimé de la zone au crédit restant (mois gratuit ou pass Pro)."""
        try:
            c = abonnement.compte()
        except abonnement.ErreurAbonnement as e:
            if e.code == 401:
                self.bandeau.ouvrir_compte()
            else:
                QMessageBox.warning(self, "BatiScan", f"Compte BatiScan : {e}.")
            return False
        ident = tache.chemin[len(abonnement.PREFIXE):]
        if ident not in (c.get("modeles") or []):
            q = QMessageBox(self)
            q.setWindowTitle("BatiScan")
            q.setIcon(QMessageBox.Icon.Information)
            q.setText("Ce modèle fait partie de l'offre Pro.")
            q.setInformativeText("Votre offre actuelle comprend : "
                                 + (", ".join(c.get("modeles") or []) or "aucun modèle en ligne") + ".")
            pro = q.addButton("Activer la version Pro", QMessageBox.ButtonRole.AcceptRole)
            q.addButton(QMessageBox.StandardButton.Cancel)
            q.exec()
            if q.clickedButton() is pro:
                ouvrir_pro(self)
            return False
        reste = c.get("vignettes_restantes")
        if reste is None:
            return True
        besoin = tache.vignettes_prevues(abonnement.TUILE, abonnement.RECOUVREMENT,
                                         tache.p["resolution"] or abonnement.RESOLUTION_M)
        if besoin <= reste:
            self._msg(f"Zone : environ {besoin} vignettes sur les {reste} qui vous restent.", duree=6)
            return True
        q = QMessageBox(self)
        q.setWindowTitle("BatiScan")
        q.setIcon(QMessageBox.Icon.Warning)
        if c.get("gratuit"):
            quand = f"renouvellement le {'/'.join(reversed((c.get('renouvellement') or '')[:10].split('-')))}"
        else:
            quand = f"pass valable jusqu’au {date_heure_fr(c.get('expire_le'))}"
        q.setText(f"Cette zone demande environ {besoin} vignettes ; il vous en reste {reste} ({quand}).")
        q.setInformativeText("Réduisez la zone, ou prenez un pass Pro (jour, semaine ou mois).")
        pro = q.addButton("Activer la version Pro", QMessageBox.ButtonRole.AcceptRole)
        q.addButton(QMessageBox.StandardButton.Cancel)
        q.exec()
        if pro is not None and q.clickedButton() is pro:
            ouvrir_pro(self)
        return False

    def _zone_auto(self, source):
        """Zone choisie dans l'onglet, dans le SCR de l'image."""
        mode = self.auto_type_zone.currentData()
        if mode == "couche":
            couche = self.auto_limites.currentLayer()
            if couche is None:
                raise zones.ZoneVide("choisissez une couche de polygones")
            return zones.depuis_couche(couche, source.crs, self.auto_limites_sel.isChecked())
        if mode == "dessin":
            if self._zone_dessin is None:
                raise zones.ZoneVide("dessinez d'abord le polygone sur la carte")
            return zones.depuis_dessin(*self._zone_dessin, source.crs)
        if self._zone_point is None:
            raise zones.ZoneVide("choisissez d'abord le point sur la carte")
        return zones.cercle(*self._zone_point, self.auto_rayon.value(), source)

    def _outil_zone(self, outil):
        canvas = self.iface.mapCanvas()
        if self._outil_avant_zone is None:
            self._outil_avant_zone = canvas.mapTool()
        self._outil_zone_actif = outil  # garder une référence Python
        canvas.setMapTool(outil)

    def _rendre_outil(self):
        canvas = self.iface.mapCanvas()
        avant, self._outil_avant_zone = self._outil_avant_zone, None
        if avant is not None and not sip.isdeleted(avant):
            canvas.setMapTool(avant)
        else:
            canvas.unsetMapTool(canvas.mapTool())

    def _changer_type_zone(self, *_, lancer_dessin=True):
        mode = self.auto_type_zone.currentData()
        self.auto_pages_zone.setCurrentWidget(self._pages_zone[mode])
        self._montrer_zone()
        # comme TerraLab : choisir « Dessiner » active tout de suite l'outil sur la carte
        if lancer_dessin and mode == "dessin" and self._zone_dessin is None and self.isVisible():
            self._dessiner_zone()

    def _effacer_zone(self):
        self._zone_dessin = None
        self._montrer_zone()
        self.auto_dessin_txt.setText("Aucune zone dessinée.")

    def _dessiner_zone(self, *_):
        canvas = self.iface.mapCanvas()
        crs_carte = canvas.mapSettings().destinationCrs()

        def fini(geom, crs=crs_carte):
            self._zone_dessin = (geom, crs)
            self._rendre_outil()
            self._montrer_zone()
            self._msg("Zone enregistrée : " + self.auto_dessin_txt.text() + " Cliquez sur « Lancer la détection ».",
                      Qgis.MessageLevel.Success, 8)

        def aide(texte):
            self.auto_dessin_txt.setText(texte)
            self.iface.statusBarIface().showMessage("BatiScan : " + texte, 6000)

        self._zone_dessin = None
        self._montrer_zone()
        # outil propre à BatiScan (mêmes gestes que la numérisation de QGIS : clic gauche pour les
        # sommets, clic droit pour fermer) : il ne dépend ni de la couche active ni de l'accrochage
        self._outil_zone(OutilPolygone(canvas, fini, aide))
        canvas.setFocus()

    def _choisir_point_zone(self):
        crs = self.iface.mapCanvas().mapSettings().destinationCrs()

        def fini(pt):
            self._zone_point = (pt, crs)
            self._rendre_outil()
            self._montrer_zone()

        self._outil_zone(OutilPoint(self.iface.mapCanvas(), fini))
        self._msg("Cliquez sur le centre de la zone.", duree=5)

    def _montrer_zone(self, *_):
        """Affiche le polygone dessiné ou le cercle sur la carte, avec sa surface."""
        canvas = self.iface.mapCanvas()
        if self._bande_zone is None:
            self._bande_zone = bande(canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
        self._bande_zone.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        mode = self.auto_type_zone.currentData()
        crs_carte = canvas.mapSettings().destinationCrs()
        geom = None
        if mode == "dessin" and self._zone_dessin is not None:
            geom = QgsGeometry(self._zone_dessin[0])
            geom.transform(QgsCoordinateTransform(self._zone_dessin[1], crs_carte, QgsProject.instance()))
            km2 = _mesureur(crs_carte).measureArea(geom) / 1e6
            self.auto_dessin_txt.setText(f"Polygone dessiné : {km2:.2f} km².")
        elif mode == "rayon" and self._zone_point is not None:
            r = self.auto_rayon.value()
            pt, crs_pt = self._zone_point
            # cercle construit en UTM local pour avoir un vrai rayon en mètres, puis ramené sur la carte
            utm = QgsCoordinateReferenceSystem(zones.epsg_utm(pt, crs_pt))
            c = QgsCoordinateTransform(crs_pt, utm, QgsProject.instance()).transform(pt)
            geom = QgsGeometry.fromPointXY(c).buffer(r, 72)
            geom.transform(QgsCoordinateTransform(utm, crs_carte, QgsProject.instance()))
            self.auto_point_txt.setText(f"Cercle de {r:.0f} m : {3.14159265 * r * r / 1e6:.2f} km².")
        if geom is not None:
            self._bande_zone.setToGeometry(geom, None)

    def _fin_auto(self, tache):
        if abonnement.est_distant(tache.chemin):
            self.bandeau.rafraichir()
        if not self._fin_tache(tache):
            return
        couche = couche_memoire(f"Détection – {tache.source.name}", tache.crs_sortie, "Polygon",
                                champs_emprises(), tache.resultats)
        _style_emprises(couche)
        QgsProject.instance().addMapLayer(couche)
        self.proposer_relecture(couche, self.auto_raster.currentLayer())
        nv = sum(1 for f in tache.resultats if f["fiabilite"] == "a_verifier")
        c = conseils.apres(len(tache.resultats), nv)
        self.auto_conseils.setText(conseils.html(c))
        self.auto_conseils.setVisible(True)
        repris = (f" ({tache.blocs_repris} blocs repris d'un calcul interrompu)"
                  if getattr(tache, "blocs_repris", 0) else "")
        if getattr(tache, "murs_communs", 0):
            repris += f", {tache.murs_communs} murs mitoyens communs"
        attention = any(n == "attention" for n, _ in c)
        self._msg(f"{len(tache.resultats)} bâtiments détectés (résolution {tache.resolution} m/px){repris}. "
                  + (c[0][1] if attention else "Onglet « Relire » : vérifier et corriger avant de les garder."),
                  Qgis.MessageLevel.Warning if attention else Qgis.MessageLevel.Success, 12)
