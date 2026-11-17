"""Outils carte pour définir la zone de détection : polygone dessiné ou point central."""

from qgis.core import QgsGeometry, QgsPointXY, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsRubberBand
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor


def bande(canvas, type_geom):
    b = QgsRubberBand(canvas, type_geom)
    b.setColor(QColor(230, 120, 0, 200))
    b.setFillColor(QColor(230, 120, 0, 40))
    b.setWidth(2)
    return b


class OutilPolygone(QgsMapTool):
    """Clic gauche : ajoute un sommet ; clic droit ou double-clic : ferme le polygone ; Échap : annule."""

    def __init__(self, canvas, fini):
        super().__init__(canvas)
        self.fini = fini  # fini(QgsGeometry dans le SCR de la carte)
        self.points = []
        self.trace = bande(canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _redessiner(self, survol=None):
        pts = self.points + ([survol] if survol is not None else [])
        self.trace.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        for i, p in enumerate(pts):
            self.trace.addPoint(p, i == len(pts) - 1)

    def canvasMoveEvent(self, e):
        if self.points:
            self._redessiner(self.toMapCoordinates(e.pos()))

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self._terminer()
            return
        self.points.append(QgsPointXY(self.toMapCoordinates(e.pos())))
        self._redessiner()

    def canvasDoubleClickEvent(self, e):
        self._terminer()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.points = []
            self.trace.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        elif e.key() == Qt.Key.Key_Backspace and self.points:
            self.points.pop()
            self._redessiner()

    def _terminer(self):
        # un double-clic ajoute deux fois le dernier sommet : on retire les doublons consécutifs
        pts = [p for i, p in enumerate(self.points) if i == 0 or p != self.points[i - 1]]
        self.points = []
        self.trace.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        if len(pts) >= 3:
            self.fini(QgsGeometry.fromPolygonXY([pts + [pts[0]]]))

    def deactivate(self):
        self.trace.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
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


class OutilCrayon(QgsMapTool):
    """Dessin à main levée : clic gauche maintenu pour tracer, relâcher pour fermer ; Échap annule."""

    PAS_PX = 4  # un sommet tous les 4 pixels d'écran environ

    def __init__(self, canvas, fini):
        super().__init__(canvas)
        self.fini = fini  # fini(QgsGeometry dans le SCR de la carte)
        self.points = []
        self.dernier = None
        self.trace = bande(canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def canvasPressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self.points = [QgsPointXY(self.toMapCoordinates(e.pos()))]
        self.dernier = e.pos()
        self.trace.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        self.trace.addPoint(self.points[0], True)

    def canvasMoveEvent(self, e):
        if self.dernier is None:
            return
        if (e.pos() - self.dernier).manhattanLength() < self.PAS_PX:
            return
        self.dernier = e.pos()
        p = QgsPointXY(self.toMapCoordinates(e.pos()))
        self.points.append(p)
        self.trace.addPoint(p, True)

    def canvasReleaseEvent(self, e):
        if self.dernier is None or e.button() != Qt.MouseButton.LeftButton:
            return
        pts, self.points, self.dernier = self.points, [], None
        self.trace.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        if len(pts) < 3:
            return
        g = QgsGeometry.fromPolygonXY([pts + [pts[0]]])
        # tracé à la main : on lisse les petits tremblements et on répare un contour qui se recoupe
        g = g.simplify(self.canvas().mapUnitsPerPixel() * 1.5).makeValid()
        if not g.isEmpty() and g.area() > 0:
            self.fini(g)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.points, self.dernier = [], None
            self.trace.reset(QgsWkbTypes.GeometryType.PolygonGeometry)

    def deactivate(self):
        self.trace.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        super().deactivate()
