# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Measures what meaning adds to word search on invented notes, with
# Description: Invented notes that answer none of the questions of the
#              evaluation, to make the store as large as wanted. A note is an
#              internal component, something that went wrong with it, and what
#              was done: half of them in English, half in French. They are about
#              software like the real ones, so they compete for the same places.

from __future__ import annotations

_EN_PARTS = """badge printer driver|warehouse scanner bridge|payroll importer|seat map
renderer|loyalty points engine|survey builder|fleet tracker|recipe planner|tender
archive|gift card ledger|shift scheduler|meter reading collector|lab sample registry|
parking gate controller|ticket kiosk|podcast feed builder|lease calculator|route
optimiser|donation tracker|exam grader|crane telemetry parser|library catalogue
sync|allergy checker|auction timer|carbon report generator|chat transcript indexer|
claims triage bot|coupon printer|drone log viewer|energy tariff table|expense
approver|freight quote service|greenhouse sensor hub|hotel room allocator|insurance
quote form|jury assignment tool|knitting pattern editor|label translator|museum audio
guide|nursery waiting list|orchestra seating plan|pharmacy stock mirror|quiz
leaderboard|rail timetable loader|school menu publisher|tax bracket table|umpire
score pad|vineyard yield model|weather station relay|yacht booking desk"""
_EN_EVENTS = (
    ("ignores the second configuration file", "Only the first path was read. Merge both in order."),
    ("rounds weights to whole kilos", "The column was an integer. Store grams."),
    ("fails when the folder name has an accent", "Names are now normalised to NFC on both sides."),
    ("logs every heartbeat at warning level", "The level came from an old default. Set it to debug."),
    ("cannot be built on Windows", "A path was joined with a slash. Use the path helper."),
    ("prints an empty last page", "The page break was added after the final block too."),
    ("loses the filter after a sort", "Both live in one state object. Copy it instead of replacing it."),
    ("rejects codes with nine digits", "The new series is longer. The pattern accepts eight to ten."),
    ("starts before its settings are ready", "Wait for the settings event before opening the port."),
    ("uses the wrong unit in the summary", "Miles were shown as kilometres. Convert at the edge only."),
    ("keeps a deleted entry in its totals", "Totals were computed once a day. Compute them on read."),
    ("needs two clicks to open", "The first click only gave the panel its focus handler."),
    ("sends its report to the previous manager", "The address was copied at creation. Look it up when sending."),
    ("overflows its column on small tablets", "Give the column a minimum of zero and wrap the text."),
    ("reads the draft instead of the approved version", "Filter on the status before taking the latest one."),
    ("takes a whole minute to stop", "It waited for an idle thread. Mark the thread as a daemon."),
    ("mixes up two sites with the same name", "Use the site id as the key, the name is not unique."),
    ("shows the raw enum in the export", "Map it to its label in the serializer."),
    ("breaks when the supplier adds a column", "Columns are now matched by header, not by position."),
    ("skips the first line of the file", "The file has no header. Turn header detection off."),
    ("repeats its introduction on each step", "The text belonged to the layout. Move it to the first step."),
    ("asks for a permission it never uses", "Left over from a prototype. Removed from the manifest."),
    ("compares versions as text", "Split on dots and compare numbers."),
    ("is missing from the nightly documentation", "The module had no docstring. Added one."),
    ("needs a manual restart after an upgrade", "Its unit file was not reloaded. Reload it in the hook."),
)  # fmt: skip
_FR_PARTS = """pilote des badges|passerelle des scanners d'entrepôt|import de la paie|plan
de salle|moteur de fidélité|éditeur de sondages|suivi de la flotte|planificateur de
recettes|archive des appels d'offres|registre des cartes cadeaux|planning des équipes|
relevé des compteurs|registre des échantillons|contrôleur du parking|borne de
billetterie|générateur de podcasts|calculateur de bail|optimiseur de tournées|suivi des
dons|correcteur d'examens|lecteur de télémétrie des grues|catalogue de la
bibliothèque|vérificateur d'allergènes|minuteur des enchères|bilan carbone|index des
conversations|tri des sinistres|imprimante de bons|visionneuse des vols de drone|table
des tarifs d'énergie|validation des notes de frais|devis de fret|capteurs de la
serre|attribution des chambres|formulaire d'assurance|tirage des jurés|éditeur de
patrons de tricot|traducteur d'étiquettes|audioguide du musée|liste d'attente de la
crèche|placement de l'orchestre|miroir du stock de pharmacie|classement du
quiz|chargeur des horaires de train|menus de la cantine|table des tranches
d'impôt|feuille d'arbitrage|modèle de rendement des vignes|relais de la station
météo|réservation des voiliers"""
_FR_EVENTS = (
    ("ignore le second fichier de configuration", "Seul le premier chemin était lu. Fusionner les deux dans l'ordre."),
    ("arrondit les poids au kilo", "La colonne était entière. Enregistrer des grammes."),
    ("échoue si le dossier porte un accent", "Les noms sont normalisés en NFC des deux côtés."),
    ("journalise chaque battement en avertissement", "Niveau hérité d'un ancien défaut. Le passer en debug."),
    ("ne se compile pas sous Windows", "Un chemin était joint avec une barre. Utiliser la fonction prévue."),
    ("imprime une dernière page vide", "Le saut de page était ajouté aussi après le dernier bloc."),
    ("perd le filtre après un tri", "Les deux partagent un même objet. Le copier au lieu de le remplacer."),
    ("refuse les codes à neuf chiffres", "La nouvelle série est plus longue. Le motif accepte huit à dix."),
    ("démarre avant ses réglages", "Attendre l'événement des réglages avant d'ouvrir le port."),
    ("affiche la mauvaise unité dans le résumé", "Des miles étaient montrés en kilomètres. Convertir au bord."),
    ("garde une entrée effacée dans ses totaux", "Totaux calculés une fois par jour. Les calculer à la lecture."),
    ("demande deux clics pour s'ouvrir", "Le premier clic ne faisait que poser le gestionnaire."),
    ("envoie son rapport à l'ancien responsable", "Adresse copiée à la création. La chercher à l'envoi."),
    ("déborde de sa colonne sur petite tablette", "Donner un minimum de zéro à la colonne et couper le texte."),
    ("lit le brouillon au lieu de la version validée", "Filtrer sur le statut avant de prendre la dernière."),
    ("met une minute à s'arrêter", "Il attendait un fil inactif. Le marquer comme démon."),
    ("confond deux sites de même nom", "Prendre l'identifiant du site comme clé."),
    ("montre la valeur brute dans l'export", "La traduire en libellé dans le sérialiseur."),
    ("casse quand le fournisseur ajoute une colonne", "Colonnes reconnues par leur en-tête, plus par leur rang."),
    ("saute la première ligne du fichier", "Le fichier n'a pas d'en-tête. Couper la détection."),
    ("répète son introduction à chaque étape", "Le texte était dans le gabarit. Le mettre à la première étape."),
    ("réclame une permission jamais utilisée", "Reste d'un prototype. Retirée du manifeste."),
    ("compare les versions comme du texte", "Découper sur les points et comparer des nombres."),
    ("manque dans la documentation de la nuit", "Le module n'avait pas de description. Ajoutée."),
    ("doit être relancé à la main après une mise à niveau", "Son fichier d'unité n'était pas rechargé."),
)  # fmt: skip


def _notes(parts: str, events, versions) -> list[tuple[str, str]]:
    names = [" ".join(p.split()) for p in parts.split("|")]
    return [
        (f"{name[0].upper()}{name[1:]} {what}{version}", fix)
        for version in versions
        for shift in range(len(events))
        for i, name in enumerate(names)
        for what, fix in [events[(i + shift) % len(events)]]
    ]


def filler(count: int) -> list[tuple[str, str]]:
    """``count`` distinct (title, body), at most 5,000, always the same ones.
    A smaller store is the start of a larger one."""
    english = _notes(_EN_PARTS, _EN_EVENTS, ("", " in version 2"))
    french = _notes(_FR_PARTS, _FR_EVENTS, ("", " en version 2"))
    mixed = [note for pair in zip(english, french, strict=True) for note in pair]
    if count > len(mixed):
        raise ValueError(f"at most {len(mixed)} notes")
    return mixed[:count]
