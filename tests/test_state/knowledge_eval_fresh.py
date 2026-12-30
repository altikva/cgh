# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: A second set of questions on the notes of knowledge_eval_set,
#              whose own questions were already used to judge a first model.
#              Written before any result of the multilingual model. Each note
#              gets one question in its language, worded otherwise, and one in
#              the other language. Half of the off-topic questions are about
#              software, like the notes: a store is searched by developers, so
#              those are the ones a threshold has to keep out.

from __future__ import annotations

from knowledge_eval_set import _ENGLISH as _ENGLISH_NOTES
from knowledge_eval_set import _FRENCH as _FRENCH_NOTES

# key -> (question in English, question in French), for the English notes.
_ENGLISH: dict[str, tuple[str, str]] = {
    "lock": ("process says another instance is already running but none is", "impossible de relancer le démon après un arrêt brutal"),
    "proxy": ("big archives stop halfway when fetched from work", "le transfert d'un fichier volumineux est coupé au bureau"),
    "cache": ("people need a hard refresh to see the new design", "les visiteurs voient encore l'ancien site après la livraison"),
    "memory": ("the nightly dump of all records gets OOM killed", "le processus est tué quand on extrait beaucoup de données"),
    "retry": ("the same event gets handled two times", "un même événement est traité deux fois"),
    "secret": ("password shows up in the CI console", "une clé confidentielle est visible dans les traces de la compilation"),
    "docker": ("shrink what we push to the registry", "réduire la taille de ce qu'on publie dans le registre"),
    "pagination": ("scrolling through results misses a few items", "il manque des éléments quand on fait défiler la liste"),
    "cors": ("fetch from another domain is rejected before reaching the handler", "la requête du front vers un autre domaine est rejetée"),
    "shallow": ("wheel ends up tagged 0.0.0", "la roue générée porte la version 0.0.0"),
    "nplus1": ("too many round trips to SQL when showing a basket", "beaucoup trop d'allers-retours vers la base pour afficher un achat"),
    "apostrophe": ("a single quote in the search box gives an empty page", "chercher l'été ne donne aucun résultat"),
    "cookie": ("user is sent back to the login form when our app runs in an iframe", "on redemande sans cesse le mot de passe dans l'iframe"),
    "regex": ("some input makes validation hang with the CPU maxed out", "une chaîne piégée fige le serveur pendant la validation"),
    "stampede": ("load surge each time the cached homepage goes stale", "pic de charge à chaque fois que le cache arrive à échéance"),
    "symlink": ("release cleanup erased the wrong directory", "le nettoyage a effacé un répertoire qu'il ne fallait pas"),
    "crlf": ("bash complains about ^M", "bash se plaint d'un caractère invisible en fin de ligne"),
    "flag": ("a beta function got turned on by accident for the public", "une option en bêta s'est activée pour le public par erreur"),
    "progress": ("upload looks frozen right before finishing", "l'envoi semble figé alors qu'il est presque terminé"),
    "offline": ("the app dies in airplane mode", "l'appli se ferme en mode avion"),
    "token": ("git asks for credentials again after an hour", "git rejette mes envois au bout d'une heure"),
    "migration": ("adding an index freezes checkout", "l'ajout d'un index fige les achats"),
    "flaky": ("CI goes red once in a while around twelve at night", "la suite de tests casse parfois vers minuit"),
    "encoding": ("customer names are garbled when loaded from Excel", "les noms des clients deviennent illisibles en venant d'Excel"),
    "dns": ("the new subdomain works for me but not for others", "le nouveau sous-domaine marche chez moi mais pas ailleurs"),
    "timezone": ("late evening orders are counted for tomorrow", "les commandes du soir sont rangées au lendemain"),
    "pool": ("too many open sessions to Postgres", "trop de sessions ouvertes vers Postgres"),
    "rename": ("changing a JSON key crashed phones that had not upgraded", "modifier une clé du JSON a planté les téléphones pas à jour"),
    "autoscale": ("no extra machine starts although responses get slow", "aucune machine supplémentaire ne démarre alors que tout rame"),
    "probe": ("pods restart in a loop because they warm up slowly", "les pods redémarrent en boucle car ils mettent du temps à charger"),
    "terraform": ("moving a resource to a module would drop the SQL instance", "déplacer une ressource dans un module supprimerait l'instance SQL"),
    "pinning": ("a third party library upgraded itself and CI is red", "une librairie tierce a changé de version et la CI est rouge"),
    "rotation": ("portrait pictures show up as landscape", "les portraits s'affichent en paysage"),
    "autocomplete": ("the dropdown lists matches for what I typed two letters ago", "la liste propose des résultats pour ce que j'ai tapé avant"),
    "charts": ("the PDF has blank boxes where the plots should be", "le PDF contient des cadres vides à la place des courbes"),
    "ratelimit": ("customers behind the same NAT get error 429", "les clients derrière la même adresse reçoivent une erreur 429"),
    "dialog": ("modal is not accessible with tab and enter", "la fenêtre modale n'est pas accessible sans souris"),
    "replica": ("my update is invisible until I refresh a second time", "ma mise à jour est invisible jusqu'au deuxième rafraîchissement"),
    "envleak": ("tests depend on the order they run in", "les tests dépendent de leur ordre d'exécution"),
    "spaces": ("the shell loop splits paths on blanks", "la boucle du shell découpe les chemins contenant un blanc"),
}  # fmt: skip

