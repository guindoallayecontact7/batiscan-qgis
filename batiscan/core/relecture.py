"""Relecture d'une couche de bâtiments : accepter, ajouter, corriger, fusionner, supprimer.

Toutes les modifications passent par le tampon d'édition de la couche, une commande par geste :
Ctrl+Z et Ctrl+Y de QGIS les annulent et les rétablissent, et rien n'est écrit tant que
l'utilisateur n'a pas enregistré. Le champ « relecture » garde ce qui a été fait à chaque objet.
"""

from datetime import date

import numpy as np
from qgis.core import (
    Qgis,
    QgsFeature,
    QgsFeatureRequest,
    QgsField,
    QgsGeometry,
    QgsPointXY,
    QgsRectangle,
    QgsUnitTypes,
)
from qgis.PyQt.QtCore import QMetaType

from .point_prompt import Criteres, nettoyer, plausible
from .tasks import _mesureur, champs_emprises, completer
from .vectorize import mask_to_geometries, regularize

CHAMP = "relecture"
ACCEPTE, AJOUTE, CORRIGE, FUSIONNE = "accepte", "ajoute", "corrige", "fusionne"
LIBELLES = {"": "à relire", ACCEPTE: "accepté", AJOUTE: "ajouté", CORRIGE: "corrigé", FUSIONNE: "fusionné"}
ECART_FUSION_M = 0.6  # m : interstice comblé quand deux objets sont fusionnés


def unites_par_metre(crs):
    """Unités du SCR pour un mètre (approximation à l'équateur pour un SCR géographique)."""
    if crs.isGeographic():
        return 1.0 / 111320.0
    return QgsUnitTypes.fromUnitToUnitFactor(Qgis.DistanceUnit.Meters, crs.mapUnits())


