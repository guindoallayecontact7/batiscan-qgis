"""Consignes en français : une phrase devient une action BatiScan sur une couche de bâtiments.

Interprétation par règles, hors ligne et sans modèle de langue : des mots-clés donnent l'action
(compter, sélectionner, accepter, supprimer, classer, détecter, annuler, zoomer) et des tournures
donnent les conditions (surface, classe de taille, fiabilité, relecture, forme, mitoyenneté, densité,
luminosité du toit, score) et la portée (toute la couche, la vue, la sélection). L'interprétation est
toujours montrée avant d'agir ; une phrase non comprise est signalée, jamais devinée.

Exemples :
    « combien de bâtiments de plus de 100 m² à l'écran ? »
    « sélectionne les objets à vérifier de moins de 15 m² »
    « supprime les objets à vérifier de moins de 8 m² »
    « accepte les bâtiments fiables de plus de 40 m² »
    « montre les cases rondes »   « zoome sur le plus grand bâtiment »
"""

import re
import unicodedata
from dataclasses import dataclass, field

ACTIONS = {
    "annuler": ("annule", "defais", "reviens en arriere"),
    "compter": ("combien", "compte", "nombre de", "total", "surface totale", "statistique", "bilan"),
    "supprimer": ("supprime", "efface", "retire", "enleve", "elimine"),
    "accepter": ("accepte", "valide", "confirme"),
    "classer": ("classe ", "classe les", "classifie", "categorise"),
    "detecter": ("detecte", "lance la detection", "lance une detection"),
    "zoomer": ("zoome", "va sur", "centre sur"),
    "selectionner": ("selectionne", "montre", "affiche", "garde", "filtre", "quels", "liste", "trouve", "cherche"),
}
# l'ordre compte : « supprime » passe avant « montre », « compte » avant « sélectionne »
ORDRE = ("annuler", "classer", "detecter", "compter", "supprimer", "accepter", "zoomer", "selectionner")

LIBELLES = {"compter": "compter", "selectionner": "sélectionner", "accepter": "accepter",
            "supprimer": "supprimer", "classer": "classer", "detecter": "détecter", "annuler": "annuler",
            "zoomer": "zoomer sur"}

TAILLES = (("tres grands", "tres_grand"), ("tres grand", "tres_grand"), ("exceptionnels", "exceptionnel"),
           ("exceptionnel", "exceptionnel"), ("petits", "petit"), ("petit", "petit"), ("moyens", "moyen"),
           ("grands", "grand"), ("grand", "grand"))
SEUILS_TAILLE = {"petit": (None, 20), "moyen": (20, 60), "grand": (60, 150), "tres_grand": (150, 400),
                 "exceptionnel": (400, None)}

_NB = r"(\d+(?:\.\d+)?)"
_PLUS = r"(?:plus de|au moins|superieure? a|superieurs? a|>=|>|minimum|depassant|au dela de)"
_MOINS = r"(?:moins de|au plus|inferieure? a|inferieurs? a|<=|<|maximum|sous)"


@dataclass
class Condition:
    champ: str
    operateur: str  # =, !=, >, >=, <, <=, in, vide, plein, quantile>=, quantile<=
    valeur: object = None
    texte: str = ""


@dataclass
class Interpretation:
    action: str = ""
    conditions: list = field(default_factory=list)
    portee: str = "couche"  # couche, vue, selection
    ordre: str = ""  # zoomer : « plus_grand » ou « plus_petit »
    texte: str = ""
    erreurs: list = field(default_factory=list)

    @property
    def comprise(self):
        return bool(self.action) and not self.erreurs

    def description(self):
        if not self.action:
            return "consigne non comprise"
        quoi = "le plus grand bâtiment" if self.ordre == "plus_grand" else (
            "le plus petit bâtiment" if self.ordre == "plus_petit" else "les bâtiments")
        morceaux = [LIBELLES[self.action]]
        if self.action not in ("annuler", "classer", "detecter"):
            morceaux.append(quoi)
            if self.conditions:
                morceaux.append(" et ".join(c.texte for c in self.conditions))
        morceaux.append({"vue": "visibles à l'écran", "selection": "de la sélection", "couche": ""}[self.portee]
                        if self.action != "detecter" else ("dans la vue" if self.portee != "selection" else ""))
        return " ".join(m for m in morceaux if m)


