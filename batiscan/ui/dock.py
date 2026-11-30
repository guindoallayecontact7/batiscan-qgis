"""Panneau principal de BatiScan : assemble les pages (ui/pages)."""

from qgis.core import Qgis, QgsApplication, QgsSettings
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDockWidget,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from ..core import fiches, models, prive
from .compte import BandeauCompte

from .pages.points import PagePoints
from .pages.clic import PageClic
from .pages.auto import PageAuto
from .pages.multi import PageMulti
from .pages.controle import PageControle
from .pages.jeu import PageJeu
from .pages.modeles import PageModeles
from .pages.relecture import PageRelecture


class DockBatiScan(PagePoints, PageClic, PageAuto, PageMulti, PageControle, PageJeu, PageModeles,
                   PageRelecture, QDockWidget):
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
                                       (self._onglet_relecture(), "Relire", "Relire et corriger les bâtiments"),
                                       (self._onglet_points(), "Points", "Points → emprises"),
                                       (self._onglet_clic(), "Clic", "Un clic par toit"),
                                       (self._onglet_multi(), "Multi", "Multi-localités"),
                                       (self._onglet_qc(), "Contrôle", "Contrôle qualité"),
                                       (self._onglet_jeu(), "Jeu", "Jeu d'entraînement"),
                                       (self._onglet_modeles(), "Modèles", "Modèles")):
                contenu.setTabToolTip(contenu.addTab(page, court), long_)
        else:
            # version publiée : détecter, puis relire et corriger
            contenu = QTabWidget()
            contenu.setDocumentMode(True)
            contenu.setTabToolTip(contenu.addTab(self._onglet_auto(), "Détecter"), "Image, modèle, zone, lancer")
            contenu.setTabToolTip(contenu.addTab(self._onglet_relecture(), "Relire"),
                                  "Relire et corriger les bâtiments avant de les garder")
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
            if fiches.texte(m):
                c.setItemData(c.count() - 1, fiches.texte(m), Qt.ItemDataRole.ToolTipRole)
        return c

    def _rafraichir_combos(self):
        for nom, t in (("pt_modele", "sam"), ("clic_modele", "sam"), ("auto_modele", "segmenteur"),
                       ("multi_modele", "segmenteur"), ("rel_modele", "sam")):
            c = getattr(self, nom, None)
            if c is None or not c.isEnabled():  # onglet absent de la version publiée, ou relecture en cours
                continue
            actuel = c.currentText()
            c.clear()
            for m in models.tous(t):
                c.addItem(m["nom"], m)
                if fiches.texte(m):
                    c.setItemData(c.count() - 1, fiches.texte(m), Qt.ItemDataRole.ToolTipRole)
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

    def fermer(self):
        if self._outil:
            self.iface.mapCanvas().unsetMapTool(self._outil)
        if getattr(self, "_outil_relecture", None) is not None:
            self.iface.mapCanvas().unsetMapTool(self._outil_relecture)
        if getattr(self, "_outil_rideau", None) is not None:
            self.iface.mapCanvas().unsetMapTool(self._outil_rideau)