class Relecture:
    """Session de relecture sur une couche de polygones (mémoire, GeoPackage, Shapefile…)."""

    def __init__(self, couche):
        self.couche = couche
        self.upm = unites_par_metre(couche.crs())
        self.da = _mesureur(couche.crs())
        noms = set(couche.fields().names())
        self._complete = all(n in noms for n in champs_emprises().names())
        self.supprimes = []  # objets supprimés et enregistrés : faux positifs, utiles pour réentraîner

    # ------------------------------------------------------------ session
    def demarrer(self):
        """Ajoute le champ de relecture si besoin et ouvre la couche en édition."""
        c = self.couche
        if c.fields().indexOf(CHAMP) < 0:
            if not c.isEditable():
                c.dataProvider().addAttributes([QgsField(CHAMP, QMetaType.Type.QString)])
                c.updateFields()
            else:
                c.addAttribute(QgsField(CHAMP, QMetaType.Type.QString))
        if not c.isEditable():
            c.startEditing()
        return c.isEditable()

    def enregistrer(self):
        """Écrit les modifications ; renvoie (ok, erreurs)."""
        c = self.couche
        if not c.isEditable():
            return True, []
        buf = c.editBuffer()
        ids = list(buf.deletedFeatureIds()) if buf is not None else []
        perdus = []
        if ids:
            req = QgsFeatureRequest().setFilterFids(ids).setNoAttributes()
            perdus = [QgsGeometry(f.geometry()) for f in c.dataProvider().getFeatures(req) if f.hasGeometry()]
        ok = c.commitChanges()
        if ok:
            self.supprimes.extend(perdus)
        return ok, list(c.commitErrors())

    def abandonner(self):
        if self.couche.isEditable():
            self.couche.rollBack()

    def _commande(self, texte, action):
        c = self.couche
        if not c.isEditable():
            self.demarrer()
        c.beginEditCommand("BatiScan : " + texte)
        try:
            r = action()
        except Exception:
            c.destroyEditCommand()
            raise
        c.endEditCommand()
        c.triggerRepaint()
        return r

    # ------------------------------------------------------------ gestes
    def _statut(self, fid, statut):
        i = self.couche.fields().indexOf(CHAMP)
        if i >= 0:
            self.couche.changeAttributeValue(fid, i, statut)

    def _mettre(self, f, nom, valeur):
        if f.fields().indexOf(nom) >= 0:
            f[nom] = valeur

    def _completer(self, f, statut):
        g = f.geometry()
        self._mettre(f, "surface_m2", round(self.da.measureArea(g), 1))
        if self._complete:
            completer(f, self.da)
        self._mettre(f, CHAMP, statut)
        return f

    def _voisins(self, geom, sauf=()):
        req = QgsFeatureRequest().setFilterRect(geom.boundingBox()).setNoAttributes()
        return [f for f in self.couche.getFeatures(req)
                if f.id() not in sauf and f.hasGeometry() and f.geometry().intersects(geom)]

    def _sans_chevauchement(self, geom, sauf=()):
        """Retire de geom la part déjà couverte par les objets voisins (règle : pas de superposition)."""
        for f in self._voisins(geom, sauf):
            geom = geom.difference(f.geometry())
        if geom.isMultipart():  # garder la plus grande partie
            parts = [QgsGeometry(p) for p in geom.asGeometryCollection()]
            geom = max(parts, key=lambda p: p.area()) if parts else geom
        return geom

    def ajouter(self, geom, score=None, forme="libre", source=None, aire_min_m2=2.0):
        """Ajoute un bâtiment (id temporaire négatif) ; None s'il ne reste rien hors des voisins."""
        geom = self._sans_chevauchement(QgsGeometry(geom))
        if geom.isEmpty() or self.da.measureArea(geom) < aire_min_m2:
            return None

        def action():
            f = QgsFeature(self.couche.fields())
            f.setGeometry(geom)
            for nom, val in (("nb_points", 0), ("methode", "relecture"), ("fiabilite", "haute"),
                             ("score", None if score is None else round(float(score), 3)), ("forme", forme),
                             ("source", source), ("date", date.today().isoformat())):
                self._mettre(f, nom, val)
            self._completer(f, AJOUTE)
            # la couche donne à f un identifiant temporaire (négatif) jusqu'à l'enregistrement
            return f.id() if self.couche.addFeature(f) else None

        return self._commande("ajouter un bâtiment", action)

    def remplacer(self, fid, geom, forme=None):
        """Nouveau contour pour un objet existant (correction)."""
        geom = self._sans_chevauchement(QgsGeometry(geom), sauf={fid})
        if geom.isEmpty():
            return False

        def action():
            self.couche.changeGeometry(fid, geom)
            f = self.couche.getFeature(fid)
            if forme:
                self._mettre(f, "forme", forme)
            self._completer(f, CORRIGE)
            self.couche.updateFeature(f)
            return True

        return self._commande("corriger un contour", action)

    def supprimer(self, fids):
        fids = list(fids)
        if not fids:
            return 0
        return self._commande(f"supprimer {len(fids)} objet(s)",
                              lambda: len(fids) if self.couche.deleteFeatures(fids) else 0)

    def accepter(self, fids):
        fids = list(fids)

        def action():
            for fid in fids:
                self._statut(fid, ACCEPTE)
            return len(fids)

        return self._commande(f"accepter {len(fids)} objet(s)", action) if fids else 0

    def fusionner(self, fids):
        """Réunit plusieurs objets en un seul (interstices de moins de ECART_FUSION_M comblés)."""
        fids = list(fids)
        if len(fids) < 2:
            return None
        geoms = [self.couche.getFeature(fid).geometry() for fid in fids]
        d = ECART_FUSION_M / 2 * self.upm
        union = QgsGeometry.unaryUnion([g.buffer(d, 4) for g in geoms]).buffer(-d, 4)
        if union.isMultipart():
            return None  # objets trop éloignés : ce ne sont pas deux parties d'un même toit
        garde, autres = fids[0], fids[1:]

        def action():
            self.couche.deleteFeatures(autres)
            self.couche.changeGeometry(garde, union)
            f = self.couche.getFeature(garde)
            self._mettre(f, "forme", "libre")
            self._completer(f, FUSIONNE)
            self.couche.updateFeature(f)
            return garde

        return self._commande(f"fusionner {len(fids)} objets", action)

    # ------------------------------------------------------------ navigation
    def a_relire(self):
        """Identifiants des objets « à vérifier » pas encore traités, d'ouest en est puis du nord au sud."""
        i_rel = self.couche.fields().indexOf(CHAMP)
        i_fia = self.couche.fields().indexOf("fiabilite")
        out = []
        for f in self.couche.getFeatures():
            if i_fia >= 0 and f[i_fia] != "a_verifier":
                continue
            if i_rel >= 0 and f[i_rel] not in (None, ""):
                continue
            if f.hasGeometry():
                c = f.geometry().centroid().asPoint()
                out.append((round(-c.y() / (50 * self.upm)), c.x(), f.id()))
        return [fid for *_, fid in sorted(out)]

    def bilan(self):
        """Comptes par statut de relecture, plus les objets « à vérifier » restants."""
        i_rel = self.couche.fields().indexOf(CHAMP)
        comptes = {k: 0 for k in LIBELLES}
        total = 0
        for f in self.couche.getFeatures(QgsFeatureRequest().setNoAttributes() if i_rel < 0 else QgsFeatureRequest()):
            total += 1
            v = (f[i_rel] if i_rel >= 0 else "") or ""
            comptes[v if v in comptes else ""] += 1
        comptes["total"] = total
        comptes["a_verifier_restants"] = len(self.a_relire())
        return comptes


