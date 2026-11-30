"""Fournisseur Processing « batiscan » : boîte à outils, modeleur, traitement par lots, scripts et agents.

Exemple depuis la console Python de QGIS :
    processing.run("batiscan:etat", {})
    processing.run("batiscan:detecter", {"INPUT": couche_image, "ZONE": couche_limites,
                                         "OUTPUT": "batiments.gpkg"})
"""

import os

from qgis.core import QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon

from .algorithmes import AlgoClasser, AlgoContourPoints, AlgoDetecter, AlgoEtat


class FournisseurBatiScan(QgsProcessingProvider):
    def id(self):
        return "batiscan"

    def name(self):
        return "BatiScan"

    def longName(self):
        return "BatiScan : détection et comptage des bâtiments"

    def icon(self):
        return QIcon(os.path.join(os.path.dirname(os.path.dirname(__file__)), "icon.png"))

    def loadAlgorithms(self):
        for algo in (AlgoEtat(), AlgoDetecter(), AlgoContourPoints(), AlgoClasser()):
            self.addAlgorithm(algo)
