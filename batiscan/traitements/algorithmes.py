"""Trois algorithmes : état, détection automatique sur une zone, emprises depuis des points de terrain.

Les modèles en ligne (offre Pro) ne sont pas proposés ici : un traitement par lots ou un agent ne doit
jamais consommer de crédit sans que l'utilisateur le voie. La lecture de l'image se prépare dans le fil
principal (prepareAlgorithm), le calcul tourne dans le fil de Processing.
"""

import configparser
import os

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsFeature,
    QgsFeatureSink,
    QgsFields,
    QgsGeometry,
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingOutputNumber,
    QgsProcessingOutputString,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterEnum,
    QgsProcessingParameterExtent,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource,
    QgsProcessingParameterNumber,
    QgsProcessingParameterRasterLayer,
    QgsSettings,
    QgsWkbTypes,
)

FORMES = [("batiment", "Bâtiment (formes droites, sans superposition)"),
          ("auto", "Auto (rectangle, cercle ou contour)"),
          ("rectangle", "Rectangle orienté"), ("simplifie", "Contour simplifié"), ("brut", "Contour brut")]


def _version():
    meta = configparser.ConfigParser()
    meta.read(os.path.join(os.path.dirname(os.path.dirname(__file__)), "metadata.txt"), encoding="utf-8")
    return meta["general"].get("version", "?")


def _modeles(type_):
    """Modèles locaux (intégrés, téléchargés ou personnels) ; jamais les modèles en ligne."""
    from ..core import models
    return [m for m in models.tous(type_) if not m.get("distant")]


def _gpu():
    return QgsSettings().value("batiscan/gpu", True, type=bool)


def _crs_sortie(source, centre):
    if not source.crs.isGeographic():
        return source.crs
    from ..core import zone as zones
    return QgsCoordinateReferenceSystem(zones.epsg_utm(centre, source.crs))


class _Base(QgsProcessingAlgorithm):
    def group(self):
        return "Bâtiments"

    def groupId(self):
        return "batiments"

    def createInstance(self):
        return type(self)()

    @staticmethod
    def _dependances():
        from .. import dependances
        manque = dependances.manquantes()
        if manque:
            raise QgsProcessingException("Bibliothèques manquantes : " + ", ".join(manque)
                                         + ". Ouvrez le panneau BatiScan une fois pour les installer.")

    @staticmethod
    def _chemins(modele):
        from ..core import models
        ch = models.chemins(modele)
        if not ch:
            raise QgsProcessingException(f"Le modèle « {modele['nom']} » n'est pas installé : téléchargez-le "
                                         "depuis le panneau BatiScan (onglet Modèles ou première utilisation).")
        return ch

    @staticmethod
    def _brancher(tache, feedback):
        """La tâche BatiScan lit l'annulation et écrit la progression dans le retour de Processing."""
        tache.isCanceled = feedback.isCanceled
        tache.setProgress = feedback.setProgress


# ---------------------------------------------------------------------------------------------------
class AlgoEtat(_Base):
    def name(self):
        return "etat"

    def displayName(self):
        return "État de BatiScan"

    def shortHelpString(self):
        return ("Indique si BatiScan peut calculer maintenant : bibliothèques, modèles installés, moteurs "
                "de calcul. Instantané et gratuit ; à lancer avant les autres algorithmes.")

    def initAlgorithm(self, config=None):
        for nom, texte in (("PRET", "Prêt"), ("VERSION", "Version"), ("MODELES_DETECTION", "Modèles de détection"),
                           ("MODELES_SAM", "Modèles SAM installés"), ("MOTEURS", "Moteurs de calcul"),
                           ("MANQUE", "Bibliothèques manquantes")):
            self.addOutput(QgsProcessingOutputString(nom, texte))

    def processAlgorithm(self, parameters, context, feedback):
        from .. import dependances
        from ..core import models
        manque = dependances.manquantes()
        det = [m["id"] for m in _modeles("segmenteur") if models.chemins(m)]
        sam = [m["id"] for m in _modeles("sam") if models.chemins(m)]
        moteurs = ""
        if not manque:
            from ..core.runtime import available_providers
            moteurs = ", ".join(available_providers())
        pret = "oui" if not manque and det else "non"
        feedback.pushInfo(f"BatiScan {_version()} : prêt = {pret} ; détection : {', '.join(det) or 'aucun'} ; "
                          f"SAM : {', '.join(sam) or 'aucun'} ; moteurs : {moteurs or '-'}")
        return {"PRET": pret, "VERSION": _version(), "MODELES_DETECTION": ",".join(det),
                "MODELES_SAM": ",".join(sam), "MOTEURS": moteurs, "MANQUE": ",".join(manque)}