class ContourInteractif:
    """Contour SAM construit clic après clic : points positifs, points négatifs, masque précédent.

    La vignette (fenêtre d'image encodée par SAM) est gardée tant que les clics tombent dans
    sa partie centrale, ce qui rend les clics suivants instantanés.
    """

    def __init__(self, source, sam, resolution, vignette_px=192, aire_min=2.0, aire_max=2000.0):
        self.source, self.sam = source, sam
        self.res, self.T = resolution, vignette_px
        self.crit = Criteres(resolution, aire_min, aire_max, rayon_recherche_m=1.5)
        self._vignette = None  # (cœur, geo)
        self.effacer()

    def effacer(self):
        self.positifs, self.negatifs, self.logits = [], [], None

    def _encoder(self, pt):
        if self._vignette is None or not self._vignette[0].contains(pt):
            img, geo = self.source.read_window(pt, self.T, self.res)
            self.sam.set_image(img)
            x0, y0, sx, sy = geo
            q = self.T / 4 * sx
            coeur = QgsRectangle(x0 + q, y0 - self.T * sy + q, x0 + self.T * sx - q, y0 - q)
            self._vignette = (coeur, geo)
            self.logits = None
            return True
        return False

    def _px(self, pt):
        x0, y0, sx, sy = self._vignette[1]
        return ((pt.x() - x0) / sx, (y0 - pt.y()) / sy)

    def cliquer(self, pt, positif=True):
        """Ajoute un point (SCR de l'image) et renvoie (géométrie, forme, score) ou None.

        Un nouveau point positif hors de la vignette en cours recommence un contour."""
        if self._encoder(pt) and self.positifs:
            # la vignette a changé : les anciens points ne sont plus dans le même repère
            self.effacer()
        (self.positifs if positif else self.negatifs).append(QgsPointXY(pt))
        if not self.positifs:
            return None
        pts = [self._px(p) for p in self.positifs] + [self._px(p) for p in self.negatifs]
        labs = [1] * len(self.positifs) + [0] * len(self.negatifs)
        m, score = self.sam.predict(pts, labs, mask_input=self.logits)[0]
        self.logits = getattr(self.sam, "logits", None)
        pc, pr = pts[0]
        clean = nettoyer(m, pc, pr, self.crit.dist_max)
        if clean is None or not np.any(clean[0]):
            return None
        # au premier clic, un masque implausible (tout le fond, confettis) est refusé ; une fois que
        # l'utilisateur corrige avec des clics négatifs, on lui montre ce que SAM propose
        if not plausible(clean, self.crit) and not self.negatifs and len(self.positifs) == 1:
            return None
        geoms = mask_to_geometries(clean[0], self._vignette[1])
        if not geoms:
            return None
        ptg = QgsGeometry.fromPointXY(self.positifs[0])
        geom = min(geoms, key=lambda g: g.distance(ptg))
        geom, forme = regularize(geom, "auto", tolerance=self._vignette[1][2])
        return geom, forme, score
