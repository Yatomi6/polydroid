# PolyDroid — Limites techniques, isolation et rotation des identifiants

> Notes historiques sur le moteur de PolyDroid 1.0.0 — dernière révision : 22 décembre 2026.
> Environnement de développement : Omarchy 4.5.0, noyau Linux 7.2.15-1-omarchy, Waydroid 1.6.3, LXC 7.0.0, Python 3.14.8.

PolyDroid est un gestionnaire multi-instance pour **Waydroid**. Il s'appuie uniquement sur les mécanismes publics de Waydroid et de Linux. Ce document explique ce que PolyDroid isole réellement, ce qu'il partage malgré tout, ce que la rotation des identifiants change — et pourquoi la promesse « rendre les instances impossibles à relier » ne peut pas être tenue honnêtement.

## Sommaire

1. [Isolation : un /data par instance, une seule session](#isolation)
2. [Rotation des identifiants : ce qui change réellement](#rotation)
3. [Pourquoi « impossibles à relier » ne peut pas être garanti](#relier)
4. [Notifications Omarchy : silence temporaire et restauration](#notifications)
5. [Sauvegardes : ce qui est copié, ce qui ne l'est pas](#backups)
6. [Assistant privilégié : un rôle root volontairement étroit](#assistant)
7. [Vérifications effectuées et non effectuées](#verifications)
8. [Sources et références](#sources)

---

<a id="isolation"></a>
## 1. Isolation : un `/data` par instance, une seule session

Waydroid 1.6.3 **n'a pas de fonction multi-instance officielle**. À la date de rédaction (décembre 2026), la demande upstream (issue #566) et la proposition de refonte multi-instance (PR #2501) ne sont pas intégrées à la version 1.6.3. Waydroid ne gère qu'un conteneur LXC et qu'une session à la fois.

PolyDroid ne modifie pas Waydroid et n'utilise pas de fork. Pour chaque instance, il lance la commande officielle :

```text
XDG_DATA_HOME=<polydroid>/instances/<id>/xdg waydroid session start
```

Waydroid monte alors `<instance>/xdg/waydroid/data` comme dossier `/data` Android dans son conteneur. Tout ce que les applications stockent — bases de données, comptes, réglages, fichiers internes, caches — reste dans ce dossier et n'est jamais partagé avec une autre instance. Les commandes de gestion des applications (`waydroid app list`, `install`, `launch`, `remove`) sont exécutées avec le même `XDG_DATA_HOME`, ce qui garantit qu'elles s'adressent au bon `/data`.

### Conséquence : une seule instance active à la fois

- Démarrer une instance quand une autre est active demande un **arrêt préalable** : PolyDroid affiche une confirmation de bascule, arrête la session en cours (ce qui ferme les applications Android de la première instance), restaure l'état DND précédent, puis démarre la nouvelle.
- Une **session Waydroid lancée hors PolyDroid** est détectée (`waydroid status` indique une session active sans instance PolyDroid associée). Les démarrages sont bloqués et un bandeau permet de l'arrêter proprement.
- Il n'existe aucun moyen de faire tourner deux instances simultanément sans modifier Waydroid lui-même (multi-conteneurs), ce que PolyDroid ne fait pas.

### Ce qui est isolé, cloisonné ou partagé

| Élément | Statut | Détail |
|---|---|---|
| Stockage Android `/data` | **Isolé** | Dossier propre à l'instance, monté par Waydroid via `XDG_DATA_HOME`. |
| Applications, comptes, réglages Android | **Isolés** | Contenus dans le `/data` de l'instance ; une installation APK n'affecte qu'une instance. |
| Sauvegardes | **Indépendantes** | Une archive par instance ; restaurer remplace le `/data` et l'identité de cette instance. |
| Journal de session | **Par instance** | Fichier `instances/<id>/logs/session.log`, consultable dans l'interface. |
| Session LXC / noyau / GPU / pilotes | **Partagé** | Un seul conteneur ; le noyau Linux, Mesa et les périphériques de l'hôte sont communs. |
| Images système et Vendor (GAPPS…) | **Partagées** | Images en lecture seule de `/var/lib/waydroid/images` ; PolyDroid ne les duplique pas. |
| Réseau et adresse IP publique | **Partagé** | NAT de l'hôte via `waydroid0` ; toutes les instances sortent avec la même IP publique. |
| Processus Waydroid / conteneur | **Cloisonné (LXC)** | Namespaces LXC (PID, mount, réseau, IPC, UTS…) entre session et hôte. Ce n'est pas une machine virtuelle et pas une frontière de sécurité contre une évasion de conteneur. |
| Matériel réel (Wi-Fi, Bluetooth, modem, capteurs) | **Absent ou émulé** | Waydroid expose un environnement Android conteneurisé, pas un téléphone complet. |

### Portée de sécurité

LXC offre un cloisonnement système utile pour séparer les données et les processus, mais **ne constitue pas une sandbox de sécurité forte** face à une évasion de conteneur ou une faille du noyau. Les instances partagent le même noyau Linux et le même conteneur. PolyDroid n'est pas un outil de sécurité pour exécuter du code hostile de façon isolée.

---

<a id="rotation"></a>
## 2. Rotation des identifiants : ce qui change réellement

Chaque instance reçoit à sa création un profil d'appareil **générique et fictif** (aucun modèle réel n'est usurpé) :

- marque, fabricant, modèle, nom d'appareil et de produit (par exemple `Nova`, `Nova Devices`, `Nova N5`, `nova_n5`) ;
- numéro de série de 12 caractères préfixé `PD` ;
- nom d'hôte `android-xxxxxx` ;
- trois adresses MAC **locales et unicast** (premier octet `x2`, `x6`, `xA` ou `xE`) : Ethernet (veth), Wi-Fi et Bluetooth, uniques entre instances ;
- une graine SSAID aléatoire de 256 bits.

La rotation régénère entièrement ce profil et réécrit les identifiants Android présents dans le `/data` de l'instance. Elle s'effectue **instance arrêtée** : Android ne doit pas être en train d'écrire ses fichiers de paramètres.

### Identifiants pivotés

| Identifiant | Mécanisme | Portée et limites |
|---|---|---|
| **Android ID (SSAID)** | **Réécrit** | Dans `settings_ssaid.xml` : la clé de profil `userkey` (64 hex, paquet `android`) et chaque SSAID de 16 hex par application sont recalculés par HMAC-SHA-256 avec la nouvelle graine. Seules les lignes existantes sont modifiées ; une application dont l'entrée manque ou est recréée par Android peut obtenir une nouvelle valeur aléatoire. |
| **GSF ID** | **Réécrit** | Dans `gservices.db`, la ligne `name='android_id'` de la table `main` reçoit un identifiant à 19 chiffres, au format de ceux générés par les services Google. Google Play peut exiger une re-certification et Play Integrity peut échouer. |
| **MAC Ethernet (veth)** | **Appliquée** | Ligne `lxc.net.0.hwaddr` de la configuration LXC, appliquée au démarrage par l'assistant privilégié. C'est la MAC effective de l'interface réseau du conteneur. |
| **Numéro de série, nom d'hôte, profil appareil** | **Appliqués** | Propriétés `ro.*` injectées dans `waydroid_base.prop` par l'assistant, dans un bloc délimité par des marqueurs et retiré à l'arrêt de la session. |
| **MAC Wi-Fi / Bluetooth** | **Déclaratif** | Waydroid n'émule pas de radio Wi-Fi ni Bluetooth. PolyDroid ne pose que des propriétés déclaratives ; aucune MAC matérielle réelle n'existe dans le conteneur. |
| **IMEI, IMSI, numéro de téléphone** | **Absents** | Waydroid n'expose pas de modem ni de téléphonie cellulaire : ces identifiants n'existent pas à faire pivoter. |

### Identifiants NON pivotés

| Élément | Raison |
|---|---|
| **Adresse IP publique et NAT** | Partagée avec l'hôte et toutes les instances. Utilisez un VPN ou une autre sortie réseau si c'est votre modèle de menace. |
| **Empreinte ROM, version Android, noyau, GPU** | Identiques pour toutes les instances ; ce sont des signaux de corrélation puissants. |
| **Identifiants propres aux applications et SDK publicitaires** | Stockés dans les données privées des applis ou dérivés d'autres signaux ; ils ne figurent pas dans `settings_ssaid.xml` et ne sont pas réécrits. L'ID publicitaire Google notamment n'est pas pivoté par PolyDroid. |
| **Comptes et jetons de session** | Un compte Google ou un compte applicatif connecté reste le même tant que vous ne vous déconnectez pas. |
| **Langue, fuseau horaire, clavier, résolution, applis installées** | Restent des caractéristiques observables. |
| **Heure, motifs d'utilisation, trafic réseau** | Peuvent être corrélés même sans identifiant d'appareil. |

### Bon à savoir sur Google Play et les applis

Modifier le GSF ID et le SSAID revient à présenter un **nouvel appareil non certifié** aux services Google. Certaines applications peuvent :

- demander une nouvelle authentification ou une re-validation ;
- refuser de se connecter ;
- échouer aux contrôles Play Integrity ;
- recréer leurs propres identifiants au prochain lancement.

C'est le comportement attendu d'une rotation réelle des identifiants, pas un défaut de PolyDroid. La rotation automatique à chaque démarrage amplifie ce phénomène : à utiliser en connaissance de cause.

### Premier démarrage et rotation

Si l'instance n'a encore jamais démarré, Android n'a pas encore créé `settings_ssaid.xml` ni `gservices.db`. PolyDroid ne fabrique pas ces fichiers à vide : Android générera lui-même des SSAID et un GSF ID au premier démarrage, à partir du profil courant. La rotation suivante (manuelle ou automatique) réécrira les fichiers désormais présents. L'interface affiche « Généré par Android au 1er démarrage » tant que ces valeurs n'existent pas, et la fenêtre de rotation le précise.

---

<a id="relier"></a>
## 3. Pourquoi « impossibles à relier » ne peut pas être garanti

La demande initiale était de rendre les instances « impossibles à relier ». **Aucun outil logiciel ne peut honnêtement garantir cela**, et PolyDroid ne le prétend pas. La rotation réduit fortement les identifiants d'appareil classiques ; elle ne supprime pas les canaux de corrélation suivants :

- **Adresse IP publique et réseau** : toutes les instances partagent le NAT de l'hôte. Même avec des MAC différentes, les services en ligne voient la même IP, les mêmes horaires et des empreintes réseau proches.
- **Comptes** : se connecter au même compte Google, au même compte de jeu ou de réseau social relie immédiatement les instances aux yeux de ce service. La rotation n'y change rien.
- **Empreinte technique partagée** : version d'Android, empreinte de compilation, noyau Linux, GPU, taille d'écran et images Waydroid sont identiques.
- **Identifiants applicatifs non réécrits** : de nombreux SDK stockent leur propre identifiant dans les données privées de l'application ou le dérivent d'autres signaux. Ils ne figurent pas dans `settings_ssaid.xml`.
- **Services Google** : GSF ID, jetons et données de compte peuvent relier un appareil malgré un nouveau SSAID, et la rotation peut déclencher une re-certification.
- **Corrélation comportementale** : mêmes habitudes, mêmes applis, même fuseau, même langue, même clavier, heures de démarrage similaires.
- **Sauvegardes** : restaurer une archive remet l'identité qu'elle contient. Deux instances issues de la même sauvegarde partageraient cette identité.

En résumé :

| PolyDroid garantit | PolyDroid ne garantit pas |
|---|---|
| Des profils distincts et réalistes par instance. | L'anonymat ou l'indétectabilité. |
| Des dossiers `/data` séparés, donc applis, comptes et réglages Android séparés. | L'isolation réseau ou de l'IP publique. |
| Une rotation reproductible des identifiants pris en charge (SSAID, GSF ID, veth, profil). | L'impossibilité de corréler deux instances. |
| Aucune modification de Waydroid en dehors des mécanismes documentés. | Une barrière de sécurité contre du code malveillant (LXC n'est pas une VM). |

---

<a id="notifications"></a>
## 4. Notifications Omarchy : silence temporaire et restauration

PolyDroid utilise les commandes réelles du shell Omarchy 4.x :

- lecture : `omarchy-shell notifications isDnd` (repli `dndState` selon la version) ;
- écriture : `omarchy-shell notifications setDnd true|false` (repli prudent `toggleDnd` si nécessaire).

Fonctionnement du **silence automatique** (interrupteur « Silence au démarrage » dans la barre latérale, actif par défaut) :

1. **Au démarrage d'une instance** : si le DND est inactif, PolyDroid l'active et mémorise qu'il l'a changé (`dnd_changed`, `dnd_previous`). Si le DND était déjà actif, il est laissé actif et PolyDroid ne le modifiera pas à l'arrêt.
2. **À l'arrêt** (bouton Arrêter, bascule, ou réconciliation si la session s'arrête hors PolyDroid) : si PolyDroid avait activé le DND, il restaure l'état précédent (`off`). En cas d'échec, un avertissement est journalisé.
3. **En cas d'échec de démarrage** : PolyDroid annule aussi son changement de DND (rollback).
4. **Bascule** : l'arrêt de l'instance précédente restaure l'état, puis le démarrage de la suivante applique de nouveau le silence si le réglage est actif.
5. **Contrôle manuel** : la pastille « DND Omarchy » de la barre supérieure affiche l'état réel (`ACTIF`/`INACTIF`, ou `N/D` si `omarchy-shell` ne répond pas) et permet de basculer à tout moment.

Limites :

- Le DND d'Omarchy coupe les alertes visuelles et sonores ; il **ne supprime pas l'historique** des notifications déjà reçues et n'a aucun effet sur les notifications émises à l'intérieur d'Android.
- Le silence manuel activé par l'utilisateur pendant une session gérée est laissé tel quel à l'arrêt (PolyDroid ne restaure que ce qu'il a lui-même changé au démarrage).
- Si `omarchy-shell` est indisponible, le démarrage et l'arrêt fonctionnent normalement ; un avertissement est ajouté au journal et l'interface signale `N/D`.

---

<a id="backups"></a>
## 5. Sauvegardes : ce qui est copié, ce qui ne l'est pas

Une sauvegarde est une archive `.tar.gz` contenant :

1. `manifest.json` (en premier dans l'archive) : format, type (`manual`, `pre-restore`, `pre-delete`, `auto`), identifiant et nom de l'instance, date, révision et date de rotation de l'identité, profil d'appareil, réglages, notes ;
2. `xdg/` : le dossier `XDG_DATA_HOME` complet de l'instance, donc `waydroid/data` et son contenu.

Une empreinte **SHA-256** est enregistrée dans un fichier `.sha256` séparé à côté de l'archive.

### Règles

- **Création** : uniquement instance arrêtée (verrou d'opération). Les sockets et périphériques sont exclus ; les propriétaires sont normalisés ; permissions `0600` pour l'archive et l'empreinte.
- **Restauration** : l'instance d'origine doit encore exister et être arrêtée. PolyDroid valide le manifeste, vérifie l'empreinte SHA-256 si elle est présente, extrait l'archive avec le filtre de sûreté de Python (`filter="data"`, ou validation manuelle des chemins, liens et périphériques sur les versions antérieures), puis :
  1. crée par défaut une sauvegarde de sécurité « avant restauration » du contenu actuel ;
  2. remplace `xdg/` de façon atomique (l'ancien dossier sert de rollback en cas d'échec) ;
  3. restaure l'identité, la révision et les réglages depuis le manifeste ;
  4. vide le cache de liste d'applications pour éviter un compteur obsolète.
- **Suppression d'instance** : cocher « Créer une sauvegarde complète avant de supprimer » produit une archive `avant-suppression` conservée dans « Sauvegardes ». Elle reste téléchargeable et supprimable, mais **ne peut pas être restaurée** puisque l'instance d'origine n'existe plus.
- **Téléchargement** : archive brute servie localement (`Content-Disposition: attachment`).

### Limites

- **Pas de chiffrement** : l'archive contient les données, les comptes et l'identité des instances. Protégez `~/.local/share/polydroid/backups` et les fichiers téléchargés.
- **Pas de mémoire vive ni d'état de session** : la sauvegarde se fait instance arrêtée ; rien de ce qui est en RAM n'est copié.
- **Images système non incluses** : `/var/lib/waydroid/images` reste partagé. Une restauration exige la même image Waydroid.
- **Pas de clonage inter-instances** : une sauvegarde ne se restaure que sur l'instance qui l'a créée (son identifiant et son identité d'origine).
- **Identité remise à l'état de l'archive** : si vous avez pivoté l'identité après la sauvegarde, la restauration rétablit l'ancienne identité (celle contenue dans l'archive). C'est pourquoi PolyDroid crée par défaut une sauvegarde de sécurité avant de restaurer.

---

<a id="assistant"></a>
## 6. Assistant privilégié : un rôle root volontairement étroit

Waydroid stocke sa configuration LXC et `waydroid_base.prop` dans `/var/lib/waydroid`, qui appartient à root. Pour appliquer la MAC veth et le profil d'appareil sans exécuter l'application en root, PolyDroid fournit un petit service systemd : `packaging/polydroid-helper.service`, qui lance `/usr/local/libexec/polydroid/helperd.py`.

### Périmètre exact

- Écoute sur la socket Unix locale `/run/polydroid/helper.sock`.
- Vérifie l'identité de l'appelant via `SO_PEERCRED` et n'accepte que l'UID inscrit dans `/etc/polydroid/owner` (l'utilisateur qui a lancé l'installation avec `sudo`).
- Refuse toute application ou réinitialisation si le conteneur Waydroid est actif (`lxc-info -P /var/lib/waydroid/lxc -n waydroid -sH`).
- Valide strictement toutes les valeurs reçues (MAC locales/unicast, série, nom d'hôte, profil).
- N'écrit que dans :
  - `/var/lib/waydroid/waydroid_base.prop` : ajout d'un bloc marqueur `# >>> polydroid identity` … `# <<< polydroid identity` contenant les propriétés `ro.*` ; le reste du fichier n'est pas modifié ;
  - la configuration LXC (`config`) : lignes `lxc.net.0.hwaddr` et `lxc.uts.name`.
- Conserve les fichiers d'origine dans `/var/lib/polydroid/` et les restaure intégralement à l'arrêt de l'instance (`reset_identity`).
- Unité systemd durcie : `NoNewPrivileges=yes`, `ProtectSystem=strict`, `ProtectHome=yes`, `PrivateTmp=yes`, aucune capacité (`CapabilityBoundingSet=`), `RestrictAddressFamilies=AF_UNIX`, écriture limitée à `/var/lib/waydroid`, `/var/lib/polydroid` et `/run/polydroid`.

### Installation / désinstallation

```bash
sudo bash scripts/install-helper.sh     # installe le daemon, l'unité systemd, /etc/polydroid/owner
sudo bash scripts/uninstall-helper.sh   # arrête et retire le service, restaure Waydroid, supprime les fichiers
```

Sans l'assistant, PolyDroid reste utilisable : la rotation SSAID/GSF, le stockage isolé, les sessions, les applications, les sauvegardes et le DND fonctionnent. La MAC veth, le numéro de série et le profil d'appareil ne sont alors pas appliqués ; l'interface l'indique dans la barre latérale, au démarrage (avertissement + journal) et dans l'écran « Limites & méthode ».

---

<a id="verifications"></a>
## 7. Vérifications effectuées et non effectuées

### Vérifié dans l'environnement de développement

- **Backend** : suite `python3 -m unittest discover -s tests -v` (identité, assistant en socket, moteur, API HTTP) — réussie. Les tests utilisent un faux binaire Waydroid, un faux `omarchy-shell` et un assistant réel sur socket Unix avec un répertoire Waydroid factice, sans root.
- **Interface** : parcours complet piloté dans Chrome via Playwright sur le backend simulé — création, onglets persistants, démarrage, liste/lancement/installation/désinstallation d'applications, bascule entre instances, arrêt, rotation manuelle et automatique, sauvegarde, restauration avec sauvegarde de sécurité, suppression avec conservation d'archive, journal, bascule DND, session extérieure, affichage mobile 390 px — sans erreur console.
- **Environnement réel** : Omarchy 4.5.0, Waydroid 1.6.3 installé et initialisé, LXC 7.0.0, Python 3.14.8 ; `waydroid status`, `waydroid --version` et les commandes DND réelles d'Omarchy (`omarchy-shell notifications isDnd` / `setDnd`) ont été vérifiés ; l'état DND a été remis à `off`.

### Non exécuté

- **Démarrage d'une instance avec le vrai Waydroid et Android** : aucune session Android réelle n'a été lancée depuis PolyDroid, et aucune rotation n'a été appliquée à un `/data` Android peuplé par le vrai système. Les chemins et formats (`settings_ssaid.xml`, `gservices.db`, config LXC, `waydroid_base.prop`) sont implémentés d'après la documentation et le code upstream, et couverts par les tests avec fixtures, mais le comportement du vrai Android au boot reste à valider sur votre machine.
- **Installation systemd réelle de l'assistant privilégié** avec `sudo` : le daemon et ses transformations sont testés, mais l'unité systemd, les permissions réelles de `/var/lib/waydroid` et le redémarrage du service n'ont pas été exécutés ici.
- **Autres versions** de Waydroid, d'Omarchy, de noyau ou de GPU.

En cas d'écart avec le vrai Waydroid, consultez le journal de session de l'instance (bouton « Journal ») et `journalctl -u polydroid-helper` si l'assistant est installé.

---

<a id="sources"></a>
## 8. Sources et références

- Documentation officielle Waydroid — <https://docs.waydro.id/>
- Code source Waydroid — <https://github.com/waydroid/waydroid>
- PR #2501 « multi-instance » (ouverte, non fusionnée à la date de rédaction) — <https://github.com/waydroid/waydroid/pull/2501>
- Issue #566 « multi-instance / multiple instances » — <https://github.com/waydroid/waydroid/issues/566>
- LXC — conteneurs et namespaces Linux — <https://linuxcontainers.org/lxc/introduction/>
- Android — `Settings.Secure` et `ANDROID_ID` — <https://developer.android.com/reference/android/provider/Settings.Secure>
- Android — Identifiants et bonnes pratiques — <https://developer.android.com/training/articles/user-data-ids>
- Google Play Integrity — <https://developer.android.com/google/play/integrity>
- Certification des appareils Google Play (GSF ID) — <https://www.google.com/android/uncertified/>
- Omarchy — <https://github.com/basecamp/omarchy> (commandes `omarchy-shell notifications isDnd` / `setDnd` vérifiées sur Omarchy 4.5.0)
- Fichiers Android concernés : `settings_ssaid.xml` (paquet `SettingsProvider`, clé `userkey` 64 hex pour `android`, SSAID 16 hex par application) et `gservices.db` (table `main`, ligne `android_id` à 19 chiffres).

---

*PolyDroid 1.0.0 — document mis à jour le 22 décembre 2026.*
