"""Modèles en ligne : le calcul se fait sur le serveur BatiScan, le modèle n'est jamais téléchargé.

Le plugin envoie chaque vignette (512 × 512 RGB, compressée) et reçoit les probabilités, puis la
suite (seuil, vectorisation, contrôle qualité) se fait sur le poste comme pour un modèle local.

Deux offres, comme les services en ligne du même genre : Gratuit (un crédit de vignettes par mois,
sans carte bancaire) et Pro (abonnement mensuel, crédit plus grand). L'utilisateur active le plugin
avec une clé reçue par courriel. La clé est rangée dans le gestionnaire d'authentification de QGIS
quand son mot de passe principal est défini, sinon dans les réglages du profil.
"""

import json
import zlib

import numpy as np
from qgis.core import QgsApplication, QgsAuthMethodConfig, QgsBlockingNetworkRequest, QgsSettings
from qgis.PyQt.QtCore import QByteArray, QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

from .segmenter import OnnxSegmenter

PREFIXE = "abonnement:"
CLE_URL = "batiscan/abonnement_url"
CLE_AUTH = "batiscan/abonnement_authcfg"
CLE_REGLAGES = "batiscan/abonnement_cle"
URL_DEFAUT = ""  # adresse du serveur, à fixer quand il sera en ligne

# découpage des modèles en ligne, pour annoncer le coût d'une zone avant le calcul (TacheAuto.vignettes_prevues)
TUILE, RECOUVREMENT, RESOLUTION_M = 512, 0.25, 0.30

CATALOGUE = [
    {
        "id": "abonnement_monde_v18",
        "nom": "Monde v18 (en ligne)",
        "description": "Ensemble de deux réseaux entraîné sur plusieurs pays d'Afrique, d'Europe et d'Amérique. "
                       "Calcul sur le serveur BatiScan, offre gratuite ou Pro (30 cm/px, connexion internet requise)",
        "type": "segmenteur",
        "distant": "monde_v18",
        "licence": "abonnement",
    },
    {
        "id": "abonnement_sahel1",
        "nom": "Sahel 1 Pro (en ligne)",
        "description": "Sahel 1 en pleine précision sur le serveur BatiScan : villages, bourgs et villes du Sahel, "
                       "maisons accolées séparées. Offre Pro (30 cm/px, connexion internet requise)",
        "type": "segmenteur",
        "distant": "sahel1",
        "licence": "abonnement",
    },
]


class ErreurAbonnement(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def url():
    return (QgsSettings().value(CLE_URL, "") or URL_DEFAUT).rstrip("/")


def definir_url(valeur):
    QgsSettings().setValue(CLE_URL, (valeur or "").strip())


def chemin(modele):
    return PREFIXE + modele["distant"]


def est_distant(ch):
    return isinstance(ch, str) and ch.startswith(PREFIXE)


# ------------------------------------------------------------------ clé d'activation
def _gestionnaire_utilisable():
    am = QgsApplication.authManager()
    return am is not None and not am.isDisabled() and am.masterPasswordIsSet()


def cle_enregistree():
    """Clé d'activation enregistrée, ou chaîne vide."""
    s = QgsSettings()
    ident = s.value(CLE_AUTH, "") or ""
    if ident:
        cfg = QgsAuthMethodConfig()
        if QgsApplication.authManager().loadAuthenticationConfig(ident, cfg, True):
            return cfg.config("password") or ""
    return s.value(CLE_REGLAGES, "") or ""


def enregistrer_cle(cle):
    s = QgsSettings()
    effacer_cle()
    if _gestionnaire_utilisable():
        cfg = QgsAuthMethodConfig("Basic")
        cfg.setName("BatiScan (clé d'activation)")
        cfg.setConfig("username", "batiscan")
        cfg.setConfig("password", cle)
        if QgsApplication.authManager().storeAuthenticationConfig(cfg, True):
            s.setValue(CLE_AUTH, cfg.id())
            return
    s.setValue(CLE_REGLAGES, cle)


def effacer_cle():
    s = QgsSettings()
    ident = s.value(CLE_AUTH, "") or ""
    if ident:
        QgsApplication.authManager().removeAuthenticationConfig(ident)
    s.setValue(CLE_AUTH, "")
    s.setValue(CLE_REGLAGES, "")


def _cle():
    cle = cle_enregistree()
    if not cle:
        raise ErreurAbonnement("BatiScan n'est pas activé : bouton Compte, puis clé d'activation", 401)
    return cle


MESSAGES = {
    401: "clé d'activation inconnue ou remplacée",
    402: "abonnement expiré ou non payé",
    403: "ce modèle n'est pas compris dans votre offre",
    429: "crédit de vignettes du mois épuisé",
}


def _appel(chemin_api, corps=None, entetes=None, cle=None, sans_cle=False, type_corps="application/octet-stream",
           delai_ms=15000):
    base = url()
    if not base:
        raise ErreurAbonnement("l'adresse du serveur BatiScan n'est pas configurée (bouton Compte, réglages avancés)")
    r = QNetworkRequest(QUrl(base + chemin_api))
    r.setTransferTimeout(delai_ms)  # serveur absent : ne pas figer QGIS
    if not sans_cle:
        r.setRawHeader(b"Authorization", b"Bearer " + (cle or _cle()).encode("ascii"))
    # jamais de réponse tirée du cache disque de QGIS : chaque appel doit être vérifié par le serveur
    r.setAttribute(QNetworkRequest.Attribute.CacheLoadControlAttribute, QNetworkRequest.CacheLoadControl.AlwaysNetwork)
    r.setAttribute(QNetworkRequest.Attribute.CacheSaveControlAttribute, False)
    for k, v in (entetes or {}).items():
        r.setRawHeader(k.encode(), v.encode())
    req = QgsBlockingNetworkRequest()
    if corps is None:
        err = req.get(r)
    else:
        r.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, type_corps)
        err = req.post(r, QByteArray(corps))
    rep = req.reply()
    code = rep.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    if err != QgsBlockingNetworkRequest.ErrorCode.NoError or code != 200:
        try:
            detail = json.loads(bytes(rep.content())).get("erreur")
        except (ValueError, AttributeError):
            detail = None
        if code in MESSAGES and (code != 429 or not sans_cle):
            raise ErreurAbonnement(MESSAGES[code], code)
        raise ErreurAbonnement(detail or f"serveur BatiScan injoignable ou en erreur ({code or req.errorMessage()})",
                               code)
    return rep


