"""Démarrage de QGIS sans interface pour les tests (python-qgis-ltr.bat -m unittest)."""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RACINE not in sys.path:
    sys.path.insert(0, RACINE)

from qgis.core import QgsApplication  # noqa: E402

_APP = None


def qgis():
    """Application QGIS partagée par tous les tests (avec interface graphique hors écran)."""
    global _APP
    if _APP is None:
        _APP = QgsApplication.instance() or QgsApplication([], True)
        _APP.initQgis()
    return _APP


def carre(x, y, cote):
    from qgis.core import QgsGeometry, QgsRectangle
    return QgsGeometry.fromRect(QgsRectangle(x, y, x + cote, y + cote))