# key -> (question in French, question in English), for the French notes.
_FRENCH: dict[str, tuple[str, str]] = {
    "lenteur": ("les photos en pleine résolution ralentissent l'arrivée sur le site", "first visit is slow because of heavy pictures"),
    "courriel": ("Gmail classe nos envois comme du pourriel", "Gmail flags our messages as spam"),
    "certificat": ("alerte de sécurité HTTPS en recette", "HTTPS warning on the test environment"),
    "quota": ("l'opérateur nous a coupés après des milliers de textos", "the carrier cut us off after thousands of texts"),
    "fusion": ("ma réparation a sauté lors du merge", "my patch was overwritten while solving a merge conflict"),
    "session": ("les gens perdent leur connexion dès qu'on livre", "users have to sign in again after each release"),
    "majuscules": ("Jean@exemple.fr et jean@exemple.fr ne donnent pas le même compte", "Bob@example.com and bob@example.com are seen as two accounts"),
    "disque": ("plus un octet libre, /var/log a tout pris", "no space left on device, /var/log ate it all"),
    "saisie": ("le bouton précédent du navigateur vide les champs", "the back button wipes what the user typed"),
    "formatdate": ("le 3 avril est lu comme le 4 mars", "April 3rd is read as March 4th"),
    "zero": ("06 12 34 devient 6 12 34 en base", "0612 is saved as 612"),
    "reinitialisation": ("mot de passe oublié : la page dit que la demande n'est plus valable", "forgot password page claims the request is no longer valid"),
    "carte": ("Google Maps reste gris sur le site public", "Google Maps stays grey on the public website"),
    "notification": ("plus aucun push depuis que l'appli a été supprimée puis remise", "no push messages since the app was deleted and put back"),
    "panier": ("mes achats en cours disparaissent si je choisis l'espagnol", "items I picked are gone after choosing Spanish"),
    "video": ("lecture impossible sous Firefox, codec inconnu", "Firefox cannot play the movie, unknown codec"),
    "stock": ("deux acheteurs ont obtenu le dernier article", "two buyers both got the last item"),
    "compta": ("la clôture mensuelle rame à cause d'un parcours complet de table", "month end closing is slow because of a full table scan"),
    "depart": ("un compte supprimé reste connecté", "a deleted account stays signed in"),
    "piecejointe": ("le PDF de 40 Mo joint n'est jamais reçu", "a 40 MB PDF attached to the message never arrives"),
    "sauvegarde": ("après pg_restore il manque les blobs", "blobs are gone after pg_restore"),
    "paiement": ("la carte bancaire est prélevée deux fois si on clique vite", "clicking fast bills the credit card twice"),
    "traduction": ("home.title.welcome apparaît tel quel sur la page", "home.title.welcome is displayed as is on the page"),
    "droits": ("erreur 403 à l'écriture dans le stockage objet", "403 when writing to object storage"),
    "arrondi": ("0,1 + 0,2 ne fait pas 0,3 sur nos factures", "0.1 + 0.2 is not 0.3 on our bills"),
    "file_attente": ("un message empoisonné fait redémarrer le worker sans fin", "a poison message keeps crashing the worker"),
    "horloge": ("un serveur mal réglé juge les JWT pas encore valides", "one host thinks the JWT is not valid yet"),
    "menu": ("problème de z-index sur la liste de sélection", "z-index problem with the select list"),
    "tri": ("10 est placé avant 9 dans le tableau", "10 is listed before 9 in the table"),
    "formules": ("injection dans Excel par un champ libre", "Excel injection through a free text field"),
    "robots": ("Googlebot fausse nos statistiques", "Googlebot skews our analytics"),
    "signature": ("l'empreinte ne correspond plus car on touche au XML ensuite", "the digest no longer matches because we edit the XML afterwards"),
    "remise": ("un acheteur a combiné trois coupons", "a buyer combined three coupons"),
    "batterie": ("le GPS tourne en permanence et vide le mobile", "GPS runs all the time and kills the phone's charge"),
    "avatar": ("mon profil montre le visage d'un inconnu", "my profile shows a stranger's face"),
    "redirection": ("Google pointe encore vers les URL d'avant", "Google still points to the previous URLs"),
    "focus": ("le champ se désélectionne pendant que j'écris", "the text box deselects itself while I type"),
    "libelle": ("le motif du paiement est tronqué sur le relevé", "the payment reference is shortened on the bank statement"),
    "qr": ("le flashcode du dépliant ne se lit pas", "the code on the leaflet cannot be scanned"),
    "tva": ("un Belge paie 20 % comme un Français", "a buyer in Belgium is billed the French VAT"),
}  # fmt: skip