# ---------------------------------------------------------------------------------------------------
class AlgoDetecter(_Base):
    def name(self):
        return "detecter"

    def displayName(self):
        return "Détecter les bâtiments sur une zone"

    def shortHelpString(self):
        return ("Détection automatique des emprises de bâtiments sur une image (orthophoto, image satellite, "
                "fond XYZ) avec un modèle local, sans connexion. Zone : polygones d'une couche, sinon "
                "l'emprise donnée, sinon toute l'image. Les objets au score faible ou de moins de 20 m² sont "
                "marqués « a_verifier » dans le champ fiabilite.")

    def initAlgorithm(self, config=None):
        self._liste = _modeles("segmenteur")
        self.addParameter(QgsProcessingParameterRasterLayer("INPUT", "Image"))
        self.addParameter(QgsProcessingParameterFeatureSource(
            "ZONE", "Zone (polygones)", [QgsProcessing.SourceType.TypeVectorPolygon], optional=True))
        self.addParameter(QgsProcessingParameterExtent("EXTENT", "Emprise (si aucune zone)", optional=True))
        self.addParameter(QgsProcessingParameterEnum(
            "MODELE", "Modèle", [m["nom"] for m in self._liste], defaultValue=0))
        p = QgsProcessingParameterNumber("RESOLUTION", "Résolution de travail en m/px (0 : celle du modèle)",
                                         QgsProcessingParameterNumber.Type.Double, 0.0, minValue=0.0, maxValue=5.0)
        self.addParameter(p)
        self.addParameter(QgsProcessingParameterNumber(
            "SEUIL", "Seuil de probabilité (0 : celui du modèle)", QgsProcessingParameterNumber.Type.Double, 0.0,
            minValue=0.0, maxValue=1.0))
        self.addParameter(QgsProcessingParameterNumber(
            "AIRE_MIN", "Surface minimale (m²)", QgsProcessingParameterNumber.Type.Double, 6.0, minValue=0.0))
        self.addParameter(QgsProcessingParameterEnum("FORME", "Forme", [t for _, t in FORMES], defaultValue=0))
        self.addParameter(QgsProcessingParameterBoolean("GPU", "Utiliser la carte graphique si possible", _gpu()))
        self.addParameter(QgsProcessingParameterBoolean(
            "MITOYENS", "Murs mitoyens communs (fentes de moins de 1 m, mode Bâtiment)", False))
        self.addParameter(QgsProcessingParameterFeatureSink("OUTPUT", "Bâtiments",
                                                            QgsProcessing.SourceType.TypeVectorPolygon))
        self.addOutput(QgsProcessingOutputNumber("NB_BATIMENTS", "Nombre de bâtiments"))
        self.addOutput(QgsProcessingOutputNumber("NB_A_VERIFIER", "Dont à vérifier"))

    def prepareAlgorithm(self, parameters, context, feedback):
        self._dependances()
        from ..core.image_source import SourceImage
        if not self._liste:
            raise QgsProcessingException("Aucun modèle de détection local.")
        couche = self.parameterAsRasterLayer(parameters, "INPUT", context)
        if couche is None:
            raise QgsProcessingException("Image introuvable.")
        self._modele = self._liste[self.parameterAsEnum(parameters, "MODELE", context)]
        self._chemin = self._chemins(self._modele)["onnx"]
        self._source = SourceImage(couche)
        self._zone = None
        zsrc = self.parameterAsSource(parameters, "ZONE", context)
        if zsrc is not None:
            tr = QgsCoordinateTransform(zsrc.sourceCrs(), self._source.crs, context.transformContext())
            parts = []
            for f in zsrc.getFeatures(QgsFeatureRequest().setNoAttributes()):
                if f.hasGeometry():
                    g = QgsGeometry(f.geometry())
                    g.transform(tr)
                    parts.append(g)
            if not parts:
                raise QgsProcessingException("La couche de zone ne contient aucun polygone.")
            self._zone = QgsGeometry.unaryUnion(parts)
            self._emprise = self._zone.boundingBox()
        elif parameters.get("EXTENT"):
            self._emprise = self.parameterAsExtent(parameters, "EXTENT", context, self._source.crs)
        else:
            self._emprise = self._source.extent
        if not self._emprise.intersects(self._source.extent):
            raise QgsProcessingException("La zone ne recoupe pas l'image.")
        if self._zone is None:
            self._emprise = self._emprise.intersect(self._source.extent)
        self._params = {"resolution": self.parameterAsDouble(parameters, "RESOLUTION", context) or None,
                        "seuil": self.parameterAsDouble(parameters, "SEUIL", context) or None,
                        "aire_min": self.parameterAsDouble(parameters, "AIRE_MIN", context),
                        "regularisation": FORMES[self.parameterAsEnum(parameters, "FORME", context)][0],
                        "gpu": self.parameterAsBool(parameters, "GPU", context),
                        "mitoyens": self.parameterAsBool(parameters, "MITOYENS", context)}
        self._crs = _crs_sortie(self._source, self._emprise.center())
        return True

    def processAlgorithm(self, parameters, context, feedback):
        from ..core.tasks import TacheAuto, champs_emprises
        tache = TacheAuto(self._source, self._emprise, self._crs, self._chemin,
                          dict(self._params, modele_id=self._modele["id"]), self._zone)
        self._brancher(tache, feedback)
        feedback.pushInfo(f"Modèle : {self._modele['nom']}")
        n = tache.preparer_reprise().nb_faits()
        if n:
            feedback.pushInfo(f"Reprise d'un calcul interrompu : {n} blocs d'image déjà faits.")
        try:
            ok = tache._run()
        except Exception as exc:
            raise QgsProcessingException(f"Détection impossible : {exc}") from exc
        if feedback.isCanceled():
            return {}
        if not ok:
            raise QgsProcessingException(tache.erreur or "Détection interrompue.")
        sink, dest = self.parameterAsSink(parameters, "OUTPUT", context, champs_emprises(),
                                          QgsWkbTypes.Type.Polygon, self._crs)
        if sink is None:
            raise QgsProcessingException("Sortie impossible à créer.")
        for f in tache.resultats:
            sink.addFeature(f, QgsFeatureSink.Flag.FastInsert)
        nv = sum(1 for f in tache.resultats if f["fiabilite"] == "a_verifier")
        feedback.pushInfo(f"{len(tache.resultats)} bâtiments, dont {nv} à vérifier "
                          f"(résolution {tache.resolution} m/px).")
        return {"OUTPUT": dest, "NB_BATIMENTS": len(tache.resultats), "NB_A_VERIFIER": nv}


