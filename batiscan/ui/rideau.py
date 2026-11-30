"""Rideau de comparaison : une couche n'est dessinée qu'à gauche d'une ligne que l'on fait glisser.

Sert à comparer deux détections (deux modèles), une détection et l'image, ou deux images de dates
différentes. La couche comparée est masquée de la carte pendant l'usage et réaffichée à la fin.
"""

from qgis.core import QgsMapRendererParallelJob, QgsProject
from qgis.gui import QgsMapCanvasItem, QgsMapTool
from qgis.PyQt.QtCore import QPointF, QRect, QRectF, Qt
from qgis.PyQt.QtGui import QColor, QPen


class _Calque(QgsMapCanvasItem):
    def __init__(self, canvas):
        super().__init__(canvas)
        self.image = None
        self.x = canvas.width() // 2
        self.setZValue(1000)

    def boundingRect(self):
        return QRectF(0, 0, self.mapCanvas().width(), self.mapCanvas().height())

    def updatePosition(self):
        self.setPos(0, 0)

    def paint(self, painter, *args):
        h = self.mapCanvas().height()
        if self.image is not None:
            r = QRect(0, 0, max(self.x, 0), h)
            painter.drawImage(r, self.image, QRect(0, 0, int(max(self.x, 0) * self.image.devicePixelRatio()),
                                                   int(h * self.image.devicePixelRatio())))
        painter.setPen(QPen(QColor(255, 255, 255), 3))
        painter.drawLine(QPointF(self.x, 0), QPointF(self.x, h))
        painter.setPen(QPen(QColor(30, 30, 30), 1))
        painter.drawLine(QPointF(self.x, 0), QPointF(self.x, h))


class OutilRideau(QgsMapTool):
    """Glisser (ou simplement bouger la souris bouton enfoncé) déplace la ligne ; Échap arrête."""

    def __init__(self, canvas, couche, fin=None):
        super().__init__(canvas)
        self.couche, self.fin = couche, fin
        self.calque = None
        self.job = None
        self._noeud = None
        self.setCursor(Qt.CursorShape.SplitHCursor)

    def activate(self):
        super().activate()
        c = self.canvas()
        self.calque = _Calque(c)
        self._noeud = QgsProject.instance().layerTreeRoot().findLayer(self.couche.id())
        if self._noeud is not None:
            self._noeud.setItemVisibilityChecked(False)
        c.extentsChanged.connect(self.rendre)
        c.destinationCrsChanged.connect(self.rendre)
        self.rendre()

    def rendre(self):
        if self.couche is None:
            return
        reglages = self.canvas().mapSettings()
        reglages.setLayers([self.couche])
        if self.job is not None:
            self.job.cancelWithoutBlocking()
        self.job = QgsMapRendererParallelJob(reglages)
        self.job.finished.connect(self._rendu)
        self.job.start()

    def _rendu(self):
        job = self.sender()
        if job is not self.job or self.calque is None:
            return
        self.calque.image = job.renderedImage()
        self.calque.update()

    def canvasPressEvent(self, e):
        self._placer(e.pos().x())

    def canvasMoveEvent(self, e):
        if e.buttons() & Qt.MouseButton.LeftButton:
            self._placer(e.pos().x())

    def _placer(self, x):
        if self.calque is not None:
            self.calque.x = int(x)
            self.calque.update()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.canvas().unsetMapTool(self)
            e.accept()
        else:
            e.ignore()

    def deactivate(self):
        c = self.canvas()
        for signal in (c.extentsChanged, c.destinationCrsChanged):
            try:
                signal.disconnect(self.rendre)
            except TypeError:
                pass
        if self.job is not None:
            self.job.cancelWithoutBlocking()
            self.job = None
        if self.calque is not None:
            c.scene().removeItem(self.calque)
            self.calque = None
        if self._noeud is not None:
            self._noeud.setItemVisibilityChecked(True)
            self._noeud = None
        super().deactivate()
        if self.fin:
            self.fin()
