# PolyDroid

Gestionnaire de sessions Waydroid pour Hyprland et Omarchy. L’interface en français s’ouvre dans une fenêtre dédiée. Le serveur Python reste sur la boucle locale et les données Android restent sur le PC.

![Vue d’ensemble d’une session de démonstration](docs/overview.png)

## Version 3.0

Le [guide des sessions et des outils](docs/version-3.md) présente les trois modes de clonage, les réglages communs, le catalogue F-Droid, les versions d’APK et les images Android. Le menu **Outils de la session** regroupe les fichiers, les privilèges, les modules Magisk, les performances, le réseau, les fenêtres et le diagnostic.

Le [guide pour les agents](docs/agents.md) décrit le client local `scripts/pdctl`, les commandes de lecture et les opérations sur les sessions.

## Installation

Prévoir Waydroid initialisé avec les images standard dans `/var/lib/waydroid/images`, une session Wayland, Python 3.11 ou plus récent avec les liaisons D-Bus et Chrome ou Chromium. Sous Arch Linux, les paquets `android-tools`, `python-dbus`, `wl-clipboard` et `polkit` fournissent les fonctions optionnelles. Les profils privilégiés demandent aussi un agent graphique Polkit en cours d’exécution.

```bash
git clone https://github.com/Yatomi6/polydroid.git
cd polydroid
./scripts/install-analysis.sh
./scripts/install-desktop.sh
./scripts/run.sh
```

L’analyse des APK et les actions visuelles nécessitent `uv` pour installer l’environnement isolé dans `tools/analysis`. Le catalogue utilise curl et un JDK 17 ou supérieur. Prévoir Zenity pour les sélecteurs, Tesseract et les données de langue anglaise pour l’OCR. Les réglages de conteneur utilisent LXC, les cgroups v2, nsenter, nftables et tc avec netem. Les autorisations privilégiées sont demandées uniquement au moment de leur utilisation.

Le raccourci **PolyDroid** et la commande `~/.local/bin/polydroid` pointent vers ce dossier. Relancer le script d’installation si le dépôt change de place. Pour un essai sans installation, lancer directement `./scripts/run.sh`.

## Première session

1. Choisir **Nouvelle session**, nommer l’appareil et sélectionner le système. Le système installé est le choix le plus simple. Sélectionner éventuellement plusieurs APK locaux.
2. Dans **Appareil**, régler la largeur, la hauteur, la densité et les propriétés déclarées à Android. Les profils Pixel et Galaxy sont des préréglages éditables. Ils ne remplacent ni le GPU ni le processeur.
3. Dans **Système**, autoriser éventuellement le partage de texte dans les deux sens, désactivé par défaut. Choisir quels paquets système activer ou désactiver. « Inchangé » laisse le paquet dans son état actuel. Un composant absent de l’image ne peut pas être activé.
4. Démarrer la session. Pour les captures, la lecture des macros, la densité et les composants, ouvrir Android et accepter la demande de débogage ADB pour ce PC. Réessayer ensuite l’action ou enregistrer à nouveau le profil pour appliquer les choix. Certaines propriétés d’affichage nécessitent un redémarrage après leur première application.
5. Glisser les APK dans **Applications**. Si la session est arrêtée, PolyDroid les garde pour le prochain démarrage. La commande Waydroid confirme l’envoi, pas toujours le résultat du gestionnaire de paquets Android. Vérifier la liste après installation. Les bundles XAPK et les APK fractionnés ne sont pas pris en charge.

## Macros

Capturer l’écran puis cliquer ou faire glisser sur l’image pour ajouter des gestes en pixels Android. La capture est fixe et reste en mémoire dans la fenêtre. La renouveler quand le contenu de l’écran change. Le bouton d’enregistrement mesure les intervalles entre les gestes et les touches saisies **dans PolyDroid**. Échap ou une perte de focus termine cette saisie. Aucune écoute globale du clavier.

