"""Outil carte de relecture : sélectionner, ajouter, corriger, fusionner, supprimer, accepter.

Gestes :
- clic sur un objet : le sélectionne (Ctrl + clic : ajoute à la sélection) ;
- clic sur un vide : SAM détoure le toit et l'ajoute ;
- Maj + clic : point négatif, corrige le contour de l'objet en cours (zone à exclure) ;
- Ctrl + Maj + clic : point positif supplémentaire, étend le contour en cours ;
- clic droit ou Échap : vide la sélection ;
- Suppr : supprime ; A : accepte ; F : fusionne ; N : objet suivant à vérifier ;
- Ctrl + Z / Ctrl + Y : annule / rétablit (tampon d'édition de la couche).
"""

from qgis.core import Qgis, QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsProject, QgsRectangle
from qgis.gui import QgsMapTool, QgsRubberBand
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QApplication

TOLERANCE_PX = 3


class OutilRelecture(QgsMapTool):
    def __init__(self, iface, session, contour, apres):
        """session : core.relecture.Relecture ; contour : ContourInteractif ou None (sans SAM) ;
        apres(texte) : rappelé après chaque geste (bilan, message)."""
        super().__init__(iface.mapCanvas())
        self.iface, self.session, self.contour, self.apres = iface, session, contour, apres
        self.couche = session.couche
        self.encours = None  # identifiant de l'objet dont on corrige le contour
        self.bande = QgsRubberBand(iface.mapCanvas(), Qgis.GeometryType.Polygon)
        self.bande.setStrokeColor(QColor(0, 200, 255))
        self.bande.setFillColor(QColor(0, 200, 255, 40))
        self.bande.setWidth(2)
        self.setCursor(Qt.CursorShape.CrossCursor)

    # ---------------------------------------------------------------- repères
    def _vers(self, crs):
        return QgsCoordinateTransform(self.canvas().mapSettings().destinationCrs(), crs, QgsProject.instance())

    def _objet_sous(self, pt_carte):
        tol = TOLERANCE_PX * self.canvas().mapUnitsPerPixel()
        r = QgsRectangle(pt_carte.x() - tol, pt_carte.y() - tol, pt_carte.x() + tol, pt_carte.y() + tol)
        r = self._vers(self.couche.crs()).transformBoundingBox(r)
        p = QgsGeometry.fromPointXY(self._vers(self.couche.crs()).transform(pt_carte))
        req = QgsFeatureRequest().setFilterRect(r).setNoAttributes()
        touches = [f for f in self.couche.getFeatures(req) if f.hasGeometry() and f.geometry().distance(p) <= r.width()]
        return min(touches, key=lambda f: f.geometry().distance(p)).id() if touches else None

    def _montrer(self):
        self.bande.reset(Qgis.GeometryType.Polygon)
        if self.encours is not None:
            f = self.couche.getFeature(self.encours)
            if f.hasGeometry():
                self.bande.setToGeometry(f.geometry(), self.couche)

    def _image_vers_couche(self, geom):
        g = QgsGeometry(geom)
        g.transform(QgsCoordinateTransform(self.contour.source.crs, self.couche.crs(), QgsProject.instance()))
        return g

    # ---------------------------------------------------------------- souris
    def canvasReleaseEvent(self, e):
        try:
            self._clic(e)
        except Exception as exc:  # l'outil ne doit jamais faire planter QGIS
            self.iface.messageBar().pushMessage("BatiScan", str(exc), Qgis.MessageLevel.Critical, 6)
        finally:
            QApplication.restoreOverrideCursor()

    def _clic(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.vider()
            return
        mods = e.modifiers()
        maj = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        pt = self.toMapCoordinates(e.pos())
        if maj:  # point négatif (Maj) ou positif supplémentaire (Ctrl + Maj) sur l'objet en cours
            self._corriger(pt, positif=ctrl)
            return
        fid = self._objet_sous(pt)
        if fid is not None:
            if ctrl:
                self.couche.select(fid)
            else:
                self.couche.removeSelection()
                self.couche.select(fid)
                if self.contour:
                    self.contour.effacer()
                self.encours = fid
            self._montrer()
            self.apres(None)
            return
        if ctrl:
            return
        self._ajouter(pt)

    def _sam(self, pt, positif):
        if self.contour is None:
            self.iface.messageBar().pushMessage(
                "BatiScan", "Choisissez un modèle SAM dans l'onglet Relire pour ajouter ou corriger par clic.",
                Qgis.MessageLevel.Warning, 5)
            return None
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        return self.contour.cliquer(self._vers(self.contour.source.crs).transform(pt), positif)

    def _ajouter(self, pt):
        if self.contour is not None:
            self.contour.effacer()
        r = self._sam(pt, True)
        if r is None:
            if self.contour is not None:
                self.apres("Pas de toit net sous le clic : cliquez au centre du toit.")
            return
        geom, forme, score = r
        fid = self.session.ajouter(self._image_vers_couche(geom), score, forme, self.contour.source.name)
        if fid is None:
            self.apres("Ce toit est déjà couvert par un objet existant.")
            return
        self.encours = fid
        self.couche.removeSelection()
        self.couche.select(fid)
        self._montrer()
        self.apres("Bâtiment ajouté. Maj + clic : exclure une partie ; Ctrl + Z : annuler.")

    def _corriger(self, pt, positif):
        if self.encours is None:
            self.apres("Cliquez d'abord sur un objet (ou ajoutez-en un) avant de corriger son contour.")
            return
        f = self.couche.getFeature(self.encours)
        if not f.hasGeometry():
            self.encours = None
            return
        if self.contour is not None and not self.contour.positifs:
            # objet venu de la détection : son centre sert de premier point positif
            centre = QgsGeometry(f.geometry())
            centre.transform(QgsCoordinateTransform(self.couche.crs(), self.contour.source.crs, QgsProject.instance()))
            self.contour.cliquer(centre.pointOnSurface().asPoint(), True)
        r = self._sam(pt, positif)
        if r is None:
            self.apres("SAM ne propose pas de contour : essayez un autre point.")
            return
        if self.session.remplacer(self.encours, self._image_vers_couche(r[0]), r[1]):
            self._montrer()
            self.apres("Contour corrigé.")

    # ---------------------------------------------------------------- clavier
    def keyPressEvent(self, e):
        k, mods = e.key(), e.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        if ctrl and k == Qt.Key.Key_Z:
            self.annuler()
        elif ctrl and k == Qt.Key.Key_Y:
            self.retablir()
        elif k in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.supprimer()
        elif k == Qt.Key.Key_A:
            self.accepter()
        elif k == Qt.Key.Key_F:
            self.fusionner()
        elif k == Qt.Key.Key_N:
            self.suivant()
        elif k == Qt.Key.Key_Escape:
            self.vider()
        else:
            e.ignore()
            return
        e.accept()

    # ---------------------------------------------------------------- actions (aussi appelées par les boutons)
    def _selection(self):
        ids = list(self.couche.selectedFeatureIds())
        if not ids and self.encours is not None:
            ids = [self.encours]
        return ids

    def vider(self):
        self.couche.removeSelection()
        self.encours = None
        if self.contour:
            self.contour.effacer()
        self._montrer()

    def supprimer(self):
        n = self.session.supprimer(self._selection())
        self.vider()
        self.apres(f"{n} objet(s) supprimé(s)." if n else "Rien de sélectionné.")

    def accepter(self):
        n = self.session.accepter(self._selection())
        self.apres(f"{n} objet(s) accepté(s)." if n else "Rien de sélectionné.")
        if n:
            self.suivant()

    def fusionner(self):
        ids = self._selection()
        if len(ids) < 2:
            self.apres("Sélectionnez au moins deux objets (Ctrl + clic) pour les fusionner.")
            return
        garde = self.session.fusionner(ids)
        if garde is None:
            self.apres("Fusion refusée : les objets sont trop éloignés pour être un seul toit.")
            return
        self.couche.removeSelection()
        self.couche.select(garde)
        self.encours = garde
        self._montrer()
        self.apres("Objets fusionnés.")

    def suivant(self):
        ids = self.session.a_relire()
        if not ids:
            self.vider()
            self.apres("Plus aucun objet « à vérifier » à relire.")
            return
        fid = ids[0]
        f = self.couche.getFeature(fid)
        self.couche.removeSelection()
        self.couche.select(fid)
        self.encours = fid
        if self.contour:
            self.contour.effacer()
        bb = QgsCoordinateTransform(self.couche.crs(), self.canvas().mapSettings().destinationCrs(),
                                    QgsProject.instance()).transformBoundingBox(f.geometry().boundingBox())
        bb.scale(6.0)
        self.canvas().setExtent(bb)
        self.canvas().refresh()
        self._montrer()
        self.apres(f"Objet à vérifier ({len(ids)} restant(s)) : A accepte, Suppr supprime, Maj + clic corrige.")

    def annuler(self):
        self.couche.undoStack().undo()
        self._montrer()
        self.apres("Dernier geste annulé.")

    def retablir(self):
        self.couche.undoStack().redo()
        self._montrer()
        self.apres("Geste rétabli.")

    def deactivate(self):
        self.bande.reset(Qgis.GeometryType.Polygon)
        super().deactivate()
