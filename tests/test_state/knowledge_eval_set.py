# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-27
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Invented notes and questions to measure knowledge recall. Every
#              note and question is made up. Each question names the one note
#              that answers it. A note carries three questions: in its own
#              words, as a paraphrase in the same language, and in the other
#              language (French for an English note, English for a French
#              one). The notes are cut in two halves, one to choose a threshold
#              and one to judge it, and no note serves both: each family holds
#              twenty questions per half. OFF_TOPIC questions have no answer in
#              the notes: they measure how often a ranking brings something
#              anyway, twenty per half. All of it was written before any result
#              of a model on it, so it is not fitted to one.

from __future__ import annotations

# The two halves of half().
CHOOSE, JUDGE = 0, 1

# key -> (title, tags, body, own words, paraphrase, question in French)
_ENGLISH: tuple[dict[str, tuple[str, ...]], ...] = (
    {
        "lock": (
            "Stale lock file after a crash",
            "lock,crash",
            "The server leaves owner.lock behind when it dies. Delete the file and start it again.",
            "stale lock file crash",
            "the daemon refuses to boot since it was killed",
            "le service ne redémarre pas après un plantage",
        ),
        "proxy": (
            "Proxy cuts long downloads",
            "network,proxy",
            "The corporate proxy closes a connection after 30 seconds. Pass --timeout 120.",
            "proxy cuts long downloads",
            "large files never finish transferring through the gateway",
            "les gros téléchargements s'interrompent derrière le proxy",
        ),
        "cache": (
            "Browser keeps the old bundle after a release",
            "frontend,cache",
            "index.html was served with a long max-age. Send no-cache for it.",
            "browser keeps old bundle",
            "customers still see yesterday's interface",
            "l'ancienne version reste affichée après la mise en ligne",
        ),
        "memory": (
            "Worker runs out of memory on large exports",
            "worker,memory",
            "The export loads every row at once. Stream the rows in batches of 500.",
            "worker out of memory large exports",
            "the background job is killed when the report is big",
            "le traitement s'arrête faute de mémoire quand l'extraction est volumineuse",
        ),
        "retry": (
            "Webhook deliveries are duplicated",
            "webhook,idempotency",
            "The sender retries when we answer late. Store the event id and skip repeats.",
            "webhook deliveries duplicated",
            "we receive the same notification twice",
            "les webhooks arrivent en double",
        ),
        "secret": (
            "Secret printed in the build log",
            "ci,security",
            "set -x echoed the variable. Turn tracing off around the login step and rotate the key.",
            "secret printed build log",
            "credentials leaked in the pipeline output",
            "un mot de passe apparaît en clair dans la sortie de l'intégration",
        ),
        "docker": (
            "Container image is three gigabytes",
            "docker,build",
            "The build stage was shipped. Copy only the artefacts into a slim final stage.",
            "container image three gigabytes",
            "our deployment artefact is far too heavy",
            "l'image du conteneur pèse beaucoup trop lourd",
        ),
        "pagination": (
            "List endpoint skips rows between pages",
            "api,pagination",
            "Offset pagination moves when rows are inserted. Page on the last seen id.",
            "list endpoint skips rows",
            "some records never show up when browsing results one screen at a time",
            "les lignes disparaissent d'une page à l'autre",
        ),
        "cors": (
            "Browser blocks the API call with a CORS error",
            "api,cors",
            "The preflight got no Access-Control-Allow-Origin header. Answer OPTIONS before the auth check.",
            "browser blocks API call CORS error",
            "the web page is not allowed to talk to our backend from another site",
            "le navigateur refuse l'appel entre deux origines différentes",
        ),
        "shallow": (
            "Version number is missing in the built package",
            "ci,release",
            "The checkout was shallow so no tag was visible. Fetch the full history before building.",
            "version number missing in built package",
            "the artefact we produced calls itself zero point zero",
            "le paquet construit n'a pas le bon numéro de version",
        ),
        "nplus1": (
            "Order page issues hundreds of queries",
            "database,performance",
            "Each line loaded its product separately. Load the products with a join.",
            "order page hundreds of queries",
            "one screen hits the database once for every item it lists",
            "la fiche de commande lance une requête par article",
        ),
        "apostrophe": (
            "Search returns nothing for words with apostrophes",
            "search,parsing",
            "The query string was split on the quote character. Escape it before building the full text query.",
            "search returns nothing apostrophes",
            "typing a name like O'Brien finds no results",
            "la recherche échoue dès qu'un mot contient une apostrophe",
        ),
        "cookie": (
            "Sign in loops forever in an embedded frame",
            "auth,browser",
            "The cookie had SameSite=Lax. Set SameSite=None and Secure for the embedded view.",
            "sign in loops embedded frame",
            "people are asked to log in again and again inside the widget",
            "la connexion tourne en rond quand la page est intégrée dans un autre site",
        ),
        "regex": (
            "One request pins a processor at full load",
            "performance,parsing",
            "A nested quantifier backtracks exponentially on long input. Rewrite the expression.",
            "request pins processor full load",
            "a certain text makes the server freeze while matching a pattern",
            "une seule requête fait monter le processeur à cent pour cent",
        ),
        "stampede": (
            "Database spikes when a popular key expires",
            "cache,database",
            "Every request rebuilt the value at once. Let one rebuild while the others wait.",
            "database spikes popular key expires",
            "everybody recomputes the same result at the same moment",
            "la base est saturée dès qu'une entrée très demandée expire",
        ),
        "symlink": (
            "Deploy script deletes files outside the target folder",
            "deploy,security",
            "rm followed a symbolic link. Resolve the path and refuse anything outside the release directory.",
            "deploy script deletes files outside target",
            "the cleanup step wiped data it should never have touched",
            "le script de déploiement a supprimé des fichiers hors de son dossier",
        ),
        "crlf": (
            "Shell script fails with bad interpreter",
            "shell,windows",
            "The file was saved with Windows line endings. Convert it to LF.",
            "shell script bad interpreter",
            "a program edited on a PC will not execute on Linux",
            "le script refuse de se lancer après avoir été modifié sous Windows",
        ),
        "flag": (
            "Hidden feature visible to everyone",
            "config,release",
            "The flag defaulted to on when the config service did not answer. Default to off.",
            "hidden feature visible to everyone",
            "something unreleased showed up for all our users during an outage",
            "une fonction pas encore annoncée est apparue chez tous les clients",
        ),
        "progress": (
            "Progress bar stuck at 99 percent",
            "frontend,upload",
            "The last chunk was counted before it was written. Report completion after the flush.",
            "progress bar stuck 99 percent",
            "the loading indicator never quite reaches the end",
            "la barre d'avancement reste bloquée juste avant la fin",
        ),
        "offline": (
            "Mobile app crashes when the network drops",
            "mobile,network",
            "The response was parsed without checking it arrived. Handle the offline error and show a retry button.",
            "mobile app crashes network drops",
            "the phone program closes by itself in a tunnel",
            "l'application sur téléphone plante dès qu'on perd la connexion",
        ),
    },
    {
        "token": (
            "Access token expired during push",
            "auth,git",
            "A 401 on push means the token is older than one hour. Ask for a new one.",
            "access token expired push",
            "sending my commits is suddenly refused as unauthorized after a while",
            "le jeton a expiré au moment de pousser",
        ),
        "migration": (
            "Database migration locks the orders table",
            "database,migration",
            "Adding an index without CONCURRENTLY blocks writes for minutes.",
            "database migration locks orders table",
            "the shop cannot save new purchases while the schema change runs",
            "la base bloque les écritures pendant la migration",
        ),
        "flaky": (
            "Flaky date test around midnight",
            "tests,time",
            "The test compares today's date computed twice. Freeze the clock.",
            "flaky date test midnight",
            "an assertion fails only late at night",
            "un contrôle automatique échoue seulement quand il tourne très tard",
        ),
        "encoding": (
            "CSV import mangles accented names",
            "import,encoding",
            "Spreadsheets save CSV as cp1252. Detect the encoding before decoding.",
            "csv import accented names",
            "strange characters appear instead of é after upload",
            "les accents sont abîmés à l'import d'un tableur",
        ),
        "dns": (
            "New hostname does not resolve for some users",
            "dns,network",
            "Negative answers are cached for the SOA minimum. Create the record before announcing it.",
            "new hostname does not resolve",
            "a freshly added domain cannot be reached by part of the visitors",
            "le nouveau nom de domaine reste introuvable chez certaines personnes",
        ),
        "timezone": (
            "Reports show sales on the wrong day",
            "reporting,time",
            "Timestamps were grouped in UTC. Convert to the shop's time zone before truncating.",
            "reports show sales on wrong day",
            "revenue attributed to the previous date",
            "les ventes sont comptées le mauvais jour",
        ),
        "pool": (
            "Connection pool exhausted under load",
            "database,pool",
            "Sessions were not closed on error. Use a context manager for each request.",
            "connection pool exhausted",
            "requests hang waiting for a free database handle",
            "l'application manque de connexions disponibles quand le trafic monte",
        ),
        "rename": (
            "Old mobile clients broke after a field was renamed",
            "api,compatibility",
            "Released apps still read the former name. Send both names until they have updated.",
            "old mobile clients broke field renamed",
            "people who never update the app lost data after we changed the response",
            "les anciennes versions de l'application ne lisent plus un champ renommé",
        ),
        "autoscale": (
            "Autoscaling never adds instances",
            "infra,scaling",
            "The threshold watched processor use while the work waited on the network. Scale on concurrent requests.",
            "autoscaling never adds instances",
            "traffic climbs but we keep running a single server",
            "le nombre de serveurs n'augmente pas malgré l'affluence",
        ),
        "probe": (
            "Health check kills instances during startup",
            "infra,deploy",
            "The probe started before the models were loaded. Raise the initial delay.",
            "health check kills instances startup",
            "new containers get shot down before they are ready",
            "les nouvelles instances sont arrêtées avant d'avoir fini de démarrer",
        ),
        "terraform": (
            "Terraform wants to recreate the database",
            "infra,terraform",
            "A renamed resource looks like a delete and a create. Add a moved block before applying.",
            "terraform wants to recreate database",
            "the plan proposes destroying our data store after a simple rename",
            "le plan d'infrastructure veut détruire puis recréer la base",
        ),
        "pinning": (
            "Dependency update broke the build overnight",
            "deps,build",
            "A version was not pinned and a new major came out. Commit the lock file.",
            "dependency update broke build overnight",
            "nothing changed on our side yet compilation started failing this morning",
            "une bibliothèque mise à jour toute seule a cassé la construction",
        ),
        "rotation": (
            "Photos are rotated sideways after upload",
            "images,upload",
            "The orientation tag was dropped when resizing. Apply it to the pixels before stripping metadata.",
            "photos rotated sideways after upload",
            "pictures taken on a phone come out lying on their side",
            "les clichés envoyés apparaissent couchés",
        ),
        "autocomplete": (
            "Autocomplete shows results for an older query",
            "frontend,search",
            "Slow answers arrived after newer ones. Cancel the previous request or check its sequence number.",
            "autocomplete results for older query",
            "suggestions do not match what is currently typed",
            "les propositions de saisie correspondent à une frappe précédente",
        ),
        "charts": (
            "Charts are missing from the printed report",
            "reporting,export",
            "The page was captured before the drawing finished. Wait for the render event before exporting.",
            "charts missing from printed report",
            "graphs come out empty in the exported document",
            "les graphiques sont absents du document imprimé",
        ),
        "ratelimit": (
            "Rate limiter blocks the whole office",
            "api,limits",
            "It counted by public address, which many people share. Count by account.",
            "rate limiter blocks whole office",
            "everyone in one building is refused as soon as a colleague is busy",
            "tous les collègues d'un même bureau sont bloqués pour trop de requêtes",
        ),
        "dialog": (
            "Keyboard users cannot close the dialog",
            "frontend,accessibility",
            "The close button was a div. Use a real button and handle Escape.",
            "keyboard users cannot close dialog",
            "without a mouse there is no way out of the popup",
            "impossible de fermer la boîte de dialogue au clavier",
        ),
        "replica": (
            "Read replica shows data from a few seconds ago",
            "database,replication",
            "Replication lags. Read from the primary right after a write.",
            "read replica shows data from seconds ago",
            "what I just saved is not there when the page reloads",
            "une modification récente n'apparaît pas tout de suite à la lecture",
        ),
        "envleak": (
            "Test suite passes alone but fails together",
            "tests,isolation",
            "One test left an environment variable set. Restore it after each test.",
            "tests pass alone fail together",
            "running everything at once turns green checks red",
            "les essais réussissent un par un mais échouent en série",
        ),
        "spaces": (
            "File names with spaces break the batch script",
            "shell,files",
            "The variable was not quoted. Quote every expansion.",
            "file names with spaces break batch script",
            "a document called final version dot txt is treated as two files",
            "un espace dans le nom d'un fichier fait échouer le traitement",
        ),
    },
)

