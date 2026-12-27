# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-27
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Invented notes and questions to measure knowledge recall. Every
#              note and question is made up. Each question names the one note
#              that answers it. Twelve questions in each family for the note's
#              own words (English, French) and for a paraphrase in the same
#              language (English, French), six in each for a question asked in
#              the other language (in French, in English). The set
#              was written before the ranking it measures, so it is not fitted
#              to it. OFF_TOPIC questions have no answer in the notes: they
#              measure how often a ranking brings something anyway. half() cuts
#              each family in two fixed halves, one to choose a threshold and
#              one to judge it, both written before any measure with a model.

from __future__ import annotations

# key -> (title, tags, body)
NOTES: dict[str, tuple[str, str, str]] = {
    "lock": (
        "Stale lock file after a crash",
        "lock,crash",
        "The server leaves owner.lock behind when it dies. Delete the file and start it again.",
    ),
    "token": (
        "Access token expired during push",
        "auth,git",
        "A 401 on push means the token is older than one hour. Ask for a new one.",
    ),
    "proxy": (
        "Proxy cuts long downloads",
        "network,proxy",
        "The corporate proxy closes a connection after 30 seconds. Pass --timeout 120.",
    ),
    "migration": (
        "Database migration locks the orders table",
        "database,migration",
        "Adding an index without CONCURRENTLY blocks writes for minutes.",
    ),
    "cache": (
        "Browser keeps the old bundle after a release",
        "frontend,cache",
        "index.html was served with a long max-age. Send no-cache for it.",
    ),
    "flaky": (
        "Flaky date test around midnight",
        "tests,time",
        "The test compares today's date computed twice. Freeze the clock.",
    ),
    "memory": (
        "Worker runs out of memory on large exports",
        "worker,memory",
        "The export loads every row at once. Stream the rows in batches of 500.",
    ),
    "encoding": (
        "CSV import mangles accented names",
        "import,encoding",
        "Spreadsheets save CSV as cp1252. Detect the encoding before decoding.",
    ),
    "retry": (
        "Webhook deliveries are duplicated",
        "webhook,idempotency",
        "The sender retries when we answer late. Store the event id and skip repeats.",
    ),
    "dns": (
        "New hostname does not resolve for some users",
        "dns,network",
        "Negative answers are cached for the SOA minimum. Create the record before announcing it.",
    ),
    "secret": (
        "Secret printed in the build log",
        "ci,security",
        "set -x echoed the variable. Turn tracing off around the login step and rotate the key.",
    ),
    "timezone": (
        "Reports show sales on the wrong day",
        "reporting,time",
        "Timestamps were grouped in UTC. Convert to the shop's time zone before truncating.",
    ),
    "docker": (
        "Container image is three gigabytes",
        "docker,build",
        "The build stage was shipped. Copy only the artefacts into a slim final stage.",
    ),
    "pool": (
        "Connection pool exhausted under load",
        "database,pool",
        "Sessions were not closed on error. Use a context manager for each request.",
    ),
    "pagination": (
        "List endpoint skips rows between pages",
        "api,pagination",
        "Offset pagination moves when rows are inserted. Page on the last seen id.",
    ),
    "lenteur": (
        "Page d'accueil lente au premier chargement",
        "frontend,performance",
        "Les images ne sont pas redimensionnées. Servir des vignettes et charger le reste plus tard.",
    ),
    "sauvegarde": (
        "Restauration de sauvegarde incomplète",
        "base,sauvegarde",
        "Le dump ignore les grands objets sans l'option dédiée. Vérifier par une restauration d'essai.",
    ),
    "courriel": (
        "Les courriels de confirmation arrivent en indésirables",
        "courriel,dns",
        "Il manquait la signature DKIM du domaine d'envoi.",
    ),
    "paiement": (
        "Double débit lors d'un paiement",
        "paiement,idempotence",
        "Le bouton restait actif pendant l'appel. Ajouter une clé d'idempotence côté serveur.",
    ),
    "certificat": (
        "Certificat TLS expiré sur l'environnement de test",
        "tls,certificat",
        "Le renouvellement automatique n'était pas branché sur ce domaine.",
    ),
    "traduction": (
        "Clés de traduction affichées à l'écran",
        "i18n,frontend",
        "La clé manque dans le fichier anglais. Un contrôle compare les deux fichiers.",
    ),
    "quota": (
        "Quota d'envoi de SMS dépassé",
        "sms,quota",
        "Une boucle de relance envoyait le même message sans limite. Borner à trois essais.",
    ),
    "droits": (
        "Permission refusée au dépôt d'un fichier",
        "stockage,droits",
        "Le compte de service avait le droit de lire mais pas d'écrire dans le compartiment.",
    ),
    "fusion": (
        "Fusion de branches qui efface une correction",
        "git,fusion",
        "La résolution de conflit a gardé l'ancienne version. Relire le diff après fusion.",
    ),
    "arrondi": (
        "Total de facture faux d'un centime",
        "facture,calcul",
        "Des montants en flottants s'additionnaient mal. Compter en centimes entiers.",
    ),
    "session": (
        "Utilisateurs déconnectés à chaque déploiement",
        "auth,deploiement",
        "La clé de signature des sessions était régénérée au démarrage. La garder en secret stable.",
    ),
    "file_attente": (
        "Tâches bloquées dans la file d'attente",
        "file,worker",
        "Un message mal formé faisait tomber le consommateur en boucle. L'envoyer en file morte.",
    ),
    "majuscules": (
        "Connexion impossible selon la casse de l'adresse",
        "auth,donnees",
        "Les adresses étaient comparées telles quelles. Les mettre en minuscules à l'écriture.",
    ),
    "horloge": (
        "Jetons rejetés sur une seule machine",
        "auth,horloge",
        "Son horloge avançait de deux minutes. Activer la synchronisation de l'heure.",
    ),
    "disque": (
        "Disque plein à cause des journaux",
        "exploitation,journaux",
        "La rotation n'était pas configurée. Limiter la taille et garder sept jours.",
    ),
    # Near misses, no question points at them.
    "d_lock": (
        "Lock order between two queues",
        "concurrency,lock",
        "Always take the billing queue before the mail queue.",
    ),
    "d_token": (
        "Design tokens drive the theme colours",
        "frontend,design",
        "Change the palette in the token file, never in a component.",
    ),
    "d_proxy": (
        "Development proxy for the API",
        "frontend,proxy",
        "The dev server forwards /api to the local backend.",
    ),
    "d_index": (
        "Search index rebuilt nightly",
        "search,index",
        "The rebuild runs at 2 am and takes twenty minutes.",
    ),
    "d_release": (
        "Release notes are written in the changelog",
        "release,docs",
        "Every pull request adds its line under Unreleased.",
    ),
    "d_test": (
        "Browser tests need a seeded account",
        "tests,e2e",
        "The seed script creates one buyer and one seller.",
    ),
    "d_export": (
        "Exports are named after the month",
        "export,naming",
        "Files follow sales-YYYY-MM.csv.",
    ),
    "d_image": (
        "Base images are pinned by digest",
        "docker,ci",
        "A weekly job proposes the new digest.",
    ),
    "d_page": (
        "Pages de l'aide en deux langues",
        "docs,i18n",
        "Chaque page existe en français et en anglais.",
    ),
    "d_facture": (
        "Numérotation des factures sans trou",
        "facture,compta",
        "La séquence est réservée au moment de l'émission.",
    ),
    "d_sauvegarde": (
        "Sauvegardes conservées trente jours",
        "sauvegarde,retention",
        "Au-delà elles sont supprimées automatiquement.",
    ),
    "d_journal": (
        "Format des journaux applicatifs",
        "journaux,format",
        "Une ligne JSON par événement, sans donnée personnelle.",
    ),
}

