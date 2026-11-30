"""Estimation de la durée d'une détection, d'après la vitesse mesurée sur ce poste.

La vitesse (secondes par vignette, lecture de l'image et construction des formes comprises) est
apprise à chaque calcul et gardée par modèle et par moteur (processeur ou carte graphique). Avant le
premier calcul d'un modèle sur ce poste, seule la quantité de travail (nombre de vignettes) est connue.
"""

from qgis.core import QgsSettings

_CLE = "batiscan/vitesse/{}_{}"
_POIDS_NOUVEAU = 0.5  # moyenne glissante : la dernière mesure compte pour moitié


def _cle(modele_id, gpu):
    return _CLE.format(modele_id, "gpu" if gpu else "cpu")


def vitesse(modele_id, gpu):
    """Secondes par vignette mesurées sur ce poste, ou None."""
    v = QgsSettings().value(_cle(modele_id, gpu), None)
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def apprendre(modele_id, gpu, duree_s, nb_vignettes):
    if nb_vignettes < 3 or duree_s <= 0:
        return
    mesure = duree_s / nb_vignettes
    ancien = vitesse(modele_id, gpu)
    QgsSettings().setValue(_cle(modele_id, gpu), mesure if ancien is None else
                           _POIDS_NOUVEAU * mesure + (1 - _POIDS_NOUVEAU) * ancien)


def texte_duree(secondes):
    if secondes < 60:
        return "moins d'une minute"
    m = round(secondes / 60)
    if m < 60:
        return f"environ {m} min"
    h, m = divmod(m, 60)
    return f"environ {h} h {m:02d}" if m else f"environ {h} h"