# ---------------------------------------------------------------------------------------------------
class AlgoContourPoints(_Base):
    def name(self):
        return "contour_points"

    def displayName(self):
        return "Emprises depuis des points de terrain (SAM)"

    def shortHelpString(self):
        return ("Pour chaque point relevé sur le terrain, SAM détoure le toit voisin. Les points proches "
                "servent d'exemples négatifs pour ne pas fusionner deux bâtiments. Les points sans emprise "
                "sont listés dans le journal.")

    def initAlgorithm(self, config=None):
        self._liste = _modeles("sam")
        self.addParameter(QgsProcessingParameterRasterLayer("INPUT", "Image"))
        self.addParameter(QgsProcessingParameterFeatureSource(
            "POINTS", "Points bâtiments", [QgsProcessing.SourceType.TypeVectorPoint]))
        self.addParameter(QgsProcessingParameterEnum("MODELE", "Modèle SAM", [m["nom"] for m in self._liste],
                                                     defaultValue=0))
        self.addParameter(QgsProcessingParameterNumber(
            "RESOLUTION", "Résolution de travail (m/px)", QgsProcessingParameterNumber.Type.Double, 0.3,
            minValue=0.05, maxValue=2.0))
        self.addParameter(QgsProcessingParameterNumber(
            "VIGNETTE", "Taille de vignette (px)", QgsProcessingParameterNumber.Type.Integer, 192,
            minValue=96, maxValue=512))
        self.addParameter(QgsProcessingParameterNumber(
            "VOISINS", "Rayon des voisins négatifs (m)", QgsProcessingParameterNumber.Type.Double, 15.0, minValue=0.0))
        self.addParameter(QgsProcessingParameterNumber(
            "RECHERCHE", "Recherche autour du point (m)", QgsProcessingParameterNumber.Type.Double, 3.0, minValue=0.0))
        self.addParameter(QgsProcessingParameterNumber(
            "AIRE_MIN", "Surface minimale (m²)", QgsProcessingParameterNumber.Type.Double, 4.0, minValue=0.0))
        self.addParameter(QgsProcessingParameterNumber(
            "AIRE_MAX", "Surface maximale (m²)", QgsProcessingParameterNumber.Type.Double, 600.0, minValue=1.0))
        self.addParameter(QgsProcessingParameterEnum("FORME", "Forme", [t for _, t in FORMES[1:]], defaultValue=0))
        self.addParameter(QgsProcessingParameterBoolean("GPU", "Utiliser la carte graphique si possible", _gpu()))
        self.addParameter(QgsProcessingParameterFeatureSink("OUTPUT", "Emprises",
                                                            QgsProcessing.SourceType.TypeVectorPolygon))
        self.addOutput(QgsProcessingOutputNumber("NB_EMPRISES", "Emprises"))
        self.addOutput(QgsProcessingOutputNumber("NB_ECHECS", "Points sans emprise"))

    def prepareAlgorithm(self, parameters, context, feedback):
        self._dependances()
        from ..core.image_source import SourceImage
        if not self._liste:
            raise QgsProcessingException("Aucun modèle SAM disponible.")
        couche = self.parameterAsRasterLayer(parameters, "INPUT", context)
        pts = self.parameterAsSource(parameters, "POINTS", context)
        if couche is None or pts is None:
            raise QgsProcessingException("Image ou points introuvables.")
        self._modele = self._liste[self.parameterAsEnum(parameters, "MODELE", context)]
        self._ch = self._chemins(self._modele)
        self._source = SourceImage(couche)
        tr = QgsCoordinateTransform(pts.sourceCrs(), self._source.crs, context.transformContext())
        self._points = []
        for f in pts.getFeatures(QgsFeatureRequest().setNoAttributes()):
            if f.hasGeometry():
                g = QgsGeometry(f.geometry())
                g.transform(tr)
                self._points.append((f.id(), g.centroid().asPoint()))
        if not self._points:
            raise QgsProcessingException("Aucun point à traiter.")
        self._crs_points = pts.sourceCrs()
        self._crs = self._crs_points if not self._crs_points.isGeographic() else _crs_sortie(
            self._source, self._points[0][1])
        self._params = {"resolution": self.parameterAsDouble(parameters, "RESOLUTION", context),
                        "vignette": self.parameterAsInt(parameters, "VIGNETTE", context),
                        "rayon_voisins": self.parameterAsDouble(parameters, "VOISINS", context),
                        "rayon_recherche": self.parameterAsDouble(parameters, "RECHERCHE", context),
                        "aire_min": self.parameterAsDouble(parameters, "AIRE_MIN", context),
                        "aire_max": self.parameterAsDouble(parameters, "AIRE_MAX", context),
                        "regularisation": FORMES[1:][self.parameterAsEnum(parameters, "FORME", context)][0],
                        "gpu": self.parameterAsBool(parameters, "GPU", context)}
        return True

    def processAlgorithm(self, parameters, context, feedback):
        from ..core.tasks import TachePoints, champs_emprises
        tache = TachePoints(self._source, self._points, self._crs, self._ch, self._params)
        self._brancher(tache, feedback)
        try:
            ok = tache._run()
        except Exception as exc:
            raise QgsProcessingException(f"Calcul impossible : {exc}") from exc
        if feedback.isCanceled():
            return {}
        if not ok:
            raise QgsProcessingException(tache.erreur or "Calcul interrompu.")
        sink, dest = self.parameterAsSink(parameters, "OUTPUT", context, champs_emprises(),
                                          QgsWkbTypes.Type.Polygon, self._crs)
        for f in tache.resultats:
            sink.addFeature(f, QgsFeatureSink.Flag.FastInsert)
        if tache.echecs:
            feedback.pushWarning(f"{len(tache.echecs)} points sans emprise (identifiants : "
                                 f"{', '.join(str(i) for i in tache.echecs[:50])}"
                                 f"{'…' if len(tache.echecs) > 50 else ''})")
        return {"OUTPUT": dest, "NB_EMPRISES": len(tache.resultats), "NB_ECHECS": len(tache.echecs)}


