"""Reprise d'un calcul interrompu : les détections brutes de chaque bloc sont écrites au fil du calcul.

Un fichier par calcul, dans le profil QGIS (batiscan/reprises), nommé d'après une empreinte de
l'image, de la zone, du modèle et des réglages : relancer exactement le même calcul relit les blocs
déjà faits au lieu de les recalculer. Le fichier est effacé quand le calcul se termine.
Seules des géométries et des scores y sont écrits ; l'adresse de l'image n'y figure qu'en empreinte.
"""

import hashlib
import json
import os
import time

from qgis.core import QgsApplication, QgsGeometry


def dossier():
    d = (os.environ.get("BATISCAN_REPRISES")
         or os.path.join(QgsApplication.qgisSettingsDirPath(), "batiscan", "reprises"))
    os.makedirs(d, exist_ok=True)
    return d


def cle(*elements):
    """Empreinte stable des éléments (textes, nombres, listes, dictionnaires)."""
    texte = json.dumps(elements, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()[:24]


class Reprise:
    def __init__(self, empreinte, titre=""):
        self.chemin = os.path.join(dossier(), f"{empreinte}.jsonl")
        self.titre = titre
        self._faits = None

    # -------------------------------------------------------------- lecture
    def _lire(self):
        if self._faits is not None:
            return self._faits
        self._faits = {}
        if not os.path.isfile(self.chemin):
            return self._faits
        with open(self.chemin, encoding="utf-8") as f:
            for ligne in f:
                try:
                    d = json.loads(ligne)
                except ValueError:
                    break  # dernière ligne coupée par l'interruption : ignorée, le bloc sera refait
                if "bloc" in d:
                    self._faits[tuple(d["bloc"])] = d["objets"]
        return self._faits

    def nb_faits(self):
        return len(self._lire())

    def objets(self, bloc):
        """Détections brutes déjà calculées pour ce bloc : [(QgsGeometry, score)] ou None si à calculer."""
        brut = self._lire().get(tuple(bloc))
        if brut is None:
            return None
        sortie = []
        for wkb, score in brut:
            g = QgsGeometry()
            g.fromWkb(bytes.fromhex(wkb))
            sortie.append((g, score))
        return sortie

    # -------------------------------------------------------------- écriture
    def ecrire(self, bloc, objets):
        faits = self._lire()
        neuf = not os.path.isfile(self.chemin)
        with open(self.chemin, "a", encoding="utf-8") as f:
            if neuf:
                entete = {"titre": self.titre, "debut": time.strftime("%Y-%m-%d %H:%M")}
                f.write(json.dumps(entete, ensure_ascii=False) + "\n")
            brut = [[bytes(g.asWkb()).hex(), round(float(s), 4)] for g, s in objets]
            f.write(json.dumps({"bloc": list(bloc), "objets": brut}) + "\n")
            f.flush()
        faits[tuple(bloc)] = brut

    def effacer(self):
        self._faits = {}
        try:
            os.remove(self.chemin)
        except OSError:
            pass


def nettoyer(jours=30):
    """Supprime les reprises abandonnées depuis plus de `jours` jours."""
    limite = time.time() - jours * 86400
    try:
        noms = os.listdir(dossier())
    except OSError:
        return 0
    n = 0
    for nom in noms:
        p = os.path.join(dossier(), nom)
        if nom.endswith(".jsonl") and os.path.getmtime(p) < limite:
            try:
                os.remove(p)
                n += 1
            except OSError:
                pass
    return n
