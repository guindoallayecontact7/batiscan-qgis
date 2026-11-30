"""Fiches des modèles : usage, résolution, scores mesurés, points faibles.

Scores : F1 à IoU 0,5 (contour juste à plus de 50 %), mesurés par la chaîne du plugin sur des zones
vérifiées à la main et jamais vues à l'entraînement : 20 zones de village (Soungola, Boulal, 640
bâtiments), 6 zones de Bamako et Kita (221 bâtiments), 3 carrés d'orthophoto de drone à Abidjan
(53 bâtiments). Mesures des 13, 14 et 17 novembre 2026.
"""

FICHES = {
    "sahel1": {
        "usage": "Villages, bourgs et villes du Sahel sur fond Google ou Bing : cases rondes, toits en tôle "
                 "et en banco, maisons accolées séparées.",
        "resolution_m": 0.3,
        "scores": "villages 0,70 ; Bamako et Kita 0,72 ; Abidjan (drone) 0,52",
        "faiblesses": "maisons serrées en rangées parfois fusionnées ; cours murées et toits en terre plats "
                      "confondus à 30 cm.",
    },
    "orthophoto": {
        "usage": "Quartiers denses de maisons en tôle, sur orthophoto de drone ou image satellite.",
        "resolution_m": 0.3,
        "scores": "Abidjan (drone) 0,60, dont maisons serrées 0,69 ; villages 0,61 ; Bamako et Kita 0,56",
        "faiblesses": "moins bon que Sahel 1 en village et en ville ; mesuré sur 53 bâtiments seulement à Abidjan.",
    },
    "deepness_ramp": {
        "usage": "Grands bâtiments isolés ; modèle de tiers distribué par Deepness.",
        "resolution_m": 0.5,
        "scores": "villages 0,45 ; Bamako et Kita 0,30",
        "faiblesses": "fusionne les maisons accolées (90 objets pour 221 bâtiments à Bamako et Kita).",
    },
    "monde_v18": {
        "usage": "Bâti hors du Sahel : entraîné sur des vignettes OpenStreetMap de plusieurs pays.",
        "resolution_m": 0.3,
        "scores": "multi-pays 0,33 (bâtiments Microsoft 0,34) ; Europe 0,28 (Microsoft 0,18), "
                  "référence OpenStreetMap incomplète",
        "faiblesses": "dans les villages du Mali, Sahel 1 reste meilleur.",
    },
    "sahel_v2": {"usage": "Archive, pour comparaison.", "resolution_m": 0.3,
                 "scores": "villages 0,54 ; Bamako et Kita 0,40", "faiblesses": "environ un objet sur trois faux."},
    "sahel_v1": {"usage": "Archive, pour comparaison.", "resolution_m": 0.3,
                 "scores": "villages 0,62 ; Bamako et Kita 0,48", "faiblesses": "peu d'exemples d'entraînement."},
    "mobilesam": {"usage": "Pointage par clic et relecture : rapide, tout terrain.", "resolution_m": None,
                  "scores": "", "faiblesses": "contour moins fidèle que SAM ViT-B."},
    "sam_vit_b": {"usage": "Pointage par clic et relecture : contours plus fidèles, plus lent.",
                  "resolution_m": None, "scores": "", "faiblesses": ""},
}


def base(ident):
    """Identifiant de fiche : sans préfixe d'édition personnelle ni d'offre en ligne."""
    for p in ("prive_", "abonnement_"):
        if ident.startswith(p):
            return ident[len(p):]
    return ident


def fiche(modele):
    return FICHES.get(base((modele or {}).get("id", "")))


def texte(modele):
    """Texte d'info-bulle : description du catalogue puis fiche."""
    lignes = [modele.get("description", "")] if modele and modele.get("description") else []
    f = fiche(modele)
    if f:
        lignes.append("Usage : " + f["usage"])
        if f["scores"]:
            lignes.append("Score F1 (IoU 0,5) : " + f["scores"] + ".")
        if f["faiblesses"]:
            lignes.append("Points faibles : " + f["faiblesses"])
    return "\n".join(x for x in lignes if x)
