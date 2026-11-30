"""Murs mitoyens : deux bâtiments séparés par une fente étroite reçoivent un mur commun.

Le modèle sépare les maisons accolées par une ligne de contour : il reste entre elles une fente de
quelques dizaines de centimètres, qui n'existe pas sur le terrain. Pour chaque paire de bâtiments
dont les murs se font face à moins de TOLERANCE_M sur au moins LONGUEUR_MIN_M, la fente est partagée
à mi-distance : les deux contours suivent alors exactement la même ligne, sans chevauchement.
Les murs extérieurs ne bougent pas, et une paire qui ne se fait face que par un angle est laissée.
"""

from qgis.core import Qgis, QgsGeometry, QgsRectangle, QgsSpatialIndex

TOLERANCE_M = 1.0  # fente maximale comblée
LONGUEUR_MIN_M = 2.0  # longueur minimale de mur en vis-à-vis
_EPS_M = 0.02
_NETTOYAGE_M = 0.03


def _tampon(g, d):
    return g.buffer(d, 2, Qgis.EndCapStyle.Flat, Qgis.JoinStyle.Miter, 2.0)


def _un_morceau(g, nettoyage=0.0):
    """Géométrie valide en un seul polygone, ou None. nettoyage : ouverture (unités du SCR) qui retire
    les pointes et filets plus fins que deux fois cette valeur, laissés par les découpes ; sans elle,
    une reprojection peut rendre la géométrie invalide."""
    if g is None or g.isEmpty():
        return None
    if nettoyage > 0:
        g = _tampon(_tampon(g, -nettoyage), nettoyage)
        if g.isEmpty():
            return None
        # sommets presque confondus : une reprojection peut les croiser
        g = QgsGeometry(g)
        g.removeDuplicateNodes(nettoyage)
    if not g.isGeosValid():
        g = g.makeValid()
    if g.isMultipart():
        parts = [QgsGeometry(p) for p in g.asGeometryCollection() if p.area() > 0]
        if len(parts) != 1:
            return None
        g = parts[0]
    return g if g.type() == Qgis.GeometryType.Polygon else None


def accrocher(objets, upm, tolerance_m=TOLERANCE_M, longueur_min_m=LONGUEUR_MIN_M):
    """objets : [(géométrie, forme, score)] dans un SCR métrique à upm unités par mètre.

    Renvoie (objets, nombre de murs communs créés). L'ordre des objets est conservé."""
    geoms = [QgsGeometry(o[0]) for o in objets]
    tol, eps = tolerance_m * upm, _EPS_M * upm
    net = _NETTOYAGE_M * upm
    index = QgsSpatialIndex()
    for i, g in enumerate(geoms):
        index.addFeature(i, g.boundingBox())
    murs = 0
    modifies = set()
    for i in range(len(geoms)):
        bb = QgsRectangle(geoms[i].boundingBox())
        bb.grow(tol)
        for j in sorted(index.intersects(bb)):
            if j <= i:
                continue
            gi, gj = geoms[i], geoms[j]
            d = gi.distance(gj)
            if not (0 < d <= tol):
                continue
            r = d / 2 + eps
            union = QgsGeometry.unaryUnion([gi, gj])
            ferme = _tampon(_tampon(union, r), -r)
            entre = _tampon(gi, d + eps).intersection(_tampon(gj, d + eps))
            fente = ferme.difference(union).intersection(entre)
            # surface de la fente ≈ longueur en vis-à-vis × largeur : un simple angle ne suffit pas
            if fente.isEmpty() or fente.area() < 0.8 * longueur_min_m * upm * d:
                continue
            # un troisième bâtiment logé dans la fente n'est jamais recouvert
            autres = [geoms[k] for k in index.intersects(fente.boundingBox()) if k not in (i, j)
                      and geoms[k].intersects(fente)]
            if autres:
                fente = fente.difference(QgsGeometry.unaryUnion(autres))
            ni = _un_morceau(gi.combine(fente.intersection(_tampon(gi, r))), net)
            if ni is None:
                continue
            nj = _un_morceau(gj.combine(fente.difference(ni)))
            if nj is None:
                continue
            nj = _un_morceau(nj.difference(ni), net)  # aucun recouvrement, même infime
            if nj is None:
                continue
            geoms[i], geoms[j] = ni, nj
            modifies.update((i, j))
            murs += 1
    # dernier passage : le nettoyage d'un objet repris par une paire suivante peut mordre de quelques
    # millimètres sur un voisin ; chaque objet modifié cède alors la place aux objets qui le précèdent
    for k in sorted(modifies):
        bb = geoms[k].boundingBox()
        avant = [geoms[m] for m in index.intersects(bb) if m < k and geoms[m].intersects(geoms[k])
                 and geoms[m].intersection(geoms[k]).area() > 0]
        if avant:
            g = _un_morceau(geoms[k].difference(QgsGeometry.unaryUnion(avant)))
            if g is not None:
                geoms[k] = g
    return [(g,) + tuple(o[1:]) for g, o in zip(geoms, objets)], murs