def normaliser(texte):
    t = unicodedata.normalize("NFKD", texte.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.replace("’", "'").replace(" ", " ")
    t = re.sub(r"(\d),(\d)", r"\1.\2", t)
    t = re.sub(r"(\d)\s+(\d{3})\b", r"\1\2", t)  # 1 000 -> 1000
    t = re.sub(r"\bm\s*(?:2|carres?)\b|metres? carres?|m²", "m2", t)
    t = re.sub(r"\s+", " ", t).strip(" ?!.")
    return t


def _action(t):
    for nom in ORDRE:
        for mot in ACTIONS[nom]:
            if re.search(r"(?<![a-z])" + re.escape(mot), t):
                return nom
    return ""


def _surface(t, out):
    m = re.search(r"entre " + _NB + r" (?:m2 )?et " + _NB + r" ?m2", t)
    if m:
        a, b = sorted((float(m.group(1)), float(m.group(2))))
        out += [Condition("surface_m2", ">=", a, f"de {_fr(a)} à {_fr(b)} m²"), Condition("surface_m2", "<=", b, "")]
        return
    for motif, op, mot in ((_PLUS, ">", "plus de"), (_MOINS, "<", "moins de")):
        for m in re.finditer(motif + r" " + _NB + r" ?m2", t):
            v = float(m.group(1))
            out.append(Condition("surface_m2", op, v, f"de {mot} {_fr(v)} m²"))


def _fr(v):
    return (f"{v:.0f}" if float(v).is_integer() else f"{v}").replace(".", ",")


def _nombre_apres(t, mots, out, champ, unite, libelle):
    for motif, op, mot in ((_PLUS, ">", "plus de"), (_MOINS, "<", "moins de")):
        m = re.search(r"(?:" + mots + r")[a-z ]{0,20}?" + motif + r" " + _NB, t)
        if m:
            v = float(m.group(1))
            out.append(Condition(champ, op, v, f"{libelle} {mot} {_fr(v)}{unite}"))


def interpreter(texte):
    """Phrase -> Interpretation. Ne lit aucune couche : les champs manquants sont vérifiés à l'exécution."""
    t = normaliser(texte)
    it = Interpretation(texte=texte)
    if not t:
        it.erreurs.append("consigne vide")
        return it
    it.action = _action(t)
    c = it.conditions
    _surface(t, c)
    if not any(x.champ == "surface_m2" for x in c):
        for mot, cle in TAILLES:
            if re.search(r"\b" + mot + r"\b", t) and not re.search(r"plus (?:grand|petit)", t):
                c.append(Condition("classe_taille", "=", cle, f"de taille « {cle.replace('_', ' ')} »"))
                break
    if re.search(r"a verifier|douteu|incertain|a controler", t):
        c.append(Condition("fiabilite", "=", "a_verifier", "à vérifier"))
    elif re.search(r"\bfiables?\b|fiabilite haute", t):  # pas « sûrs » : « zoome sur » le déclencherait
        c.append(Condition("fiabilite", "=", "haute", "fiables"))
    if re.search(r"non relus?|pas (?:encore )?relus?|a relire|non traites?", t):
        c.append(Condition("relecture", "vide", None, "non relus"))
    else:
        for mot, val, lib in (("ajoutes", "ajoute", "ajoutés"), ("corriges", "corrige", "corrigés"),
                              ("acceptes", "accepte", "acceptés"), ("fusionnes", "fusionne", "fusionnés")):
            if re.search(r"\b" + mot[:-1] + r"s?\b", t) and it.action not in ("accepter",):
                c.append(Condition("relecture", "=", val, lib))
        if re.search(r"\brelus\b|\bdeja relus?\b", t):
            c.append(Condition("relecture", "plein", None, "relus"))
    if re.search(r"ronde?s?\b|circulaires?|cases? rondes?", t):
        c.append(Condition("forme", "=", "cercle", "ronds"))
    elif re.search(r"rectangulaires?|rectangles?", t):
        c.append(Condition("forme", "=", "rectangle", "rectangulaires"))
    elif re.search(r"irreguliers?|biscornus?", t):
        c.append(Condition("forme", "in", ("libre", "angles_droits"), "de forme irrégulière"))
    if re.search(r"mitoyens?|accoles?|colles?|jointifs?", t):
        c.append(Condition("nb_mitoyens", ">=", 1, "mitoyens"))
    elif re.search(r"\bisoles?\b|seuls?\b", t):
        c.append(Condition("nb_mitoyens", "=", 0, "isolés"))
    _nombre_apres(t, "densite", c, "densite_ha", " bâtiments/ha", "densité de")
    _nombre_apres(t, "score|confiance", c, "score", "", "score de")
    _nombre_apres(t, "luminosite", c, "luminosite_toit", "", "luminosité de")
    if not any(x.champ == "luminosite_toit" for x in c):
        if re.search(r"toits? clairs?|plus clairs?|\bclairs\b", t):
            c.append(Condition("luminosite_toit", "quantile>=", 2 / 3, "aux toits clairs (tiers le plus clair)"))
        elif re.search(r"toits? sombres?|plus sombres?|\bsombres\b|fonces?", t):
            c.append(Condition("luminosite_toit", "quantile<=", 1 / 3, "aux toits sombres (tiers le plus sombre)"))
    if re.search(r"a l'ecran|a lecran|visibles?|dans la vue|sur la carte|ici\b", t):
        it.portee = "vue"
    elif re.search(r"(?:de|dans) la selection|selectionnes\b", t) and it.action != "selectionner":
        it.portee = "selection"
    if re.search(r"le plus grand|la plus grande", t):
        it.ordre = "plus_grand"
        it.action = it.action if it.action in ("selectionner", "zoomer") else "zoomer"
    elif re.search(r"le plus petit|la plus petite", t):
        it.ordre = "plus_petit"
        it.action = it.action if it.action in ("selectionner", "zoomer") else "zoomer"
    if not it.action:
        it.action = "selectionner" if c else ""
    if not it.action:
        it.erreurs.append("action non reconnue")
    if it.action in ("supprimer", "accepter") and not c and it.portee == "couche":
        it.erreurs.append(f"pour {LIBELLES[it.action]} tous les objets d'un coup, précisez une condition "
                          "(par exemple « à vérifier de moins de 10 m² ») ou travaillez sur la sélection")
    return it


# ------------------------------------------------------------------------------------- exécution
def _quote(v):
    return "'" + str(v).replace("'", "''") + "'"


def expression(interp, champs, quantiles=None):
    """Expression QGIS des conditions, ou (None, champs manquants).

    champs : noms des champs de la couche ; quantiles : {(champ, q): valeur} pour les conditions relatives.
    Sans champ surface_m2, la surface est calculée ($area, en unités du SCR au carré)."""
    morceaux, manquants = [], []
    for c in interp.conditions:
        nom = c.champ
        if nom not in champs:
            if nom == "surface_m2":
                ref = "$area"
            elif nom == "classe_taille":
                bas, haut = SEUILS_TAILLE[c.valeur]
                cond = [f'"surface_m2" >= {bas}' if bas else "", f'"surface_m2" < {haut}' if haut else ""]
                if "surface_m2" in champs:
                    morceaux.append(" AND ".join(x for x in cond if x))
                else:
                    manquants.append(nom)
                continue
            elif nom == "relecture" and c.operateur == "vide":
                continue  # couche jamais relue : tout est à relire
            else:
                manquants.append(nom)
                continue
        else:
            ref = f'"{nom}"'
        op, v = c.operateur, c.valeur
        if op == "vide":
            morceaux.append(f"({ref} IS NULL OR {ref} = '')")
        elif op == "plein":
            morceaux.append(f"({ref} IS NOT NULL AND {ref} <> '')")
        elif op == "in":
            morceaux.append(f"{ref} IN ({', '.join(_quote(x) for x in v)})")
        elif op.startswith("quantile"):
            seuil = (quantiles or {}).get((nom, v))
            if seuil is None:
                manquants.append(nom)
                continue
            morceaux.append(f"{ref} {op[len('quantile'):]} {seuil}")
        else:
            morceaux.append(f"{ref} {op} {_quote(v) if isinstance(v, str) else v}")
    if manquants:
        return None, sorted(set(manquants))
    return " AND ".join(f"({m})" for m in morceaux) or "TRUE", []


def quantiles(couche, interp):
    """Seuils des conditions relatives (toits clairs ou sombres) calculés sur la couche."""
    out = {}
    for c in interp.conditions:
        if c.operateur.startswith("quantile") and c.champ in couche.fields().names():
            i = couche.fields().indexOf(c.champ)
            vals = sorted(v for v in (f[i] for f in couche.getFeatures()) if v not in (None, ""))
            if vals:
                out[(c.champ, c.valeur)] = round(vals[min(len(vals) - 1, int(len(vals) * c.valeur))], 3)
    return out


def objets(couche, interp, emprise=None):
    """Identifiants des objets visés : (liste, champs manquants). emprise : rectangle dans le SCR de la couche
    (portée « vue »). Avec ordre « plus_grand » ou « plus_petit », un seul objet."""
    from qgis.core import QgsFeatureRequest
    expr, manquants = expression(interp, couche.fields().names(), quantiles(couche, interp))
    if manquants:
        return None, manquants
    req = QgsFeatureRequest().setFilterExpression(expr)
    if emprise is not None and interp.portee == "vue":
        req.setFilterRect(emprise)
    feats = list(couche.getFeatures(req))
    if interp.portee == "selection":
        sel = set(couche.selectedFeatureIds())
        feats = [f for f in feats if f.id() in sel]
    if interp.ordre and feats:
        i = couche.fields().indexOf("surface_m2")

        def aire(f):
            v = f[i] if i >= 0 else None
            return v if v not in (None, "") else (f.geometry().area() if f.hasGeometry() else 0)

        choix = max(feats, key=aire) if interp.ordre == "plus_grand" else min(feats, key=aire)
        feats = [choix]
    return [f.id() for f in feats], []


def bilan(couche, ids):
    """Texte de comptage : nombre, surface totale et moyenne, répartition par fiabilité et par taille."""
    from qgis.core import QgsFeatureRequest
    if not ids:
        return "0 bâtiment."
    champs = couche.fields().names()
    surf, fia, tail = [], {}, {}
    for f in couche.getFeatures(QgsFeatureRequest().setFilterFids(ids)):
        s = f["surface_m2"] if "surface_m2" in champs else None
        surf.append(s if s not in (None, "") else 0.0)
        if "fiabilite" in champs:
            fia[f["fiabilite"] or "?"] = fia.get(f["fiabilite"] or "?", 0) + 1
        if "classe_taille" in champs:
            tail[f["classe_taille"] or "?"] = tail.get(f["classe_taille"] or "?", 0) + 1
    n = len(ids)
    lignes = [f"{n} bâtiment{'s' if n > 1 else ''}"]
    if "surface_m2" in champs:
        tot = sum(surf)
        lignes[0] += f", {_fr(round(tot))} m² au total, {_fr(round(tot / n, 1))} m² en moyenne"
    if fia:
        lignes.append("fiabilité : " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(fia.items())))
    if tail:
        lignes.append("taille : " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(tail.items())))
    return " ; ".join(lignes) + "."
