"""Compte BatiScan : bandeau d'état en haut du panneau et petite fenêtre d'activation.

Même parcours que les services en ligne du même genre : l'utilisateur reçoit une clé gratuite par
courriel, la colle, et voit en permanence son crédit de vignettes du mois. Le bouton « Passer à Pro »
ouvre la page de paiement dans le navigateur.
"""

from qgis.PyQt.QtCore import Qt, QTimer, QUrl, pyqtSignal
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


def ouvrir_pro(parent, c):
    c = c or {}
    if c.get("lien_pro"):
        QDesktopServices.openUrl(QUrl(c["lien_pro"]))
    elif c.get("paiement_en_ligne") or c.get("paiement_manuel"):
        DialoguePaiement(c, parent).exec()
    elif not c:
        QMessageBox.information(parent, "BatiScan", "Activez d'abord BatiScan (bouton Compte) : la page Pro "
                                                    "s'affiche ensuite avec les moyens de paiement.")
    else:
        QMessageBox.information(parent, "BatiScan", "Le paiement de l'offre Pro n'est pas encore ouvert.")


def milliers(n):
    return f"{int(n):,}".replace(",", " ")


def decimal_fr(x, n=1):
    return f"{x:.{n}f}".replace(".", ",")


def devise(code):
    return {"XOF": "FCFA", "XAF": "FCFA"}.get(code or "", code or "")