def _asked(notes, questions, column: int) -> list[tuple[str, str]]:
    return [(questions[key][column], key) for part in notes for key in part]


# family -> [(question, expected note key)], the first half before the second.
QUESTIONS: dict[str, list[tuple[str, str]]] = {
    "para_en": _asked(_ENGLISH_NOTES, _ENGLISH, 0),
    "cross_en_question": _asked(_FRENCH_NOTES, _FRENCH, 1),
    "para_fr": _asked(_FRENCH_NOTES, _FRENCH, 0),
    "cross_fr_question": _asked(_ENGLISH_NOTES, _ENGLISH, 1),
}

# No note answers these. Per half: five about software then five about anything
# else in English, and the same in French.
OFF_TOPIC: tuple[str, ...] = (
    "how do I configure the linter line length",
    "generate a GraphQL schema from Python classes",
    "which licence does this project use",
    "add dark mode to the settings page",
    "run the benchmark on an ARM machine",
    "how to prune an apple tree",
    "opening hours of the swimming pool",
    "learn to juggle with three balls",
    "best wood for a bookshelf",
    "how to descale a kettle",
    "comment lancer le profileur sur un module",
    "écrire un analyseur syntaxique pour Kotlin",
    "où se trouve la documentation de l'architecture",
    "publier une extension pour l'éditeur",
    "remplacer Redis par une table SQL",
    "comment faire une pâte à crêpes",
    "quelle taille de skis choisir",
    "arroser un cactus en hiver",
    "apprendre à nager à cinquante ans",
    "raviver la couleur d'un tapis",
    "convert the callbacks to async functions",
    "set up a debugger inside the editor",
    "name of the staging Kubernetes cluster",
    "write a plugin for the documentation site",
    "compare two JSON schemas",
    "how to knit a scarf",
    "when to repot an orchid",
    "history of the printing press",
    "fix a squeaky bicycle brake",
    "what to pack for a week at sea",
    "quel gestionnaire de paquets utiliser pour le front",
    "ajouter un type générique à cette classe",
    "comment nommer les branches",
    "générer des données de test aléatoires",
    "mesurer la couverture du code",
    "comment cirer un parquet ancien",
    "reconnaître le chant du merle",
    "préparer un marathon en trois mois",
    "quel thé boire le soir",
    "monter une tente sous la pluie",
)