# family -> [(question, expected note key)]
QUESTIONS: dict[str, list[tuple[str, str]]] = {
    "exact_en": [
        ("stale lock file crash", "lock"),
        ("access token expired push", "token"),
        ("proxy cuts long downloads", "proxy"),
        ("database migration locks orders table", "migration"),
        ("browser keeps old bundle", "cache"),
        ("flaky date test midnight", "flaky"),
        ("worker out of memory large exports", "memory"),
        ("csv import accented names", "encoding"),
        ("webhook deliveries duplicated", "retry"),
        ("secret printed build log", "secret"),
        ("connection pool exhausted", "pool"),
        ("list endpoint skips rows", "pagination"),
    ],
    "exact_fr": [
        ("page d'accueil lente", "lenteur"),
        ("restauration de sauvegarde incomplète", "sauvegarde"),
        ("courriels de confirmation indésirables", "courriel"),
        ("double débit paiement", "paiement"),
        ("certificat TLS expiré", "certificat"),
        ("clés de traduction affichées", "traduction"),
        ("quota SMS dépassé", "quota"),
        ("permission refusée dépôt fichier", "droits"),
        ("total de facture faux centime", "arrondi"),
        ("utilisateurs déconnectés déploiement", "session"),
        ("tâches bloquées file d'attente", "file_attente"),
        ("disque plein journaux", "disque"),
    ],
    "para_en": [
        ("the daemon refuses to boot since it was killed", "lock"),
        ("large files never finish transferring through the gateway", "proxy"),
        ("customers still see yesterday's interface", "cache"),
        ("an assertion fails only late at night", "flaky"),
        ("the background job is killed when the report is big", "memory"),
        ("strange characters appear instead of é after upload", "encoding"),
        ("we receive the same notification twice", "retry"),
        ("a freshly added domain cannot be reached by part of the visitors", "dns"),
        ("credentials leaked in the pipeline output", "secret"),
        ("revenue attributed to the previous date", "timezone"),
        ("our deployment artefact is far too heavy", "docker"),
        ("requests hang waiting for a free database handle", "pool"),
    ],
    "para_fr": [
        ("le site met trop de temps à s'afficher à la première visite", "lenteur"),
        ("des données manquent après avoir remonté la copie", "sauvegarde"),
        ("nos messages finissent dans le spam des clients", "courriel"),
        ("un client a été facturé deux fois", "paiement"),
        (
            "le navigateur signale une connexion non sécurisée en préproduction",
            "certificat",
        ),
        ("on voit des identifiants techniques à la place du texte", "traduction"),
        ("impossible d'envoyer un document vers le bucket", "droits"),
        ("la somme affichée diffère légèrement de l'addition des lignes", "arrondi"),
        ("tout le monde doit se reconnecter après une mise en ligne", "session"),
        ("plus aucun traitement en arrière-plan n'avance", "file_attente"),
        (
            "le mot de passe est bon mais l'accès échoue avec des capitales",
            "majuscules",
        ),
        ("le serveur n'a plus de place à cause des traces", "disque"),
    ],
    "cross_fr_question": [
        ("le service ne redémarre pas après un plantage", "lock"),
        ("le jeton a expiré au moment de pousser", "token"),
        ("la base bloque les écritures pendant la migration", "migration"),
        ("les webhooks arrivent en double", "retry"),
        ("les lignes disparaissent d'une page à l'autre", "pagination"),
        ("les ventes sont comptées le mauvais jour", "timezone"),
    ],
    "cross_en_question": [
        ("emails landing in the junk folder", "courriel"),
        ("charged twice for one order", "paiement"),
        ("untranslated keys shown in the interface", "traduction"),
        ("text messages limit exceeded", "quota"),
        ("jobs stuck in the queue", "file_attente"),
        ("one server rejects every login token", "horloge"),
    ],
}

# No note answers these.
OFF_TOPIC: tuple[str, ...] = (
    "how do I bake sourdough bread",
    "best hiking trails near the coast",
    "tune an acoustic guitar by ear",
    "water requirements for tomato plants",
    "rules of chess castling",
    "choosing a mattress for back pain",
    "recette de la tarte aux pommes",
    "horaires des marées pour la pêche",
    "comment tailler un rosier en hiver",
    "règles du jeu de dames",
    "quel vélo choisir pour la montagne",
    "apprendre le piano à l'âge adulte",
    "how long to boil an egg",
    "which telescope for a beginner",
    "planting bulbs before the frost",
    "scoring rules in volleyball",
    "repairing a leaking kitchen tap",
    "best season to visit a volcano",
    "comment monter des blancs en neige",
    "quelle laine pour tricoter un bonnet",
    "entretenir une planche à découper en bois",
    "observer les étoiles filantes en été",
    "préparer un sac pour une randonnée",
    "choisir un parfum pour un cadeau",
)

# The two halves of half().
CHOOSE, JUDGE = 0, 1


def half(cases, number: int):
    """Every other case of a family, so both halves hold every family and both
    languages. CHOOSE picks a threshold, JUDGE says whether it holds."""
    return cases[number::2]
