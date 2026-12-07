"""Conseils avant et après une détection : adéquation image et modèle, taille de zone, durée, résultat.

Chaque conseil est un couple (niveau, texte) ; niveau vaut « info » ou « attention ». Les repères
chiffrés viennent des mesures de BatiScan (résolution du modèle, part d'objets à vérifier sur les
60 villages du Mali traités avec Sahel 1).
"""

import math

from qgis.core import Qgis, QgsUnitTypes

FONDS_EN_LIGNE = ("wms", "wcs", "arcgismapserver", "xyzvectortiles")
PART_A_VERIFIER_REFERENCE = 0.26  # 29 571 objets sur 112 940, 60 villages du Mali, Sahel 1
GROSSIER = 1.5  # image plus grossière que 1,5 fois la résolution du modèle : petits toits manqués
DRONE_M = 0.10  # en dessous : orthophoto de drone


def resolution_native_m(couche):
    """Taille de pixel de l'image en mètres, ou None pour un fond en ligne ou un SCR inconnu."""
    if couche is None or couche.providerType() in FONDS_EN_LIGNE:
        return None
    upp = couche.rasterUnitsPerPixelX()
    crs = couche.crs()
    if not upp or not crs.isValid():
        return None
    if crs.isGeographic():
        lat = couche.extent().center().y()
        return upp * 111320.0 * math.cos(math.radians(lat))
    return upp * QgsUnitTypes.fromUnitToUnitFactor(crs.mapUnits(), Qgis.DistanceUnit.Meters)


def modele_conseille(couche, modele, modeles_installes=()):
    """Identifiant d'un modèle installé mieux adapté à l'image que le modèle choisi, ou None.

    Seule règle mesurée : orthophoto de drone avec Sahel 1 → modèle Orthophoto (maisons serrées d'Abidjan :
    F1 0,69 contre 0,41). Elle ne vaut que pour un quartier dense ; en village, Sahel 1 reste meilleur."""
    nat = resolution_native_m(couche)
    if nat is None or nat >= DRONE_M or not modele or modele.get("id") not in ("sahel1", "prive_sahel1"):
        return None
    return next((m for m in ("prive_orthophoto", "orthophoto") if m in modeles_installes), None)


def avant(couche, modele, resolution_modele_m=None, km2=None, vignettes=None, secondes=None,
          modeles_installes=()):
    """Conseils avant le lancement. modele : entrée du catalogue (dict)."""
    out = []
    if couche is None:
        return out
    nat = resolution_native_m(couche)
    res_m = resolution_modele_m or 0.3
    if nat is None:
        out.append(("info", "Fond en ligne : la netteté dépend du niveau de zoom servi par le fournisseur ; "
                            "les tuiles noires sont relues avant de compter."))
    elif nat > GROSSIER * res_m:
        out.append(("attention", f"Image à {nat:.2f} m par pixel, plus grossière que les {res_m:.2f} m du modèle : "
                                 "les petits toits risquent d'être manqués."))
    elif nat < DRONE_M and modele and modele.get("id") in ("sahel1", "prive_sahel1") and any(
            m in modeles_installes for m in ("orthophoto", "prive_orthophoto")):
        out.append(("info", "Orthophoto de drone : en quartier dense de maisons en tôle, le modèle « Orthophoto » "
                            "sépare mieux les toits serrés ; Sahel 1 reste meilleur en village."))
    if modele and modele.get("distant"):
        out.append(("info", "Modèle en ligne : la zone est décomptée en vignettes ; "
                            "le crédit est vérifié au lancement."))
    if vignettes:
        duree = f", {_duree(secondes)}" if secondes else " ; durée connue après un premier calcul sur ce poste"
        taille = f"Zone de {km2:.2f} km²" if km2 is not None else "Zone"
        out.append(("attention" if secondes and secondes > 1800 else "info",
                    f"{taille} : {vignettes} vignettes à calculer{duree}."))
    return out


def apres(nb, nb_a_verifier):
    """Conseils après le calcul, d'après le nombre d'objets et la part à vérifier."""
    if nb == 0:
        return [("attention", "Aucun bâtiment trouvé : vérifiez que la zone recouvre bien l'image, que l'image "
                              "s'affiche à cet endroit et que le modèle convient à ce type d'image.")]
    part = nb_a_verifier / nb
    if part > 0.4:
        return [("attention", f"{part:.0%} des objets sont à vérifier, contre environ "
                              f"{PART_A_VERIFIER_REFERENCE:.0%} sur les 60 villages du Mali : l'image ou le modèle "
                              "convient peut-être mal à cette zone. Relisez-les dans l'onglet Relire ou essayez "
                              "un autre modèle.")]
    return [("info", f"{nb_a_verifier} objets sur {nb} à vérifier ({part:.0%}) : l'onglet Relire les "
                     "présente un par un (touche N).")]


def _duree(s):
    from .estimation import texte_duree
    return texte_duree(s)


def html(conseils):
    if not conseils:
        return ""
    lignes = []
    for niveau, texte in conseils:
        couleur = "#b35806" if niveau == "attention" else "#2c7bb6"
        lignes.append(f"<span style='color:{couleur}'>●</span> {texte}")
    return "<br>".join(lignes)
