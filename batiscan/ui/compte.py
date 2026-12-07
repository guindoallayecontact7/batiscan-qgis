"""Compte BatiScan : bandeau d'état en haut du panneau et petite fenêtre d'activation.

Même parcours que les services en ligne du même genre : l'utilisateur reçoit une clé gratuite par
courriel, la colle, et voit en permanence son crédit de vignettes du mois. Le bouton « Passer à Pro »
ouvre la page de paiement dans le navigateur.
"""

from qgis.PyQt.QtCore import QUrl, pyqtSignal
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import abonnement


def date_fr(iso):
    return "/".join(reversed((iso or "")[:10].split("-"))) if iso else ""


def date_heure_fr(iso):
    """Date et heure locales d'une date ISO du serveur (les passes courts se comptent en heures)."""
    import datetime as dt
    try:
        return dt.datetime.fromisoformat(iso).astimezone().strftime("%d/%m/%Y à %H:%M")
    except (TypeError, ValueError):
        return date_fr(iso)


def resume(c):
    """Une ligne : offre et crédit restant."""
    if c is None:
        return "Non activé · modèles en ligne indisponibles"
    nom = c.get("formule_nom") or c.get("formule") or "?"
    reste, total = c.get("vignettes_restantes"), c.get("vignettes_par_mois")
    credit = f"{reste} / {total} vignettes" if total else "vignettes illimitées"
    if c.get("gratuit"):
        return f"{nom} · {credit} · renouvelé le {date_fr(c.get('renouvellement'))}"
    return f"{nom} · {credit} · jusqu’au {date_heure_fr(c.get('expire_le'))}"


def ouvrir_pro(parent, c=None):
    """« Activer la version Pro » : code du poste, WhatsApp du vendeur, clé de licence."""
    d = DialogueLicence(parent)
    d.exec()
    return d.active


def milliers(n):
    return f"{int(n):,}".replace(",", " ")


def decimal_fr(x, n=1):
    return f"{x:.{n}f}".replace(".", ",")


def devise(code):
    return {"XOF": "FCFA", "XAF": "FCFA"}.get(code or "", code or "")


