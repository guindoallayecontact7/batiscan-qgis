"""Petits éléments d'interface partagés par les pages du panneau."""

from qgis.core import QgsCategorizedSymbolRenderer, QgsFillSymbol, QgsRendererCategory
from qgis.gui import QgsMapLayerComboBox
from qgis.PyQt.QtWidgets import QDoubleSpinBox, QToolButton, QVBoxLayout, QWidget
from ..core.localites import champ_nom

REGULARISATIONS = [("auto", "Auto (rectangle, cercle ou contour)"), ("rectangle", "Rectangle orienté"),
                   ("simplifie", "Contour simplifié"), ("brut", "Contour brut")]

AIDE_POINTS = (
    "Pour chaque point relevé, SAM détoure le toit voisin. Les points proches "
    "servent d'exemples négatifs pour ne pas fusionner deux bâtiments. Le champ "
    "« fiabilite » indique la méthode : haute = point sur le toit, faible = toit "
    "trouvé en cherchant autour du point."
)


def _spin(val, mini, maxi, pas=1.0, dec=2, suffixe=""):
    s = QDoubleSpinBox()
    s.setRange(mini, maxi)
    s.setDecimals(dec)
    s.setSingleStep(pas)
    s.setValue(val)
    if suffixe:
        s.setSuffix(" " + suffixe)
    return s


def _aide_repliable(label):
    """Texte d'aide caché derrière un petit bouton « ? » pour garder la fenêtre compacte."""
    label.setWordWrap(True)
    label.setVisible(False)
    b = QToolButton()
    b.setText("? Aide")
    b.setCheckable(True)
    b.setAutoRaise(True)
    b.toggled.connect(label.setVisible)
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.addWidget(b)
    v.addWidget(label)
    return w


def _combo_couche(filtre):
    c = QgsMapLayerComboBox()
    c.setFilters(filtre)
    return c


def _style_emprises(couche):
    couleurs = {"haute": "#1a9850", "moyenne": "#fd8d3c", "faible": "#d73027", "a_verifier": "#7b3294"}
    noms = {"a_verifier": "à vérifier (score faible ou petit objet)"}
    cats = []
    for val, coul in couleurs.items():
        sym = QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": coul, "outline_width": "0.5"})
        cats.append(QgsRendererCategory(val, sym, noms.get(val, val)))
    couche.setRenderer(QgsCategorizedSymbolRenderer("fiabilite", cats))


EXPRESSION_RELUE = ("CASE WHEN \"relecture\" IN ('accepte', 'ajoute', 'corrige', 'fusionne') "
                    "THEN 'relu' ELSE \"fiabilite\" END")


def _style_relecture(couche):
    """Pendant la relecture : les objets déjà traités passent en bleu (couches BatiScan seulement)."""
    r = couche.renderer()
    if not isinstance(r, QgsCategorizedSymbolRenderer) or r.classAttribute() not in ("fiabilite", EXPRESSION_RELUE):
        return
    if couche.fields().indexOf("relecture") < 0:
        return
    _style_emprises(couche)
    r = couche.renderer()
    sym = QgsFillSymbol.createSimple({"color": "44,123,182,40", "outline_color": "#2c7bb6", "outline_width": "0.6"})
    r.addCategory(QgsRendererCategory("relu", sym, "relu (accepté, ajouté, corrigé, fusionné)"))
    r.setClassAttribute(EXPRESSION_RELUE)
    couche.triggerRepaint()


def _choisir_champ_nom(combo, couche):
    combo.setLayer(couche)
    combo.setField(champ_nom(couche))