def compte(cle=None):
    """État du compte : offre, vignettes restantes, renouvellement, lien vers Pro."""
    return json.loads(bytes(_appel("/v1/compte", cle=cle).content()))


def activer(cle):
    """Vérifie la clé auprès du serveur puis l'enregistre. Renvoie l'état du compte."""
    cle = (cle or "").strip()
    if not cle:
        raise ErreurAbonnement("collez la clé reçue par courriel")
    c = compte(cle)
    enregistrer_cle(cle)
    return c


def initier_paiement(formule, quantite=1):
    """Paiement en ligne d'un pass : le serveur renvoie l'adresse de la page de paiement CinetPay."""
    corps = json.dumps({"formule": formule, "quantite": quantite}).encode("utf-8")
    return json.loads(bytes(_appel("/v1/paiement/initier", corps, type_corps="application/json",
                                   delai_ms=45000).content()))


def etat_paiement(transaction):
    """État d'un paiement en ligne (le serveur le revérifie auprès de CinetPay)."""
    return json.loads(bytes(_appel(f"/v1/paiement/{transaction}", delai_ms=45000).content()))


def demander_cle(courriel):
    """Inscription à l'offre gratuite : le serveur envoie la clé par courriel.

    Renvoie la clé si le serveur est en mode essai (pas d'envoi de courriel), sinon None."""
    corps = json.dumps({"courriel": (courriel or "").strip()}).encode("utf-8")
    rep = json.loads(bytes(_appel("/v1/inscription", corps, sans_cle=True, type_corps="application/json").content()))
    return rep.get("cle")


class SegmenteurDistant(OnnxSegmenter):
    """Même interface qu'OnnxSegmenter ; seules les probabilités viennent du serveur."""

    def __init__(self, ch, use_gpu=True, classe=None):
        self.ident = ch[len(PREFIXE):]
        self.cle = _cle()
        self.meta = json.loads(bytes(_appel(f"/v1/modeles/{self.ident}", cle=self.cle).content()))
        m = self.meta
        self.tile = int(m.get("tiles_size", 512))
        self.resolution_m = float(m.get("resolution", 30)) / 100.0
        self.overlap = float(m.get("tiles_overlap", 25)) / 100.0
        self.threshold = float(m.get("seg_thresh", 0.5))
        self.class_names = {int(k): str(v) for k, v in (m.get("class_names") or {}).items()}
        self.classe = 1
        c = m.get("batiscan_contour")
        self.contour = int(c) if c is not None else None

    def probabilites(self, rgb):
        h, w = rgb.shape[:2]
        corps = zlib.compress(np.ascontiguousarray(rgb, np.uint8).tobytes(), 6)
        rep = _appel(f"/v1/segmenter/{self.ident}", corps, {"X-Forme": f"{h},{w}"}, self.cle, delai_ms=120000)
        forme = tuple(int(v) for v in bytes(rep.rawHeader(b"X-Forme")).decode().split(","))
        p = np.frombuffer(zlib.decompress(bytes(rep.content())), np.uint8).reshape(forme)
        return p.astype(np.float32) / 255.0


def ouvrir(ch, use_gpu=True):
    """Segmenteur local ou distant selon le « chemin » du modèle."""
    return SegmenteurDistant(ch, use_gpu) if est_distant(ch) else OnnxSegmenter(ch, use_gpu)