# ---------------------------------------------------------------------------------------------------
class AlgoClasser(_Base):
    def name(self):
        return "classer"

    def displayName(self):
        return "Classer les bâtiments (taille, mitoyenneté, densité, toit)"

    def shortHelpString(self):
        return ("Ajoute à chaque bâtiment des mesures utiles pour l'électrification et le foncier : "
                "classe_taille (petit < 20 m², moyen < 60, grand < 150, tres_grand < 400, exceptionnel au-delà), "
                "nb_mitoyens (bâtiments à moins de 1 m), densite_ha (bâtiments par hectare dans un rayon de "
                "50 m) et, si une image est donnée, luminosite_toit (L* de 0 à 100). Ce sont des mesures : elles "
                "ne disent ni l'usage du bâtiment ni le matériau du toit. Seuils de taille tirés de 112 940 "
                "bâtiments de 60 villages du Mali.")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource(
            "INPUT", "Bâtiments", [QgsProcessing.SourceType.TypeVectorPolygon]))
        self.addParameter(QgsProcessingParameterRasterLayer("IMAGE", "Image (luminosité du toit)", optional=True))
        self.addParameter(QgsProcessingParameterFeatureSink("OUTPUT", "Bâtiments classés",
                                                            QgsProcessing.SourceType.TypeVectorPolygon))

    def prepareAlgorithm(self, parameters, context, feedback):
        self._dependances()
        src = self.parameterAsSource(parameters, "INPUT", context)
        if src is None:
            raise QgsProcessingException("Couche de bâtiments introuvable.")
        self._crs = src.sourceCrs()
        self._wkb = src.wkbType()
        self._feats = [f for f in src.getFeatures() if f.hasGeometry()]
        self._champs = src.fields()
        self._source = None
        image = self.parameterAsRasterLayer(parameters, "IMAGE", context)
        if image is not None:
            from ..core.image_source import SourceImage
            self._source = SourceImage(image)
        return True

    def processAlgorithm(self, parameters, context, feedback):
        from ..core import classement
        from ..core import zone as zones
        from ..core.relecture import unites_par_metre
        champs = QgsFields()
        noms = {n for n, _ in classement.CHAMPS}
        for c in self._champs:
            if c.name() not in noms:
                champs.append(c)
        for c in classement.champs():
            champs.append(c)
        sink, dest = self.parameterAsSink(parameters, "OUTPUT", context, champs, self._wkb, self._crs)
        if not self._feats:
            return {"OUTPUT": dest}
        # calculs dans un SCR métrique
        crs_m = self._crs
        if crs_m.isGeographic():
            crs_m = QgsCoordinateReferenceSystem(zones.epsg_utm(self._feats[0].geometry().centroid().asPoint(),
                                                                self._crs))
        tr = QgsCoordinateTransform(self._crs, crs_m, context.transformContext())
        geoms = []
        for f in self._feats:
            g = QgsGeometry(f.geometry())
            g.transform(tr)
            geoms.append(g)
        i_s = self._champs.indexOf("surface_m2")
        surfaces = [f[i_s] if i_s >= 0 and f[i_s] not in (None, "") else None for f in self._feats]
        upm = unites_par_metre(crs_m)
        if any(s is None for s in surfaces):
            surfaces = None
        res = classement.classer(geoms, upm, None, surfaces, feedback.isCanceled,
                                 lambda v: feedback.setProgress(v * (0.5 if self._source else 1.0)))
        if res is None:
            return {}
        if self._source is not None:
            tr_i = QgsCoordinateTransform(self._crs, self._source.crs, context.transformContext())
            gi = []
            for f in self._feats:
                g = QgsGeometry(f.geometry())
                g.transform(tr_i)
                gi.append(g)
            upm_i = self._source.units_per_meter(gi[0].centroid().asPoint())
            for r, lum in zip(res, classement.luminosites(self._source, gi, upm_i, feedback.isCanceled)):
                r["luminosite_toit"] = lum
        for f, r in zip(self._feats, res):
            nf = QgsFeature(champs)
            nf.setGeometry(f.geometry())
            for c in champs:
                nom = c.name()
                nf[nom] = r[nom] if nom in r else f[nom]
            sink.addFeature(nf, QgsFeatureSink.Flag.FastInsert)
        tailles = {}
        for r in res:
            tailles[r["classe_taille"]] = tailles.get(r["classe_taille"], 0) + 1
        feedback.pushInfo("Classes de taille : " + ", ".join(f"{k} {v}" for k, v in tailles.items()))
        return {"OUTPUT": dest}