class DialoguePaiement(QDialog):
    """Passer à Pro : passes au jour, à la semaine ou au mois, prix proportionnels au mois.

    Paiement en ligne (Orange Money, Moov Money, carte par CinetPay) : le bouton « Payer » ouvre la
    page de paiement et la fenêtre suit le paiement ; le pass s'active seul dès que le serveur l'a
    vérifié auprès de CinetPay. En secours : transfert sur le numéro du vendeur, activé à la main."""

    SUIVI_MS = 5000
    SUIVI_MAX = 360  # 30 minutes

    def __init__(self, c, parent=None):
        super().__init__(parent)
        self.setWindowTitle("BatiScan – passer à Pro")
        self.setMinimumWidth(360)
        p = c.get("paiement_manuel") or {}
        offres = c.get("offres") or []
        v = QVBoxLayout(self)
        titre = QLabel("<b>Offre Pro</b> : Monde v18 et Sahel 1 Pro, au choix pour un jour, "
                       "une semaine ou un mois. Le pass démarre dès la vérification du paiement.")
        titre.setWordWrap(True)
        v.addWidget(titre)
        lignes = []
        for o in offres:
            prix = f"{milliers(o.get('prix') or 0)} {devise(o.get('devise'))}"
            lignes.append(f"<tr><td><b>{o.get('nom')}</b></td><td align='right'>{prix}</td>"
                          f"<td>{milliers(o.get('vignettes') or 0)} vignettes ≈ {decimal_fr(o.get('km2') or 0)} km²</td>"
                          f"<td>motif <b>{o.get('reference')}</b></td></tr>")
        tableau = QLabel("<table cellspacing='6'>" + "".join(lignes) + "</table>")
        tableau.setTextInteractionFlags(tableau.textInteractionFlags() | Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(tableau)
        if offres and offres[-1].get("prix_vignette"):
            o = offres[-1]
            unite = o["prix_vignette"]
            par_km2 = unite * (o["vignettes"] / o["km2"]) if o.get("km2") else None
            equiv = QLabel(f"Équivalence : 1 vignette ≈ {decimal_fr(unite)} {devise(o.get('devise'))}"
                           + (f" ; 1 km² ≈ {milliers(round(o['vignettes'] / o['km2']))} vignettes ≈ "
                              f"{milliers(round(par_km2, -1))} {devise(o.get('devise'))}" if par_km2 else "")
                           + ". Le prix d'un pass court est proportionnel à celui du mois.")
            equiv.setWordWrap(True)
            v.addWidget(equiv)
        self.active = False
        self._transaction, self._tours = None, 0
        self._minuterie = QTimer(self)
        self._minuterie.timeout.connect(self._suivre)
        if c.get("paiement_en_ligne"):
            g = QGroupBox("Payer en ligne : " + (c.get("paiement_en_ligne_libelle") or "mobile money ou carte bancaire"))
            gv = QVBoxLayout(g)
            for o in offres:
                b = QPushButton(f"Payer {o.get('nom')} : {milliers(o.get('prix') or 0)} {devise(o.get('devise'))}")
                b.clicked.connect(lambda _=False, code=o["formule"]: self._payer(code))
                gv.addWidget(b)
            self.etat_paiement = QLabel("Le pass s'active tout seul dès que le paiement est confirmé.")
            self.etat_paiement.setWordWrap(True)
            gv.addWidget(self.etat_paiement)
            v.addWidget(g)
        if p.get("moyens"):
            v.addWidget(QLabel("<b>Ou par transfert</b> (activation après vérification à la main) :"))
        for m in p.get("moyens", []):
            g = QGroupBox(m.get("nom", "Paiement"))
            f = QFormLayout(g)
            num = QLineEdit(m.get("numero", ""))
            num.setReadOnly(True)
            copier = QToolButton()
            copier.setText("Copier")
            copier.clicked.connect(lambda _=False, t=m.get("numero", ""): QApplication.clipboard().setText(t))
            ligne = QWidget()
            h = QHBoxLayout(ligne)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(num, 1)
            h.addWidget(copier)
            f.addRow("Numéro", ligne)
            v.addWidget(g)
        etapes = QLabel("" if not p.get("moyens") else
            "1. Envoyez le prix du pass choisi au numéro ci-dessus.<br>"
            "2. Indiquez son motif (par exemple " + (offres[0]["reference"] if offres else "") + ") dans le transfert.<br>"
            "3. Gardez le numéro de transaction reçu par SMS."
            + (f"<br><br>{p['delai']}" if p.get("delai") else "")
            + (f"<br>Contact : {p['contact']}" if p.get("contact") else ""))
        etapes.setWordWrap(True)
        v.addWidget(etapes)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def _payer(self, formule):
        try:
            r = abonnement.initier_paiement(formule)
        except abonnement.ErreurAbonnement as e:
            QMessageBox.warning(self, "BatiScan", f"Paiement impossible : {e}.")
            return
        self._transaction, self._tours = r["transaction"], 0
        QDesktopServices.openUrl(QUrl(r["url"]))
        self.etat_paiement.setText(f"Page de paiement ouverte dans le navigateur ({milliers(r['montant'])} "
                                   f"{devise(r['devise'])}). En attente de la confirmation…")
        self._minuterie.start(self.SUIVI_MS)

    def _suivre(self):
        self._tours += 1
        try:
            e = abonnement.etat_paiement(self._transaction)
        except abonnement.ErreurAbonnement:
            e = {"statut": "en_attente"}
        statut = e.get("statut")
        if statut == "payee":
            self._minuterie.stop()
            self.active = True
            self.etat_paiement.setText("<b>Paiement confirmé : " + resume(e.get("compte")) + "</b>")
            QMessageBox.information(self, "BatiScan", "Paiement confirmé, votre pass Pro est actif.")
        elif statut in ("refusee", "anomalie"):
            self._minuterie.stop()
            self.etat_paiement.setText("Le paiement n'a pas abouti. Rien n'a été activé ; vous pouvez réessayer.")
        elif self._tours >= self.SUIVI_MAX:
            self._minuterie.stop()
            self.etat_paiement.setText("Toujours en attente. Si vous avez payé, le pass s'activera dès la "
                                       "confirmation : rouvrez le compte plus tard.")

    def done(self, r):
        self._minuterie.stop()
        super().done(r)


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
        self.pro.setText("Pro")
        self.pro.setToolTip("Passer à l'offre Pro")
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

        g = QGroupBox("Clé d'activation")
        f = QFormLayout(g)
        self.cle = QLineEdit()
        self.cle.setEchoMode(QLineEdit.EchoMode.Password)
        self.cle.setPlaceholderText("bsk_…")
        b_act = QPushButton("Activer")
        b_act.clicked.connect(self._activer)
        self.b_sortir = QPushButton("Retirer la clé de ce poste")
        self.b_sortir.clicked.connect(self._retirer)
        f.addRow(self.cle)
        f.addRow(b_act)
        f.addRow(self.b_sortir)
        v.addWidget(g)

        g = QGroupBox("Pas encore de clé ? Offre gratuite, sans carte bancaire")
        f = QFormLayout(g)
        self.courriel = QLineEdit()
        self.courriel.setPlaceholderText("votre.adresse@exemple.org")
        b_inscr = QPushButton("Recevoir ma clé par courriel")
        b_inscr.clicked.connect(self._inscrire)
        f.addRow("Courriel", self.courriel)
        f.addRow(b_inscr)
        v.addWidget(g)

        self.b_pro = QPushButton("Passer à Pro")
        self.b_pro.clicked.connect(lambda: ouvrir_pro(self, self._compte))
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
