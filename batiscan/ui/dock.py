"""Panneau principal de BatiScan."""

import os
import tempfile

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsFeatureRequest,
    QgsField,
    QgsFields,
    QgsFileDownloader,
    QgsFillSymbol,
    QgsGeometry,
    QgsProject,
    QgsRendererCategory,
    QgsSettings,
    QgsSingleSymbolRenderer,
    QgsWkbTypes,
)
from qgis.gui import QgsAuthConfigSelect, QgsExtentWidget, QgsFieldComboBox, QgsFileWidget, QgsMapLayerComboBox
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QMetaType, Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QToolButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import abonnement, models, prive, qc
from ..core import zone as zones
from ..core.image_source import SourceImage
from ..core.localites import champ_nom, exporter_tableau, points_depuis_tableau
from ..core.localites import ouvrir as ouvrir_localites
from ..core.multi import MODE_LIMITES, MODE_RECENTRER, TacheMulti, champs_batiments, champs_centres, champs_zones
from ..core.runtime import available_providers
from ..core.sam_onnx import SamOnnx
from ..core.tasks import TacheAuto, TacheJeuEntrainement, TachePoints, _mesureur, champs_emprises, couche_memoire
from .outil_clic import OutilClic
from .compte import BandeauCompte, date_heure_fr, ouvrir_pro
from .outil_zone import OutilLimiteQgis, OutilPoint, OutilPolygone, bande

REGULARISATIONS = [("auto", "Auto (rectangle, cercle ou contour)"), ("rectangle", "Rectangle orienté"),
                   ("simplifie", "Contour simplifié"), ("brut", "Contour brut")]

AIDE_POINTS = (
    "Pour chaque point relevé, SAM détoure le toit voisin. Les points proches "
    "servent d'exemples négatifs pour ne pas fusionner deux bâtiments. Le champ "
    "« fiabilite » indique la méthode : haute = point sur le toit, faible = toit "
    "trouvé en cherchant autour du point."
)


def _spin(val, mini, maxi, pas=1.0, dec=2, suffixe=""):
    s = QDoubleSpinBox()
    s.setRange(mini, maxi)
    s.setDecimals(dec)
    s.setSingleStep(pas)
    s.setValue(val)
    if suffixe:
        s.setSuffix(" " + suffixe)
    return s


def _aide_repliable(label):
    """Texte d'aide caché derrière un petit bouton « ? » pour garder la fenêtre compacte."""
    label.setWordWrap(True)
    label.setVisible(False)
    b = QToolButton()
    b.setText("? Aide")
    b.setCheckable(True)
    b.setAutoRaise(True)
    b.toggled.connect(label.setVisible)
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.addWidget(b)
    v.addWidget(label)
    return w


def _combo_couche(filtre):
    c = QgsMapLayerComboBox()
    c.setFilters(filtre)
    return c


def _style_emprises(couche):
    couleurs = {"haute": "#1a9850", "moyenne": "#fd8d3c", "faible": "#d73027", "a_verifier": "#7b3294"}
    noms = {"a_verifier": "à vérifier (score faible ou petit objet)"}
    cats = []
    for val, coul in couleurs.items():
        sym = QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": coul, "outline_width": "0.5"})
        cats.append(QgsRendererCategory(val, sym, noms.get(val, val)))
    couche.setRenderer(QgsCategorizedSymbolRenderer("fiabilite", cats))


def _choisir_champ_nom(combo, couche):
    combo.setLayer(couche)
    combo.setField(champ_nom(couche))


