"""Modèles sur abonnement : le calcul se fait sur le serveur BatiScan, le modèle n'est jamais téléchargé.

Le plugin envoie chaque vignette (512 × 512 RGB, compressée) et reçoit les probabilités, puis la
suite (seuil, vectorisation, contrôle qualité) se fait sur le poste comme pour un modèle local.
La clé d'accès est rangée dans le gestionnaire d'authentification de QGIS (configuration « Basic »,
clé dans le champ mot de passe), jamais en clair dans les réglages.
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
URL_DEFAUT = ""  # adresse du serveur, à fixer quand il sera en ligne

CATALOGUE = [
    {
        "id": "abonnement_monde_v18",
        "nom": "Monde v18 (abonnement)",
        "description": "Ensemble de deux réseaux entraîné sur plusieurs pays d'Afrique, d'Europe et d'Amérique. "
                       "Calcul sur le serveur BatiScan, abonnement mensuel (30 cm/px, connexion internet requise)",
        "type": "segmenteur",
        "distant": "monde_v18",
        "licence": "abonnement",
    },
]


class ErreurAbonnement(Exception):
    pass


def url():
    return (QgsSettings().value(CLE_URL, "") or URL_DEFAUT).rstrip("/")


def definir_url(valeur):
    QgsSettings().setValue(CLE_URL, (valeur or "").strip())


def authcfg():
    return QgsSettings().value(CLE_AUTH, "") or ""


def definir_authcfg(identifiant):
    QgsSettings().setValue(CLE_AUTH, identifiant or "")


def chemin(modele):
    return PREFIXE + modele["distant"]


def est_distant(ch):
    return isinstance(ch, str) and ch.startswith(PREFIXE)


def _cle():
    ident = authcfg()
    if not ident:
        raise ErreurAbonnement("aucune clé d'abonnement n'est configurée (onglet Modèles)")
    cfg = QgsAuthMethodConfig()
    if not QgsApplication.authManager().loadAuthenticationConfig(ident, cfg, True):
        raise ErreurAbonnement("configuration d'authentification illisible (mot de passe principal de QGIS ?)")
    cle = cfg.config("password")
    if not cle:
        raise ErreurAbonnement("la configuration choisie ne contient pas de clé dans le champ mot de passe")
    return cle


MESSAGES = {
    401: "clé d'abonnement inconnue ou révoquée",
    402: "abonnement expiré ou non payé",
    403: "ce modèle n'est pas compris dans votre formule",
    429: "quota mensuel de vignettes atteint",
}


def _appel(chemin_api, corps=None, entetes=None, cle=None):
    base = url()
    if not base:
        raise ErreurAbonnement("l'adresse du serveur d'abonnement n'est pas configurée (onglet Modèles)")
    r = QNetworkRequest(QUrl(base + chemin_api))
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
        r.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/octet-stream")
        err = req.post(r, QByteArray(corps))
    rep = req.reply()
    code = rep.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    if err != QgsBlockingNetworkRequest.ErrorCode.NoError or code != 200:
        if code in MESSAGES:
            raise ErreurAbonnement(MESSAGES[code])
        raise ErreurAbonnement(f"serveur BatiScan injoignable ou en erreur ({code or req.errorMessage()})")
    return rep


def compte():
    """État de l'abonnement (formule, date de fin, vignettes utilisées ce mois)."""
    return json.loads(bytes(_appel("/v1/compte").content()))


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
        rep = _appel(f"/v1/segmenter/{self.ident}", corps, {"X-Forme": f"{h},{w}"}, self.cle)
        forme = tuple(int(v) for v in bytes(rep.rawHeader(b"X-Forme")).decode().split(","))
        p = np.frombuffer(zlib.decompress(bytes(rep.content())), np.uint8).reshape(forme)
        return p.astype(np.float32) / 255.0


def ouvrir(ch, use_gpu=True):
    """Segmenteur local ou distant selon le « chemin » du modèle."""
    return SegmenteurDistant(ch, use_gpu) if est_distant(ch) else OnnxSegmenter(ch, use_gpu)