# key -> (title, tags, body, own words, paraphrase, question in English)
_FRENCH: tuple[dict[str, tuple[str, ...]], ...] = (
    {
        "lenteur": (
            "Page d'accueil lente au premier chargement",
            "frontend,performance",
            "Les images ne sont pas redimensionnées. Servir des vignettes et charger le reste plus tard.",
            "page d'accueil lente",
            "le site met trop de temps à s'afficher à la première visite",
            "the landing page takes forever to load",
        ),
        "courriel": (
            "Les courriels de confirmation arrivent en indésirables",
            "courriel,dns",
            "Il manquait la signature DKIM du domaine d'envoi.",
            "courriels de confirmation indésirables",
            "nos messages finissent dans le spam des clients",
            "emails landing in the junk folder",
        ),
        "certificat": (
            "Certificat TLS expiré sur l'environnement de test",
            "tls,certificat",
            "Le renouvellement automatique n'était pas branché sur ce domaine.",
            "certificat TLS expiré",
            "le navigateur signale une connexion non sécurisée en préproduction",
            "the staging site shows a security warning about its certificate",
        ),
        "quota": (
            "Quota d'envoi de SMS dépassé",
            "sms,quota",
            "Une boucle de relance envoyait le même message sans limite. Borner à trois essais.",
            "quota SMS dépassé",
            "les téléphones ne reçoivent plus rien parce qu'on a trop envoyé",
            "text messages limit exceeded",
        ),
        "fusion": (
            "Fusion de branches qui efface une correction",
            "git,fusion",
            "La résolution de conflit a gardé l'ancienne version. Relire le diff après fusion.",
            "fusion de branches efface une correction",
            "un bogue déjà réparé est revenu après avoir réuni le travail de deux personnes",
            "a fix disappeared after merging two branches",
        ),
        "session": (
            "Utilisateurs déconnectés à chaque déploiement",
            "auth,deploiement",
            "La clé de signature des sessions était régénérée au démarrage. La garder en secret stable.",
            "utilisateurs déconnectés déploiement",
            "tout le monde doit se reconnecter après une mise en ligne",
            "everyone gets logged out whenever we ship",
        ),
        "majuscules": (
            "Connexion impossible selon la casse de l'adresse",
            "auth,donnees",
            "Les adresses étaient comparées telles quelles. Les mettre en minuscules à l'écriture.",
            "connexion impossible casse de l'adresse",
            "le mot de passe est bon mais l'accès échoue avec des capitales",
            "sign in fails when the address is typed with capital letters",
        ),
        "disque": (
            "Disque plein à cause des journaux",
            "exploitation,journaux",
            "La rotation n'était pas configurée. Limiter la taille et garder sept jours.",
            "disque plein journaux",
            "le serveur n'a plus de place à cause des traces",
            "the machine ran out of storage because of logs",
        ),
        "saisie": (
            "Le formulaire perd la saisie au retour en arrière",
            "frontend,formulaire",
            "L'état était gardé dans le composant détruit. Le conserver dans le magasin de l'application.",
            "formulaire perd la saisie retour arrière",
            "tout ce que j'avais tapé est effacé quand je reviens à l'étape précédente",
            "the form is emptied when going back a step",
        ),
        "formatdate": (
            "Les dates s'affichent au format américain",
            "i18n,dates",
            "La langue n'était pas transmise au formateur. Passer celle de l'utilisateur.",
            "dates au format américain",
            "le mois et le jour semblent inversés à l'écran",
            "dates are shown month first to our European users",
        ),
        "zero": (
            "Le numéro de téléphone perd son zéro initial",
            "base,donnees",
            "La colonne était un entier. La stocker comme du texte.",
            "numéro de téléphone perd le zéro initial",
            "les contacts enregistrés commencent directement par le six",
            "the leading digit of phone numbers gets dropped",
        ),
        "reinitialisation": (
            "Le lien de réinitialisation est déjà utilisé quand on clique",
            "auth,courriel",
            "L'antivirus de messagerie ouvrait le lien avant la personne. Demander une confirmation sur la page.",
            "lien de réinitialisation déjà utilisé",
            "impossible de changer son mot de passe, le courrier reçu est annoncé périmé",
            "the password reset link says it was already used",
        ),
        "carte": (
            "La carte n'apparaît pas sur la page des magasins",
            "frontend,carte",
            "La clé d'API était limitée à un autre domaine. Ajouter le domaine à la restriction.",
            "carte n'apparaît pas page des magasins",
            "un rectangle gris remplace le plan des boutiques",
            "the map does not show on the store locator",
        ),
        "notification": (
            "Les notifications cessent après réinstallation de l'application",
            "mobile,notifications",
            "L'identifiant de l'appareil avait changé. L'enregistrer à chaque ouverture.",
            "notifications cessent après réinstallation",
            "les alertes ne sonnent plus depuis qu'on a remis le logiciel sur le téléphone",
            "push alerts stop arriving once the app is installed again",
        ),
        "panier": (
            "Le panier se vide quand on change de langue",
            "boutique,i18n",
            "La langue faisait partie de la clé du panier. Utiliser seulement le compte.",
            "panier se vide changement de langue",
            "les articles choisis s'évaporent en passant à l'anglais",
            "the shopping cart is emptied after switching language",
        ),
        "video": (
            "La vidéo ne démarre pas sur certains navigateurs",
            "media,navigateur",
            "Le fichier était encodé en HEVC. Publier aussi une version H.264.",
            "vidéo ne démarre pas certains navigateurs",
            "le film reste noir chez une partie du public",
            "the clip will not play in some browsers",
        ),
        "stock": (
            "Les stocks deviennent négatifs pendant les soldes",
            "boutique,concurrence",
            "Deux commandes lisaient la même quantité avant de la réduire. Décrémenter dans une seule requête conditionnelle.",
            "stocks négatifs pendant les soldes",
            "on a vendu plus d'exemplaires qu'il n'y en avait en réserve",
            "we oversold items during the sales rush",
        ),
        "compta": (
            "Le rapport comptable prend vingt minutes",
            "compta,performance",
            "La requête parcourait toute la table. Ajouter un index sur la date de facture.",
            "rapport comptable vingt minutes",
            "le service financier attend une éternité pour son bilan",
            "the accounting summary is painfully slow to generate",
        ),
        "depart": (
            "Un ancien employé a encore accès à l'outil",
            "securite,comptes",
            "La suppression dans l'annuaire ne fermait pas ses sessions. Les révoquer en même temps.",
            "ancien employé a encore accès",
            "quelqu'un qui a quitté l'entreprise pouvait toujours entrer",
            "a former colleague can still get into the tool",
        ),
        "piecejointe": (
            "Les pièces jointes trop lourdes disparaissent sans message",
            "courriel,limites",
            "Le serveur les écartait en silence. Afficher une erreur avant l'envoi.",
            "pièces jointes trop lourdes disparaissent",
            "le document volumineux ajouté au message n'arrive jamais et rien ne le signale",
            "big attachments vanish without any warning",
        ),
    },
    {
        "sauvegarde": (
            "Restauration de sauvegarde incomplète",
            "base,sauvegarde",
            "Le dump ignore les grands objets sans l'option dédiée. Vérifier par une restauration d'essai.",
            "restauration de sauvegarde incomplète",
            "des données manquent après avoir remonté la copie",
            "files are missing after restoring the backup",
        ),
        "paiement": (
            "Double débit lors d'un paiement",
            "paiement,idempotence",
            "Le bouton restait actif pendant l'appel. Ajouter une clé d'idempotence côté serveur.",
            "double débit paiement",
            "un client a été facturé deux fois",
            "charged twice for one order",
        ),
        "traduction": (
            "Clés de traduction affichées à l'écran",
            "i18n,frontend",
            "La clé manque dans le fichier anglais. Un contrôle compare les deux fichiers.",
            "clés de traduction affichées",
            "on voit des identifiants techniques à la place du texte",
            "untranslated keys shown in the interface",
        ),
        "droits": (
            "Permission refusée au dépôt d'un fichier",
            "stockage,droits",
            "Le compte de service avait le droit de lire mais pas d'écrire dans le compartiment.",
            "permission refusée dépôt fichier",
            "impossible d'envoyer un document vers le bucket",
            "upload denied for lack of rights",
        ),
        "arrondi": (
            "Total de facture faux d'un centime",
            "facture,calcul",
            "Des montants en flottants s'additionnaient mal. Compter en centimes entiers.",
            "total de facture faux centime",
            "la somme affichée diffère légèrement de l'addition des lignes",
            "the invoice total is off by one cent",
        ),
        "file_attente": (
            "Tâches bloquées dans la file d'attente",
            "file,worker",
            "Un message mal formé faisait tomber le consommateur en boucle. L'envoyer en file morte.",
            "tâches bloquées file d'attente",
            "plus aucun traitement en arrière-plan n'avance",
            "jobs stuck in the queue",
        ),
        "horloge": (
            "Jetons rejetés sur une seule machine",
            "auth,horloge",
            "Son horloge avançait de deux minutes. Activer la synchronisation de l'heure.",
            "jetons rejetés sur une seule machine",
            "un seul ordinateur refuse toutes les identifications à cause de son heure",
            "one server rejects every login token",
        ),
        "menu": (
            "Le menu déroulant passe derrière la fenêtre",
            "frontend,affichage",
            "L'ordre d'empilement était trop bas. Monter l'élément au niveau du corps de la page.",
            "menu déroulant passe derrière la fenêtre",
            "la liste de choix est cachée sous la boîte ouverte",
            "the dropdown is hidden behind the modal",
        ),
        "tri": (
            "Le tri des prix met cent avant vingt",
            "boutique,donnees",
            "Les montants étaient triés comme du texte. Les convertir en nombres.",
            "tri des prix cent avant vingt",
            "les articles ne sont pas classés du moins cher au plus cher",
            "sorting by price puts one hundred ahead of twenty",
        ),
        "formules": (
            "Une cellule exportée est exécutée comme une formule",
            "export,securite",
            "Un texte commençant par égal était interprété. Le préfixer d'une apostrophe.",
            "cellule exportée exécutée comme formule",
            "ouvrir le tableur téléchargé lance un calcul glissé par un visiteur",
            "a spreadsheet export lets users inject formulas",
        ),
        "robots": (
            "Le compteur de visiteurs compte les robots",
            "statistiques,trafic",
            "Aucun filtre sur l'agent. Écarter les robots connus.",
            "compteur de visiteurs compte les robots",
            "la fréquentation annoncée est gonflée par des programmes automatiques",
            "our audience figures include crawlers",
        ),
        "signature": (
            "La banque refuse le fichier signé",
            "banque,signature",
            "Le fichier était modifié après la signature. Signer en dernier.",
            "banque refuse le fichier signé",
            "l'établissement rejette notre envoi en disant qu'il a été altéré",
            "the bank says our signed document is invalid",
        ),
        "remise": (
            "Les remises se cumulent sur une même commande",
            "boutique,promotion",
            "Chaque code était appliqué sans regarder les autres. N'en garder qu'un.",
            "remises se cumulent sur une commande",
            "quelqu'un a payé presque rien en ajoutant plusieurs coupons",
            "several discount codes can be stacked",
        ),
        "batterie": (
            "L'application vide la batterie en arrière-plan",
            "mobile,energie",
            "La position était demandée toutes les secondes. Espacer les relevés.",
            "application vide la batterie en arrière-plan",
            "le téléphone chauffe et s'éteint tôt alors qu'on ne s'en sert pas",
            "the app drains the phone even when closed",
        ),
        "avatar": (
            "Les photos de profil se mélangent entre comptes",
            "cache,comptes",
            "La clé de cache ne contenait pas l'identifiant du compte.",
            "photos de profil mélangées entre comptes",
            "je vois le portrait d'une autre personne à la place du mien",
            "users see someone else's picture",
        ),
        "redirection": (
            "La page d'aide renvoie une erreur 404 après le renommage",
            "docs,liens",
            "Les anciens liens n'étaient pas redirigés. Ajouter une redirection permanente.",
            "page d'aide erreur 404 renommage",
            "les adresses enregistrées en favori ne mènent plus nulle part",
            "old help links are broken since we renamed things",
        ),
        "focus": (
            "Le champ de recherche perd le curseur à chaque lettre",
            "frontend,saisie",
            "La liste recréait le champ. Donner une clé stable au composant.",
            "champ de recherche perd le curseur",
            "il faut recliquer après chaque caractère tapé",
            "the input loses focus on every keystroke",
        ),
        "libelle": (
            "Les virements partent avec un libellé tronqué",
            "banque,virement",
            "La banque limite le champ à 35 caractères. Raccourcir avant l'envoi.",
            "virements libellé tronqué",
            "la référence du transfert arrive coupée chez le bénéficiaire",
            "the transfer description is cut off",
        ),
        "qr": (
            "Les codes QR imprimés sont illisibles",
            "impression,qr",
            "La marge blanche manquait autour du code. Garder la zone de silence.",
            "codes QR imprimés illisibles",
            "les appareils n'arrivent pas à scanner le carré sur l'affiche",
            "phones cannot read the printed barcode square",
        ),
        "tva": (
            "La taxe est fausse pour les clients étrangers",
            "facture,taxe",
            "Le taux dépendait du pays du vendeur. Lire l'adresse de livraison.",
            "taxe fausse clients étrangers",
            "les acheteurs d'un autre pays se voient appliquer notre taux",
            "foreign customers are charged the wrong sales tax",
        ),
    },
)

