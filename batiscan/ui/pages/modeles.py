"""Gestion des modèles."""

import os
import tempfile
from qgis.core import Qgis, QgsApplication, QgsFileDownloader, QgsSettings
from qgis.gui import QgsAuthConfigSelect
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from ...core import fiches, models, prive
from ...core.runtime import available_providers


class PageModeles:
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
            if m.get("distant"):
                etat = "en ligne"
            elif m.get("integre"):
                etat = "intégré"
            elif models.chemins(m):
                etat = "installé"
            else:
                etat = "à télécharger (privé)" if m.get("prive") else "à télécharger"
            usage = "pointage par clic" if m["type"] == "sam" else "détection automatique"
            it = QListWidgetItem(f"{m['nom']} | {usage} | {etat}")
            if fiches.texte(m):
                it.setToolTip(fiches.texte(m))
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