class DockBatiScan(QDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__("BatiScan – bâtiments", parent)
        self.setObjectName("BatiScanDock")
        self.iface = iface
        self._taches = []
        self._telechargements = {}
        self._outil = None
        self._couche_saisie = None
        self._sam_interactif = None
        self._derniere_multi = None

        if prive.actif():
            # édition personnelle : tous les outils
            contenu = QTabWidget()
            contenu.setUsesScrollButtons(True)
            contenu.setDocumentMode(True)
            for page, court, long_ in ((self._onglet_auto(), "Auto", "Détection automatique sur une zone"),
                                       (self._onglet_points(), "Points", "Points → emprises"),
                                       (self._onglet_clic(), "Clic", "Un clic par toit"),
                                       (self._onglet_multi(), "Multi", "Multi-localités"),
                                       (self._onglet_qc(), "Contrôle", "Contrôle qualité"),
                                       (self._onglet_jeu(), "Jeu", "Jeu d'entraînement"),
                                       (self._onglet_modeles(), "Modèles", "Modèles")):
                contenu.setTabToolTip(contenu.addTab(page, court), long_)
        else:
            # version publiée : une seule page, image → modèle → zone → lancer
            contenu = self._onglet_auto()
        self.bandeau = BandeauCompte()
        corps = QWidget()
        cv = QVBoxLayout(corps)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(2)
        cv.addWidget(self.bandeau)
        cv.addWidget(contenu, 1)
        self.setWidget(corps)
        self.setMinimumWidth(260)

    # ------------------------------------------------------------------ utils
    def _scroll(self, w):
        s = QScrollArea()
        s.setWidgetResizable(True)
        s.setWidget(w)
        s.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for c in w.findChildren(QComboBox):
            c.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            c.setMinimumWidth(120)
        return s

    def _combo_modeles(self, type_):
        c = QComboBox()
        for m in models.tous(type_):
            c.addItem(m["nom"], m)
            if m.get("description"):
                c.setItemData(c.count() - 1, m["description"], Qt.ItemDataRole.ToolTipRole)
        return c

    def _rafraichir_combos(self):
        for nom, t in (("pt_modele", "sam"), ("clic_modele", "sam"), ("auto_modele", "segmenteur"),
                       ("multi_modele", "segmenteur")):
            c = getattr(self, nom, None)
            if c is None:  # onglet absent de la version publiée
                continue
            actuel = c.currentText()
            c.clear()
            for m in models.tous(t):
                c.addItem(m["nom"], m)
                if m.get("description"):
                    c.setItemData(c.count() - 1, m["description"], Qt.ItemDataRole.ToolTipRole)
            i = c.findText(actuel)
            if i >= 0:
                c.setCurrentIndex(i)
        self._remplir_liste_modeles()

    def _gpu(self):
        return QgsSettings().value("batiscan/gpu", True, type=bool)

    def _msg(self, texte, niveau=Qgis.MessageLevel.Info, duree=6):
        self.iface.messageBar().pushMessage("BatiScan", texte, niveau, duree)

    def _modele_pret(self, modele):
        """Chemins du modèle ; propose le téléchargement s'il manque."""
        ch = models.chemins(modele)
        if ch:
            return ch
        if modele.get("perso") or modele.get("integre"):
            self._msg("Fichier du modèle introuvable : réinstallez le plugin ou choisissez un autre modèle.",
                      Qgis.MessageLevel.Warning)
            return None
        rep = QMessageBox.question(
            self, "BatiScan",
            f"Le modèle « {modele['nom']} » n'est pas encore installé "
            f"(environ {modele['taille_mo']} Mo, licence {modele['licence']}).\n"
            f"Source : {modele.get('url') or 'dépôt privé ' + modele.get('depot', '')}\n\nLe télécharger maintenant ?")
        if rep == QMessageBox.StandardButton.Yes:
            self._telecharger(modele)
        return None

    def _lancer(self, tache, suite):
        tache.termine.connect(suite)
        self._taches.append(tache)
        QgsApplication.taskManager().addTask(tache)
        self._msg(tache.description() + " : lancé (suivi dans la barre des tâches en bas).")

    def _fin_tache(self, tache):
        if tache in self._taches:
            self._taches.remove(tache)
        if tache.erreur:
            QMessageBox.critical(self, "BatiScan", "Le traitement a échoué :\n\n" + tache.erreur[-2000:])
            return False
        if tache.isCanceled():
            self._msg("Traitement annulé.", Qgis.MessageLevel.Warning)
            return False
        return True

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
        self.auto_type_zone.setToolTip("Les zones autres que le rectangle sont réservées aux modèles en ligne.")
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
        self.auto_modele.currentIndexChanged.connect(self._zone_selon_modele)
        self._zone_dessin = None  # (géométrie, SCR de la carte)
        self._zone_point = None   # (point, SCR de la carte)
        self._bande_zone = None
        self._outil_avant_zone = None
        self._zone_selon_modele()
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
        options.setVisible(False)
        avance.toggled.connect(options.setVisible)
        f.addRow(avance)
        f.addRow(options)
        btn.setMinimumHeight(34)
        f.addRow(btn)
        return self._scroll(w)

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
            if not self.auto_modele.currentData().get("distant"):
                QMessageBox.information(
                    self, "BatiScan", "Les limites en polygones, le polygone dessiné et le rayon autour d'un point "
                    "sont réservés aux modèles en ligne (« Monde v18 (en ligne) »). "
                    "Avec ce modèle, utilisez l'emprise rectangulaire.")
                return
            try:
                zone = self._zone_auto(source)
            except zones.ZoneVide as e:
                self._msg(f"Zone : {e}.", Qgis.MessageLevel.Warning)
                return
            ext = zone.boundingBox()
        crs_sortie = QgsProject.instance().crs()
        if crs_sortie.isGeographic() or not crs_sortie.isValid():
            crs_sortie = source.crs
        params = {"resolution": self.auto_res.value() or None, "seuil": self.auto_seuil.value() or None,
                  "aire_min": self.auto_amin.value(), "regularisation": self.auto_reg.currentData(),
                  "gpu": self._gpu()}
        upm = source.units_per_meter(ext.center())
        km2 = (zone.area() if zone is not None else ext.width() * ext.height()) / (upm * upm) / 1e6
        if km2 > 25:
            rep = QMessageBox.question(self, "BatiScan", f"La zone couvre {km2:.0f} km². "
                                       "Le traitement peut être long. Continuer ?")
            if rep != QMessageBox.StandardButton.Yes:
                return
        tache = TacheAuto(source, ext, crs_sortie, ch["onnx"], params, zone)
        if abonnement.est_distant(ch["onnx"]) and not self._credit_suffisant(tache):
            return
        self._lancer(tache, self._fin_auto)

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
            pro = q.addButton("Passer à Pro", QMessageBox.ButtonRole.AcceptRole)
            q.addButton(QMessageBox.StandardButton.Cancel)
            q.exec()
            if q.clickedButton() is pro:
                ouvrir_pro(self, c)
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
        pro = q.addButton("Passer à Pro", QMessageBox.ButtonRole.AcceptRole)
        q.addButton(QMessageBox.StandardButton.Cancel)
        q.exec()
        if pro is not None and q.clickedButton() is pro:
            ouvrir_pro(self, c)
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

    def _zone_selon_modele(self, *_):
        """Modèle en ligne : on propose d'abord de dessiner la zone ; modèle local : le rectangle."""
        m = self.auto_modele.currentData() or {}
        mode = self.auto_type_zone.currentData()
        voulu = None
        if m.get("distant") and mode == "rectangle":
            voulu = "dessin"
        elif not m.get("distant") and mode != "rectangle":
            voulu = "rectangle"
        if voulu:
            self.auto_type_zone.setCurrentIndex(self.auto_type_zone.findData(voulu))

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

        def aide(texte):
            self.auto_dessin_txt.setText(texte)
            self.iface.statusBarIface().showMessage("BatiScan : " + texte, 6000)

        self._zone_dessin = None
        self._montrer_zone()
        cad = self.iface.cadDockWidget() if hasattr(self.iface, "cadDockWidget") else None
        if cad is not None:
            # outil de numérisation de QGIS : mêmes gestes que pour dessiner un polygone dans une couche
            self._outil_zone(OutilLimiteQgis(canvas, cad, fini))
            aide("Clic gauche pour chaque sommet, clic droit pour fermer la zone "
                 "(Retour arrière : retirer le dernier sommet, Échap : annuler).")
        else:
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
        self._msg(f"{len(tache.resultats)} bâtiments détectés (résolution {tache.resolution} m/px).",
                  Qgis.MessageLevel.Success, 10)

    # -------------------------------------------------------- multi-localités
    def _onglet_multi(self):
        w = QWidget()
        f = QFormLayout(w)
        aide = QLabel(
            "Compte les bâtiments de toutes les localités d'une couche en un seul lancement. "
            "Polygones : comptage dans chaque limite. Points : soit un rayon recentré sur le "
            "village (un point déjà au centre n'est pas déplacé ; sinon il est décalé vers le sud, "
            "le nord, l'est ou l'ouest jusqu'à tomber sur le bâti, puis placé au centre du village, "
            "avec un rayon calculé pour chaque point), soit la recherche des "
            "limites de villages dans un rayon (chaque village trouvé est compté à part). "
            "Une zone déjà analysée n'est jamais redétectée.")
        f.addRow(_aide_repliable(aide))
        self.multi_raster = _combo_couche(Qgis.LayerFilter.RasterLayer)
        self.multi_modele = self._combo_modeles("segmenteur")
        self.multi_loc = _combo_couche(Qgis.LayerFilter.PointLayer | Qgis.LayerFilter.PolygonLayer)
        self.multi_nom = QgsFieldComboBox()
        self.multi_nom.setAllowEmptyFieldName(True)
        self.multi_loc.layerChanged.connect(lambda c: _choisir_champ_nom(self.multi_nom, c))
        _choisir_champ_nom(self.multi_nom, self.multi_loc.currentLayer())
        b_imp = QPushButton("Importer un fichier (Excel, CSV, Shapefile…)")
        b_imp.clicked.connect(self._importer_localites)
        self.multi_selection = QCheckBox("Sélection uniquement")
        self.multi_lim = _combo_couche(Qgis.LayerFilter.PolygonLayer)
        self.multi_lim.setAllowEmptyLayer(True, "aucune (limites tracées d'après le bâti)")
        self.multi_lim.setLayer(None)
        self.multi_lim_nom = QgsFieldComboBox()
        self.multi_lim_nom.setAllowEmptyFieldName(True)
        self.multi_lim.layerChanged.connect(lambda c: _choisir_champ_nom(self.multi_lim_nom, c))
        self.multi_mode = QComboBox()
        self.multi_mode.addItem("Rayon recentré sur le village (S, N, E, O)", MODE_RECENTRER)
        self.multi_mode.addItem("Limites des villages dans le rayon de recherche", MODE_LIMITES)
        self.multi_rayon = _spin(500, 50, 10000, 50, 0, "m")
        self.multi_rayon.setToolTip("Rayon fixe, utilisé seulement si le rayon automatique est décoché "
                                    "ou si aucun village n'est trouvé autour du point.")
        self.multi_couvrir = QCheckBox("Rayon automatique (couvre tout le village, propre à chaque point)")
        self.multi_couvrir.setToolTip("Le rayon va du centre retenu jusqu'au bâtiment le plus éloigné du "
                                      "village, plus 10 m. Un point déjà au centre du village n'est pas déplacé.")
        self.multi_couvrir.setChecked(True)
        self.multi_couvrir.toggled.connect(self._etat_multi)
        self.multi_dmax = _spin(1000, 0, 10000, 50, 0, "m")
        self.multi_dmax.setToolTip("Distance maximale de déplacement du point vers le sud, le nord, l'est ou l'ouest.")
        self.multi_pas = _spin(50, 10, 500, 10, 0, "m")
        self.multi_recherche = _spin(1000, 100, 10000, 100, 0, "m")
        self.multi_ecart = _spin(50, 10, 500, 5, 0, "m")
        self.multi_ecart.setToolTip("Deux bâtiments plus proches que cet écart appartiennent au même village.")
        self.multi_min = QSpinBox()
        self.multi_min.setRange(1, 1000)
        self.multi_min.setValue(20)
        self.multi_min.setSuffix(" bâtiments")
        self.multi_min.setToolTip("En dessous, le groupe n'est pas considéré comme un village (case isolée, hameau) "
                                 "et la recherche continue plus loin.")
        self.multi_amin = _spin(6, 0, 200, 1, 0, "m²")
        self.multi_reg = QComboBox()
        self.multi_reg.addItem("Bâtiment (formes droites, sans superposition)", "batiment")
        for k, t in REGULARISATIONS:
            self.multi_reg.addItem(t, k)
        self.multi_btn = QPushButton("Lancer le comptage")
        self.multi_btn.clicked.connect(self._lancer_multi)
        self.multi_txt = QPlainTextEdit()
        self.multi_txt.setReadOnly(True)
        self.multi_txt.setMinimumHeight(140)
        self.multi_export = QPushButton("Exporter le tableau (Excel ou CSV)…")
        self.multi_export.setEnabled(False)
        self.multi_export.clicked.connect(self._exporter_multi)
        self.multi_mode.currentIndexChanged.connect(self._etat_multi)
        f.addRow("Image", self.multi_raster)
        f.addRow("Modèle", self.multi_modele)
        f.addRow("Localités", self.multi_loc)
        f.addRow(b_imp)
        f.addRow("Champ du nom", self.multi_nom)
        f.addRow("", self.multi_selection)
        f.addRow("Limites des villages", self.multi_lim)
        f.addRow("Champ du nom (limites)", self.multi_lim_nom)
        f.addRow("Méthode pour les points", self.multi_mode)
        f.addRow("", self.multi_couvrir)
        f.addRow("Rayon fixe", self.multi_rayon)
        f.addRow("Décalage maximal", self.multi_dmax)
        f.addRow("Pas du décalage", self.multi_pas)
        f.addRow("Rayon de recherche", self.multi_recherche)
        f.addRow("Écart entre bâtiments", self.multi_ecart)
        f.addRow("Taille minimale d'un village", self.multi_min)
        f.addRow("Surface minimale", self.multi_amin)
        f.addRow("Forme", self.multi_reg)
        f.addRow(self.multi_btn)
        f.addRow(self.multi_txt)
        f.addRow(self.multi_export)
        self._etat_multi()
        return self._scroll(w)

    def _etat_multi(self):
        recentrer = self.multi_mode.currentData() == MODE_RECENTRER
        for wdg in (self.multi_couvrir, self.multi_dmax, self.multi_pas):
            wdg.setEnabled(recentrer)
        self.multi_rayon.setEnabled(recentrer and not self.multi_couvrir.isChecked())
        self.multi_recherche.setEnabled(not recentrer)

    def _importer_localites(self):
        chemin, _ = QFileDialog.getOpenFileName(
            self, "Importer des localités", "",
            "Localités (*.xlsx *.xls *.ods *.csv *.txt *.shp *.gpkg *.geojson *.json *.kml);;Tous les fichiers (*)")
        if not chemin:
            return
        nom = os.path.splitext(os.path.basename(chemin))[0]
        lyr = ouvrir_localites(chemin, nom)
        if not lyr.isValid():
            QMessageBox.warning(self, "BatiScan", "Fichier illisible : " + chemin)
            return
        if lyr.isSpatial():
            QgsProject.instance().addMapLayer(lyr)
            self.multi_loc.setLayer(lyr)
            self._msg(f"{lyr.featureCount()} localités importées depuis {os.path.basename(chemin)}.",
                      Qgis.MessageLevel.Success)
            return
        couche, erreur = points_depuis_tableau(lyr, nom, QgsProject.instance().crs())
        if couche is None:
            QMessageBox.warning(self, "BatiScan", erreur)
            return
        QgsProject.instance().addMapLayer(couche)
        self.multi_loc.setLayer(couche)
        ignores = lyr.featureCount() - couche.featureCount()
        self._msg(f"{couche.featureCount()} localités importées"
                  + (f", {ignores} lignes sans coordonnées ignorées" if ignores else "") + ".",
                  Qgis.MessageLevel.Warning if ignores else Qgis.MessageLevel.Success, 10)

    def _lancer_multi(self):
        raster, loc_lyr = self.multi_raster.currentLayer(), self.multi_loc.currentLayer()
        if not raster or not loc_lyr:
            self._msg("Choisissez une image et une couche de localités.", Qgis.MessageLevel.Warning)
            return
        ch = self._modele_pret(self.multi_modele.currentData())
        if not ch:
            return
        source = SourceImage(raster)
        ctx = QgsProject.instance()
        champ = self.multi_nom.currentField()
        tr = QgsCoordinateTransform(loc_lyr.crs(), source.crs, ctx)
        it = loc_lyr.getSelectedFeatures() if self.multi_selection.isChecked() else loc_lyr.getFeatures()
        est_point = loc_lyr.geometryType() == Qgis.GeometryType.Point
        localites = []
        for ft in it:
            if not ft.hasGeometry():
                continue
            g = QgsGeometry(ft.geometry())
            g.transform(tr)
            if est_point:
                g = QgsGeometry.fromPointXY(g.centroid().asPoint())
            nom = ft[champ] if champ else None
            localites.append({"nom": str(nom) if nom not in (None, "") else f"localité {ft.id()}",
                              "id": ft.id(), "geom": g, "point": est_point})
        if not localites:
            self._msg("Aucune localité à traiter.", Qgis.MessageLevel.Warning)
            return
        limites = []
        lim_lyr = self.multi_lim.currentLayer()
        if lim_lyr is not None:
            ch_lim = self.multi_lim_nom.currentField()
            tr_l = QgsCoordinateTransform(lim_lyr.crs(), source.crs, ctx)
            for ft in lim_lyr.getFeatures():
                if ft.hasGeometry():
                    g = QgsGeometry(ft.geometry())
                    g.transform(tr_l)
                    nom = ft[ch_lim] if ch_lim else None
                    limites.append((str(nom) if nom not in (None, "") else f"limite {ft.id()}", g))
        crs_sortie = ctx.crs()
        if crs_sortie.isGeographic() or not crs_sortie.isValid():
            crs_sortie = source.crs
        params = {"resolution": None, "seuil": None, "aire_min": self.multi_amin.value(),
                  "regularisation": self.multi_reg.currentData(), "gpu": self._gpu(),
                  "mode": self.multi_mode.currentData(), "rayon_m": self.multi_rayon.value(),
                  "couvrir": self.multi_couvrir.isChecked(), "decalage_max_m": self.multi_dmax.value(),
                  "pas_m": self.multi_pas.value(), "rayon_recherche_m": self.multi_recherche.value(),
                  "ecart_m": self.multi_ecart.value(), "min_batiments": self.multi_min.value()}
        if len(localites) > 50:
            rep = QMessageBox.question(
                self, "BatiScan",
                f"{len(localites)} localités à traiter. Chaque localité demande la détection de "
                "plusieurs km² d'image : le traitement peut durer plusieurs heures. Continuer ?")
            if rep != QMessageBox.StandardButton.Yes:
                return
        tache = TacheMulti(source, localites, limites, crs_sortie, ch["onnx"], params)
        tache._nom_localites = loc_lyr.name()
        self.multi_btn.setEnabled(False)
        self.multi_txt.setPlainText(f"Comptage de {len(localites)} localités en cours…")
        self._lancer(tache, self._fin_multi)

    def _fin_multi(self, tache):
        self.multi_btn.setEnabled(True)
        if not self._fin_tache(tache):
            self.multi_txt.setPlainText("Comptage interrompu.")
            return
        nom = tache._nom_localites
        projet = QgsProject.instance()
        zones = couche_memoire(f"Comptage par localité – {nom}", tache.crs_sortie, "Polygon",
                               champs_zones(), tache.zones)
        zones.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
            {"color": "0,0,0,0", "outline_color": "#2b83ba", "outline_width": "0.8", "outline_style": "dash"})))
        bat = couche_memoire(f"Bâtiments comptés – {nom}", tache.crs_sortie, "Polygon",
                             champs_batiments(), tache.batiments)
        _style_emprises(bat)
        projet.addMapLayer(zones)
        projet.addMapLayer(bat)
        if tache.p["mode"] == MODE_RECENTRER and tache.centres:
            projet.addMapLayer(couche_memoire(f"Centres des villages – {nom}", tache.crs_sortie, "Point",
                                              champs_centres(), tache.centres))
        self._derniere_multi = zones
        self.multi_export.setEnabled(True)
        s = tache.synthese
        lignes = [f"Localités traitées : {s['localites']}",
                  f"Zones comptées : {s['zones']}",
                  f"Bâtiments (somme des zones) : {s['batiments']}",
                  f"Bâtiments distincts (sans double compte) : {s['uniques']}",
                  f"dont à vérifier : {s['a_verifier']}",
                  f"Zones sans bâtiment : {s['zones_vides']}",
                  *([f"Localités non traitées (imagerie en ligne indisponible, à relancer) : {s['non_traitees']}"]
                    if s.get("non_traitees") else []),
                  f"Cellules d'image analysées : {s['cellules']} (résolution {tache.resolution} m/px)",
                  "", "Détail par zone :"]
        for z in tache.zones:
            lim = f" / {z['limite']}" if z["limite"] else ""
            dec = f", décalage {z['decalage']}" if z["decalage"] not in (None, "", "aucun") else ""
            lignes.append(f"- {z['localite']}{lim} : {z['nb_batiments']} bâtiments ({z['type_zone']}{dec})")
        self.multi_txt.setPlainText("\n".join(lignes))
        self._msg(f"{s['zones']} zones, {s['batiments']} bâtiments au total.", Qgis.MessageLevel.Success, 10)

    def _exporter_multi(self):
        zones = self._derniere_multi
        if zones is None or sip.isdeleted(zones) or QgsProject.instance().mapLayer(zones.id()) is None:
            self._msg("Relancez le comptage : la couche de résultats n'existe plus.", Qgis.MessageLevel.Warning)
            return
        chemin, filtre = QFileDialog.getSaveFileName(self, "Exporter le tableau", zones.name() + ".xlsx",
                                                     "Excel (*.xlsx);;CSV (*.csv)")
        if not chemin:
            return
        csv = chemin.lower().endswith(".csv") or (filtre.startswith("CSV") and not chemin.lower().endswith(".xlsx"))
        if csv and not chemin.lower().endswith(".csv"):
            chemin += ".csv"
        if not csv and not chemin.lower().endswith(".xlsx"):
            chemin += ".xlsx"
        err = exporter_tableau(zones, chemin, csv)
        if err:
            QMessageBox.warning(self, "BatiScan", "Export impossible : " + err)
            return
        self._msg("Tableau exporté : " + chemin, Qgis.MessageLevel.Success, 10)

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

    # ---------------------------------------------------------------- modèles
    def _onglet_modeles(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.liste_modeles = QListWidget()
        v.addWidget(QLabel("Modèles (stockés dans le profil QGIS) :"))
        v.addWidget(self.liste_modeles)
        h = QVBoxLayout()
        b1 = QPushButton("Télécharger")
        b1.clicked.connect(self._telecharger_selection)
        b2 = QPushButton("Ajouter un modèle .onnx…")
        b2.clicked.connect(self._ajouter_perso)
        b3 = QPushButton("Ouvrir le dossier")
        b3.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(models.dossier_modeles())))
        b4 = QPushButton("Retirer de la liste (modèle personnel)")
        b4.setToolTip("Retire le modèle personnel sélectionné de BatiScan. Le fichier .onnx reste sur le disque.")
        b4.clicked.connect(self._retirer_perso)
        for b in (b1, b2, b4, b3):
            h.addWidget(b)
        v.addLayout(h)
        if prive.actif():
            v.addWidget(QLabel("Édition personnelle : accès au dépôt privé des modèles (configuration "
                               "« Basic », jeton GitHub en lecture seule dans le mot de passe) :"))
            acces = QgsAuthConfigSelect(w)
            acces.setConfigId(prive.authcfg())
            acces.selectedConfigIdChanged.connect(prive.definir_authcfg)
            v.addWidget(acces)
        self.cb_gpu = QCheckBox("Utiliser le GPU si possible")
        self.cb_gpu.setChecked(self._gpu())
        self.cb_gpu.toggled.connect(lambda x: QgsSettings().setValue("batiscan/gpu", x))
        v.addWidget(self.cb_gpu)
        prov = QLabel("Moteurs onnxruntime : " + ", ".join(available_providers()))
        prov.setWordWrap(True)
        v.addWidget(prov)
        self._remplir_liste_modeles()
        return w

    def _remplir_liste_modeles(self):
        if not hasattr(self, "liste_modeles"):
            return
        self.liste_modeles.clear()
        for m in models.tous():
            etat = "en ligne" if m.get("distant") else "intégré" if m.get("integre") else ("installé" if models.chemins(m) else
                                                        "à télécharger (privé)" if m.get("prive") else "à télécharger")
            usage = "pointage par clic" if m["type"] == "sam" else "détection automatique"
            it = QListWidgetItem(f"{m['nom']} | {usage} | {etat}")
            if m.get("description"):
                it.setToolTip(m["description"])
            it.setData(256, m)
            self.liste_modeles.addItem(it)

    def _retirer_perso(self):
        it = self.liste_modeles.currentItem()
        m = it.data(256) if it else None
        if not m or not m.get("perso"):
            self._msg("Sélectionnez un modèle personnel dans la liste.", Qgis.MessageLevel.Info, 5)
            return
        models.retirer_modele_perso(m["fichier"])
        self._rafraichir_combos()
        self._msg(f"{os.path.basename(m['fichier'])} retiré de la liste (le fichier n'est pas supprimé).",
                  Qgis.MessageLevel.Success, 5)

    def _telecharger_selection(self):
        it = self.liste_modeles.currentItem()
        if it:
            m = it.data(256)
            if (m.get("url") or m.get("prive")) and not models.chemins(m):
                self._telecharger(m)

    def _telecharger(self, modele):
        if modele["id"] in self._telechargements:
            return
        if modele.get("prive"):
            self._telecharger_prive(modele)
            return
        fd, tmp = tempfile.mkstemp(suffix=".part", dir=models.dossier_modeles())
        os.close(fd)
        dl = QgsFileDownloader(QUrl(modele["url"]), tmp, "", True)

        def fini():
            try:
                models.installer_archive(modele, tmp)
                self._msg(f"Modèle installé : {modele['nom']}", Qgis.MessageLevel.Success)
            except Exception as exc:
                self._msg(f"Installation impossible : {exc}", Qgis.MessageLevel.Critical)
            self._telechargements.pop(modele["id"], None)
            self._rafraichir_combos()

        def erreur(erreurs):
            self._telechargements.pop(modele["id"], None)
            self._msg("Téléchargement échoué : " + "; ".join(erreurs), Qgis.MessageLevel.Critical, 10)

        def progression(recu, total):
            if total > 0:
                self.iface.statusBarIface().showMessage(
                    f"BatiScan : {modele['nom']} {100 * recu / total:.0f} %", 2000)

        dl.downloadCompleted.connect(fini)
        dl.downloadError.connect(erreur)
        dl.downloadProgress.connect(progression)
        self._telechargements[modele["id"]] = dl
        dl.startDownload()
        self._msg(f"Téléchargement de {modele['nom']} en cours…")

    def _telecharger_prive(self, modele):
        try:
            tache = prive.TacheTelechargementPrive(modele, models.dossier_modeles())
        except ValueError as exc:
            self._msg(f"Téléchargement impossible : {exc}", Qgis.MessageLevel.Warning, 10)
            return

        def fini():
            self._telechargements.pop(modele["id"], None)
            self._msg(f"Modèle installé : {modele['nom']}", Qgis.MessageLevel.Success)
            self._rafraichir_combos()
            self._remplir_liste_modeles()

        def echec():
            self._telechargements.pop(modele["id"], None)
            self._msg("Téléchargement échoué : " + (tache.erreur or "annulé"), Qgis.MessageLevel.Critical, 10)

        tache.taskCompleted.connect(fini)
        tache.taskTerminated.connect(echec)
        self._telechargements[modele["id"]] = tache
        QgsApplication.taskManager().addTask(tache)
        self._msg(f"Téléchargement de {modele['nom']} depuis le dépôt privé en cours…")

    def _ajouter_perso(self):
        path, _ = QFileDialog.getOpenFileName(self, "Modèle de segmentation ONNX", "", "ONNX (*.onnx)")
        if path:
            models.ajouter_modele_perso(path)
            self._rafraichir_combos()

    def fermer(self):
        if self._outil:
            self.iface.mapCanvas().unsetMapTool(self._outil)