class DialogueLicence(QDialog):
    """Activer BatiScan Pro sur ce poste.

    Le client envoie le code de son poste au vendeur par WhatsApp, paie, et reçoit une clé de
    licence valable sur ce seul poste, utilisable une seule fois (le serveur la lie au poste à la
    première activation)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("BatiScan – activer la version Pro")
        self.setMinimumWidth(380)
        self.active = False
        try:
            self.contact = abonnement.contact()
        except abonnement.ErreurAbonnement:
            self.contact = {}
        v = QVBoxLayout(self)
        titre = QLabel("<b>BatiScan Pro</b> : modèles en ligne Monde v18 et Sahel 1 Pro, sur ce poste.")
        titre.setWordWrap(True)
        v.addWidget(titre)
        offres = self.contact.get("offres") or []
        if offres:
            t = QLabel("<br>".join(f"{o.get('nom', 'Pro')} : <b>{milliers(o.get('prix') or 0)} "
                                   f"{devise(o.get('devise', 'XOF'))}</b>" for o in offres))
            v.addWidget(t)

        g = QGroupBox("1. Code de ce poste")
        h = QHBoxLayout(g)
        code = QLineEdit(abonnement.code_poste())
        code.setReadOnly(True)
        copier = QToolButton()
        copier.setText("Copier")
        copier.clicked.connect(lambda: QApplication.clipboard().setText(abonnement.code_poste()))
        h.addWidget(code, 1)
        h.addWidget(copier)
        v.addWidget(g)

        g = QGroupBox("2. Demander la licence et payer")
        gv = QVBoxLayout(g)
        self.b_whatsapp = QPushButton("Écrire sur WhatsApp")
        self.b_whatsapp.setMinimumHeight(30)
        self.b_whatsapp.clicked.connect(self._whatsapp)
        self.b_whatsapp.setEnabled(bool(self.contact.get("whatsapp")))
        gv.addWidget(self.b_whatsapp)
        moyens = self.contact.get("paiement") or []
        texte = ("Le message contient déjà le code de ce poste. "
                 + ("Paiement : " + ", ".join(f"{m.get('nom')} {m.get('numero')}" for m in moyens) + ". "
                    if moyens else "")
                 + "Après le paiement, vous recevez votre clé de licence par WhatsApp.")
        if not self.contact.get("whatsapp"):
            texte = "Contact indisponible : vérifiez la connexion au serveur BatiScan (Compte, réglages avancés)."
        aide = QLabel(texte)
        aide.setWordWrap(True)
        gv.addWidget(aide)
        v.addWidget(g)

        g = QGroupBox("3. Coller la clé de licence")
        gv = QVBoxLayout(g)
        self.cle = QLineEdit()
        self.cle.setPlaceholderText("BSL1.…")
        b = QPushButton("Activer")
        b.clicked.connect(self._activer)
        gv.addWidget(self.cle)
        gv.addWidget(b)
        note = QLabel("Une clé ne fonctionne que sur ce poste et ne peut être activée qu'une fois.")
        note.setWordWrap(True)
        gv.addWidget(note)
        v.addWidget(g)
        self.etat = QLabel("")
        self.etat.setWordWrap(True)
        v.addWidget(self.etat)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def _whatsapp(self):
        from urllib.parse import quote
        numero = "".join(c for c in self.contact.get("whatsapp", "") if c.isdigit())
        message = (self.contact.get("message") or "Bonjour, je souhaite activer BatiScan Pro.") + \
            f"\nCode de mon poste : {abonnement.code_poste()}"
        QDesktopServices.openUrl(QUrl(f"https://wa.me/{numero}?text={quote(message)}"))

    def _activer(self):
        try:
            c = abonnement.activer(self.cle.text())
        except abonnement.ErreurAbonnement as e:
            QMessageBox.warning(self, "BatiScan", f"Activation impossible : {e}.")
            return
        self.active = True
        self.cle.clear()
        self.etat.setText("<b>Activé : " + resume(c) + "</b>")
        QMessageBox.information(self, "BatiScan", "BatiScan Pro est activé sur ce poste.")


class BandeauCompte(QWidget):
    """Ligne compacte en haut du panneau : état du compte, Compte…, Pro."""

    change = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.etat = None
        h = QHBoxLayout(self)
        h.setContentsMargins(4, 2, 4, 2)
        self.texte = QLabel()
        self.texte.setWordWrap(True)
        self.pro = QToolButton()
        self.pro.setText("Activer Pro")
        self.pro.setToolTip("Activer la version Pro sur ce poste (licence)")
        self.pro.clicked.connect(self._pro)
        b = QToolButton()
        b.setText("Compte…")
        b.clicked.connect(self.ouvrir_compte)
        h.addWidget(self.texte, 1)
        h.addWidget(self.pro)
        h.addWidget(b)
        self.rafraichir()

    def rafraichir(self):
        self.etat = None
        # sans serveur BatiScan configuré (version publique), l'offre Pro n'est pas affichée
        self.setVisible(bool(abonnement.url()))
        if abonnement.cle_enregistree() and abonnement.url():
            try:
                self.etat = abonnement.compte()
            except abonnement.ErreurAbonnement as e:
                self.texte.setText(f"Compte : {e}")
                self.texte.setToolTip(str(e))
                self.pro.setVisible(False)
                return
        self.texte.setText(resume(self.etat))
        self.texte.setToolTip(resume(self.etat))
        self.pro.setVisible(self.etat is None or bool(self.etat.get("gratuit")))

    def _pro(self):
        ouvrir_pro(self, self.etat)
        self.rafraichir()  # un pass payé en ligne s'affiche tout de suite

    def ouvrir_compte(self):
        DialogueCompte(self).exec()
        self.rafraichir()
        self.change.emit()


class DialogueCompte(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("BatiScan – compte")
        self.setMinimumWidth(360)
        v = QVBoxLayout(self)

        self.etat = QLabel()
        self.etat.setWordWrap(True)
        v.addWidget(self.etat)

        g = QGroupBox("Clé de licence ou clé d'essai gratuite")
        f = QFormLayout(g)
        self.cle = QLineEdit()
        self.cle.setEchoMode(QLineEdit.EchoMode.Password)
        self.cle.setPlaceholderText("BSL1.… ou bsk_…")
        b_act = QPushButton("Activer")
        b_act.clicked.connect(self._activer)
        self.b_sortir = QPushButton("Retirer la clé de ce poste")
        self.b_sortir.clicked.connect(self._retirer)
        f.addRow(self.cle)
        f.addRow(b_act)
        f.addRow(self.b_sortir)
        v.addWidget(g)

        g = QGroupBox("Essai gratuit : clé reçue par courriel")
        f = QFormLayout(g)
        self.courriel = QLineEdit()
        self.courriel.setPlaceholderText("votre.adresse@exemple.org")
        b_inscr = QPushButton("Recevoir ma clé par courriel")
        b_inscr.clicked.connect(self._inscrire)
        f.addRow("Courriel", self.courriel)
        f.addRow(b_inscr)
        v.addWidget(g)

        self.b_pro = QPushButton("Activer la version Pro")
        self.b_pro.clicked.connect(self._pro)
        v.addWidget(self.b_pro)

        avance = QToolButton()
        avance.setText("Réglages avancés")
        avance.setCheckable(True)
        self.zone_avancee = QWidget()
        fa = QFormLayout(self.zone_avancee)
        fa.setContentsMargins(0, 0, 0, 0)
        self.adresse = QLineEdit(abonnement.url())
        self.adresse.setPlaceholderText("https://…")
        self.adresse.editingFinished.connect(self._changer_adresse)
        fa.addRow("Serveur", self.adresse)
        self.zone_avancee.setVisible(False)
        avance.toggled.connect(self.zone_avancee.setVisible)
        v.addWidget(avance)
        v.addWidget(self.zone_avancee)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self._compte = None
        self._maj()

    def _maj(self):
        self._compte = None
        if abonnement.cle_enregistree() and abonnement.url():
            try:
                self._compte = abonnement.compte()
            except abonnement.ErreurAbonnement as e:
                self.etat.setText(f"<b>Compte</b> : {e}.")
                self.b_sortir.setEnabled(True)
                self.b_pro.setVisible(True)
                return
        c = self._compte
        if c is None:
            self.etat.setText("<b>Non activé.</b> Collez votre clé, ou recevez une clé gratuite par courriel.")
        else:
            pro = c.get("pro") or {}
            texte = f"<b>{resume(c)}</b><br>Compte : {c.get('client')}"
            if c.get("gratuit") and pro.get("prix_mensuel"):
                texte += (f"<br>Pro : {milliers(pro['prix_mensuel'])} {devise(pro.get('devise'))} par mois, "
                          f"{milliers(pro.get('vignettes_par_mois') or 0)} vignettes")
            self.etat.setText(texte)
        self.b_sortir.setEnabled(bool(abonnement.cle_enregistree()))
        self.b_pro.setVisible(c is None or bool(c.get("gratuit")))

    def _pro(self):
        if ouvrir_pro(self):
            self._maj()

    def _changer_adresse(self):
        abonnement.definir_url(self.adresse.text())
        self._maj()

    def _activer(self):
        try:
            abonnement.activer(self.cle.text())
        except abonnement.ErreurAbonnement as e:
            QMessageBox.warning(self, "BatiScan", f"Activation impossible : {e}.")
            return
        self.cle.clear()
        self._maj()
        QMessageBox.information(self, "BatiScan", "BatiScan est activé sur ce poste.")

    def _retirer(self):
        abonnement.effacer_cle()
        self._maj()

    def _inscrire(self):
        try:
            cle = abonnement.demander_cle(self.courriel.text())
        except abonnement.ErreurAbonnement as e:
            QMessageBox.warning(self, "BatiScan", f"Demande impossible : {e}.")
            return
        if cle:  # serveur d'essai sans courriel : la clé revient directement
            abonnement.activer(cle)
            self._maj()
            QMessageBox.information(self, "BatiScan", "Serveur d'essai : la clé a été activée directement.")
        else:
            QMessageBox.information(self, "BatiScan", "Clé envoyée. Ouvrez le courriel, copiez la clé, "
                                                      "collez-la ci-dessus puis cliquez sur « Activer ».")
