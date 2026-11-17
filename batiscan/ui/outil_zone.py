"""Outils carte pour définir la zone de détection : polygone dessiné ou point central."""

from qgis.core import Qgis, QgsGeometry, QgsPointXY, QgsVectorLayer, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsMapToolCapture, QgsRubberBand, QgsVertexMarker
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor


def bande(canvas, type_geom):
    b = QgsRubberBand(canvas, type_geom)
    b.setColor(QColor(230, 120, 0, 200))
    b.setFillColor(QColor(230, 120, 0, 40))
    b.setWidth(2)
    return b


class OutilPolygone(QgsMapTool):
    """Contour de la zone, sommet par sommet, la zone se remplit pendant le tracé.

    Clic gauche : sommet. Fermer : recliquer sur le premier sommet (il passe au vert), double-clic,
    Entrée ou clic droit. Retour arrière ou Ctrl+Z : retire le dernier sommet. Échap : recommence.
    """

    PROCHE_PX = 12

    def __init__(self, canvas, fini, aide=None):
        super().__init__(canvas)
        self.fini = fini  # fini(QgsGeometry dans le SCR de la carte)
        self.aide = aide or (lambda texte: None)
        self.points, self.ecran = [], []
        self._ignorer_relache = False
        self.trace = bande(canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
        self.premier = QgsVertexMarker(canvas)
        self.premier.setIconType(QgsVertexMarker.IconType.ICON_CIRCLE)
        self.premier.setIconSize(14)
        self.premier.setPenWidth(3)
        self.premier.setVisible(False)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def activate(self):
        super().activate()
        self._conseil()

    def _conseil(self):
        n = len(self.points)
        if n == 0:
            self.aide("Cliquez sur la carte pour placer le premier point de la zone.")
        elif n < 3:
            self.aide("Continuez à cliquer pour tracer le contour.")
        else:
            self.aide("Recliquez sur le premier point (vert), double-cliquez ou appuyez sur Entrée pour fermer.")

    def _proche_du_premier(self, pos):
        return len(self.ecran) >= 3 and (pos - self.ecran[0]).manhattanLength() <= self.PROCHE_PX

    def _redessiner(self, survol=None):
        pts = self.points + ([survol] if survol is not None else [])
        self.trace.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        for i, p in enumerate(pts):
            self.trace.addPoint(p, i == len(pts) - 1)
        if self.points:
            self.premier.setCenter(self.points[0])
            self.premier.setVisible(True)
        else:
            self.premier.setVisible(False)

    def canvasMoveEvent(self, e):
        if not self.points:
            return
        proche = self._proche_du_premier(e.pos())
        self.premier.setColor(QColor(30, 160, 60) if proche else QColor(230, 120, 0))
        self._redessiner(self.points[0] if proche else self.toMapCoordinates(e.pos()))

    def canvasReleaseEvent(self, e):
        if self._ignorer_relache:  # fin d'un double-clic
            self._ignorer_relache = False
            return
        if e.button() == Qt.MouseButton.RightButton:
            self._terminer()
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self._proche_du_premier(e.pos()):
            self._terminer()
            return
        self.points.append(QgsPointXY(self.toMapCoordinates(e.pos())))
        self.ecran.append(e.pos())
        self._redessiner()
        self._conseil()

    def canvasDoubleClickEvent(self, e):
        self._ignorer_relache = True
        self._terminer()

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key.Key_Escape:
            self.points, self.ecran = [], []
            self._redessiner()
            self._conseil()
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._terminer()
        elif (k in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) or
              (k == Qt.Key.Key_Z and e.modifiers() & Qt.KeyboardModifier.ControlModifier)) and self.points:
            self.points.pop()
            self.ecran.pop()
            self._redessiner()
            self._conseil()
        else:
            e.ignore()

    def _terminer(self):
        # un double-clic peut ajouter deux fois le dernier sommet : on retire les doublons consécutifs
        pts = [p for i, p in enumerate(self.points) if i == 0 or p != self.points[i - 1]]
        if len(pts) < 3:
            self.aide("Il faut au moins 3 points pour fermer la zone.")
            return
        self.points, self.ecran = [], []
        self._redessiner()
        g = QgsGeometry.fromPolygonXY([pts + [pts[0]]]).makeValid()
        if not g.isEmpty() and g.area() > 0:
            self.fini(g)

    def deactivate(self):
        # l'outil n'est jamais réactivé (un nouveau est créé à chaque tracé) : on retire ses dessins
        self.trace.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        scene = self.canvas().scene()
        for item in (self.trace, self.premier):
            if item.scene() is scene:
                scene.removeItem(item)
        super().deactivate()


class OutilPoint(QgsMapTool):
    """Un clic choisit le centre du cercle de détection."""

    def __init__(self, canvas, fini):
        super().__init__(canvas)
        self.fini = fini  # fini(QgsPointXY dans le SCR de la carte)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.fini(QgsPointXY(self.toMapCoordinates(e.pos())))


class OutilLimiteQgis(QgsMapToolCapture):
    """Outil de numérisation de QGIS lui-même, en mode polygone, pour la limite de la zone.

    Mêmes gestes que pour dessiner un polygone dans une couche : clic gauche pour chaque sommet,
    clic droit pour fermer, Retour arrière pour retirer le dernier sommet, Échap pour annuler,
    accrochage et numérisation avancée de QGIS. Rien n'est écrit dans une couche : la géométrie
    est seulement renvoyée à BatiScan.
    """

    def __init__(self, canvas, cad, fini):
        super().__init__(canvas, cad, QgsMapToolCapture.CaptureMode.CapturePolygon)
        self.fini = fini  # fini(QgsGeometry, SCR de la géométrie)
        self.setCurrentCaptureTechnique(Qgis.CaptureTechnique.StraightSegments)

    def capabilities(self):
        return QgsMapToolCapture.Capability.NoCapabilities

    def supportsTechnique(self, technique):
        return technique in (Qgis.CaptureTechnique.StraightSegments, Qgis.CaptureTechnique.Streaming)

    def polygonCaptured(self, polygone):
        g = QgsGeometry(polygone.clone()).makeValid()
        # avec une couche vecteur active, QGIS rend la géométrie dans le SCR de cette couche
        couche = self.canvas().currentLayer()
        crs = couche.crs() if isinstance(couche, QgsVectorLayer) else self.canvas().mapSettings().destinationCrs()
        if not g.isEmpty() and g.area() > 0:
            self.fini(g, crs)