# Near misses, no question points at them.
_NEAR_MISSES: dict[str, tuple[str, str, str]] = {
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

# key -> (title, tags, body), every note of the store the questions are asked to.
NOTES: dict[str, tuple[str, str, str]] = {
    **{
        key: (entry[0], entry[1], entry[2])
        for halves in (_ENGLISH, _FRENCH)
        for notes in halves
        for key, entry in notes.items()
    },
    **_NEAR_MISSES,
}


def _asked(halves, column: int) -> list[tuple[str, str]]:
    return [(entry[column], key) for notes in halves for key, entry in notes.items()]


# family -> [(question, expected note key)], the first half before the second.
QUESTIONS: dict[str, list[tuple[str, str]]] = {
    "exact_en": _asked(_ENGLISH, 3),
    "exact_fr": _asked(_FRENCH, 3),
    "para_en": _asked(_ENGLISH, 4),
    "para_fr": _asked(_FRENCH, 4),
    "cross_fr_question": _asked(_ENGLISH, 5),
    "cross_en_question": _asked(_FRENCH, 5),
}

# No note answers these. Per half, ten in English then ten in French.
_OFF_ENGLISH: tuple[tuple[str, ...], ...] = (
    (
        "how do I bake sourdough bread",
        "best hiking trails near the coast",
        "tune an acoustic guitar by ear",
        "water requirements for tomato plants",
        "rules of chess castling",
        "choosing a mattress for back pain",
        "how to remove a wine stain from a carpet",
        "which birds migrate in autumn",
        "stretching before a long run",
        "how to fold a paper crane",
    ),
    (
        "how long to boil an egg",
        "which telescope for a beginner",
        "planting bulbs before the frost",
        "scoring rules in volleyball",
        "repairing a leaking kitchen tap",
        "best season to visit a volcano",
        "training a puppy to sit",
        "making candles at home",
        "what to read about ancient Rome",
        "how to sharpen a kitchen knife",
    ),
)
_OFF_FRENCH: tuple[tuple[str, ...], ...] = (
    (
        "recette de la tarte aux pommes",
        "horaires des marées pour la pêche",
        "comment tailler un rosier en hiver",
        "règles du jeu de dames",
        "quel vélo choisir pour la montagne",
        "apprendre le piano à l'âge adulte",
        "comment détacher une nappe en lin",
        "quels champignons ramasser en forêt",
        "faire pousser du basilic sur un balcon",
        "les étapes pour repeindre un volet",
    ),
    (
        "comment monter des blancs en neige",
        "quelle laine pour tricoter un bonnet",
        "entretenir une planche à découper en bois",
        "observer les étoiles filantes en été",
        "préparer un sac pour une randonnée",
        "choisir un parfum pour un cadeau",
        "dresser une table pour un anniversaire",
        "soigner un bonsaï qui perd ses feuilles",
        "quel fromage servir avec du raisin",
        "réparer une chaise qui grince",
    ),
)

OFF_TOPIC: tuple[str, ...] = tuple(
    question
    for number in (CHOOSE, JUDGE)
    for question in _OFF_ENGLISH[number] + _OFF_FRENCH[number]
)


def half(cases, number: int):
    """The first or the second half of a family or of OFF_TOPIC, both built in
    that order. CHOOSE picks a threshold, JUDGE says whether it holds."""
    size = len(cases) // 2
    return cases[number * size : (number + 1) * size]
