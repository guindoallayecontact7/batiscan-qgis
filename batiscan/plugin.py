"""Point d'entrée QGIS : menu, barre d'outils et panneau BatiScan."""

import os

from qgis.core import QgsApplication, QgsSettings
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QMessageBox

from . import dependances


class BatiScanPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.dock = None
        self.action = None
        self.fournisseur = None

    def initGui(self):
        icone = QIcon(os.path.join(os.path.dirname(__file__), "icon.png"))
        self.action = QAction(icone, "BatiScan – cartographie des bâtiments", self.iface.mainWindow())
        self.action.setCheckable(True)
        self.action.triggered.connect(self.basculer)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToRasterMenu("BatiScan", self.action)
        self.initProcessing()

    def initProcessing(self):
        """Algorithmes batiscan:etat, batiscan:detecter et batiscan:contour_points dans Processing."""
        from .traitements.fournisseur import FournisseurBatiScan
        self.fournisseur = FournisseurBatiScan()
        QgsApplication.processingRegistry().addProvider(self.fournisseur)

    def unload(self):
        if self.fournisseur is not None:
            QgsApplication.processingRegistry().removeProvider(self.fournisseur)
            self.fournisseur = None
        if self.dock:
            self.dock.fermer()
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None
        self.iface.removePluginRasterMenu("BatiScan", self.action)
        self.iface.removeToolBarIcon(self.action)

    def _verifier_dependances(self):
        manque = dependances.manquantes()
        if not manque:
            return True
        rep = QMessageBox.question(
            self.iface.mainWindow(), "BatiScan",
            "Bibliothèques manquantes : " + ", ".join(manque) + ".\n\n"
            "Les installer maintenant avec pip (dans votre profil utilisateur) ?")
        if rep != QMessageBox.StandardButton.Yes:
            return False
        ok, journal = dependances.installer(manque)
        if ok:
            QMessageBox.information(self.iface.mainWindow(), "BatiScan",
                                    "Installation terminée. Redémarrez QGIS puis rouvrez BatiScan.")
        else:
            QMessageBox.critical(self.iface.mainWindow(), "BatiScan",
                                 "Échec de l'installation :\n\n" + journal[-3000:])
        return False

    def basculer(self, visible):
        if self.dock is None:
            if not self._verifier_dependances():
                self.action.setChecked(False)
                return
            from .ui.dock import DockBatiScan

            self.dock = DockBatiScan(self.iface, self.iface.mainWindow())
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
            self.dock.visibilityChanged.connect(self.action.setChecked)
            # petite fenêtre flottante par défaut ; si l'utilisateur l'ancre, on s'en souvient
            if not QgsSettings().value("batiscan/fenetre_ancree", False, type=bool):
                self.dock.setFloating(True)
                fen = self.iface.mainWindow().geometry()
                self.dock.resize(360, min(600, int(fen.height() * 0.8)))
                self.dock.move(fen.right() - 360 - 40, fen.top() + 120)
            self.dock.topLevelChanged.connect(
                lambda flottante: QgsSettings().setValue("batiscan/fenetre_ancree", not flottante))
        self.dock.setVisible(visible)