Le studio permet de déplacer des actions par glisser-déposer, de les exporter en JSON et de les relire pas à pas. Maj + clic relève une couleur. Les conditions sur image, texte OCR ou élément Android disposent d’un délai et d’une destination de repli. Les points d’arrêt rendent la main avant de continuer. Vérifier les destinations après déplacement et inspecter toute macro importée avant lecture.

Ajouter, dupliquer, remonter ou retirer des actions. Pour une touche, saisir son nom Android sans le préfixe KEYCODE_, par exemple ENTER ou DPAD_DOWN. Exécuter envoie les événements via ADB à la session sélectionnée. Les délais sont exprimés en millisecondes et le temps de traitement s’y ajoute. Arrêter interrompt les pauses et la suite de la séquence après le geste en cours. Laisser la fenêtre ouverte pendant la lecture. Le réseau Waydroid standard 192.168.240.0/24 est attendu.

## Images et autorisations

Une seule session à la fois avec Waydroid 1.6.3. Chaque session a son propre dossier de données. Le noyau, le réseau et certains composants de l’hôte sont partagés. Le système est verrouillé au premier démarrage pour éviter de réutiliser les données avec une autre ROM.

- **Système installé** suit les images et les mises à jour de la machine.
- **LineageOS Vanilla ou GAPPS** utilise le catalogue officiel x86_64 et le vendor installé. Le premier lancement télécharge une archive et vérifie son SHA-256 avant la mise en cache sous `/var/lib/polydroid-images`. Prévoir plusieurs Go. La disponibilité du serveur et la compatibilité des images restent nécessaires.
- **Images locales** utilise une paire compatible `system.img` et `vendor.img` dans `/var/lib/polydroid-images/custom/`. Préparer ce dossier en tant qu’administrateur avec des images de confiance appartenant à root, sans écriture par le groupe ou les autres.

Les images alternatives et les modèles personnalisés sont expérimentaux. Le processus temporaire `scripts/session_admin.py` lancé par pkexec appelle `scripts/boot_profile.py` et `scripts/session_limits.py`. Lire ces trois scripts avant autorisation. Il utilise des montages temporaires de la configuration et des propriétés, puis les retire après le lancement du conteneur. Les images alternatives désactivent les overlays partagés. Ne pas mettre Waydroid à jour pendant l’opération. Les anciennes extensions liées aux overlays de la machine peuvent manquer sur ces images. La prise en compte des propriétés déclarées dépend de la ROM. Aucun service root permanent requis pour cette fonction.

## Données et tests

Les profils, macros, APK en attente, journaux et sauvegardes se trouvent dans `~/.local/share/polydroid/` par défaut. L’archive de sauvegarde contient les données Android et le profil, à l’exclusion des APK en attente et des images du système. La restauration via l’application demande que la session d’origine existe encore. Conserver les archives en lieu sûr. Le document [sur le moteur historique](docs/LIMITES-WAYDROID.md) couvre l’assistant facultatif d’identité réseau.

```bash
python3 -m unittest discover -s tests -v
```

Les tests utilisent un environnement temporaire et un simulateur de commandes Waydroid. Ils ne valident pas les montages administrateur ni le fonctionnement de chaque ROM. La police Roboto est distribuée avec sa [licence OFL](web/OFL.txt).

## Nouveautés de la version 2.1

Le [guide des réglages et des évolutions possibles](docs/guide.md) détaille les profils matériels, les fonds, le root, ADB et LSPosed. **Applications → Ajouter un dossier** utilise Zenity pour mémoriser les dossiers d’APK. Le catalogue de références Android est consultable hors ligne dans **Appareil → Explorer les modèles**.

Les choix de root concernent les extensions de l’installation Waydroid partagée. Le mode sans Magisk désactive également les autres overlays, ce qui peut rendre les applications ARM incompatibles. Les profils privilégiés n’installent aucun gestionnaire de root.

**Confidentialité renforcée** est activée par défaut dans **Fenêtres et partage**. Pour garder les identifiants séparés, utiliser des comptes Google différents ou créer une session vierge sans compte. Voir le [guide des sessions et des autorisations](docs/version-3.md#confidentialité-et-autorisations).
