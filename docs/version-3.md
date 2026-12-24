# Guide de PolyDroid 3

La barre latérale donne accès aux outils communs. Sélectionner une session puis **Outils de la session** pour les réglages avancés. Le compteur indique la durée pendant laquelle la session est démarrée, y compris les périodes d’inactivité. Les anciennes durées ne sont pas reconstituées. Une seule session peut être active à la fois.

## Préparer plusieurs environnements

1. Dans **Bibliothèque**, ajouter un dossier avec Zenity et analyser les APK. Le scan porte sur le premier niveau du dossier. L’actualisation, quand elle est cochée, vérifie les changements toutes les quinze secondes sur cette page visible. Les favoris, groupes et présélections suivent le fichier exact. Après remplacement d’un fichier, refaire la sélection.
2. Dans **Réglages communs**, choisir le partage de texte, les fenêtres, le fond, les applications et les alias de comptes. Les alias sont conservés localement en clair. Ne jamais saisir de mot de passe. Après démarrage, utiliser **Fenêtres et partage → Ajouter un compte** pour ouvrir les réglages Android. Les services Google doivent être présents. La mise à jour des sessions cochées remplace les réglages communs et ajoute les APK à la file. Le niveau de root par défaut concerne uniquement les nouvelles sessions sur le système du PC.
3. **Nouvelle session** crée de 1 à 16 profils par demande, dans la limite globale. Les noms multiples portent un numéro. Pour choisir un autre système, commencer par **Images Android**. Le modèle et les champs matériels sont sous **Appareil**. Les propriétés déclarées ne modifient pas les ressources réelles.
4. **Vue d’ensemble → Dupliquer** nécessite l’arrêt de Waydroid. Chaque copie reçoit un identifiant PolyDroid distinct et un compteur remis à zéro.

| Copie | Contenu |
|---|---|
| Modèle | Réglages, macros et fond. Aucun dossier de données Android. Vérifier les macros qui peuvent contenir du texte personnel. |
| Applications | Profil, fond, file de préinstallation et APK utilisateur lisibles, y compris les APK fractionnés. Les fichiers privés, comptes, progressions, macros et OBB installés ne sont pas copiés. |
| Complète | Arborescence Android, réglages, fond, macros et file de préinstallation. Les comptes, jetons et données sensibles peuvent rester connectés. Certaines clés liées à l’appareil ne fonctionneront plus. Les sauvegardes, temps, associations de dossiers Linux et journaux ne sont pas dupliqués. |

La copie complète utilise `cp -a --reflink=auto`. Prévoir au moins la taille de l’original si le disque ne permet pas la copie à l’écriture. Polkit peut demander l’accès à des fichiers Android protégés. Ne pas partager un clone complet pour obtenir un modèle vierge.

## Systèmes et APK

Le système du PC réutilise les images Waydroid et les extensions installées. Les éditions OTA Vanilla et GAPPS dépendent de la disponibilité des archives x86_64 et de la compatibilité avec le vendor du PC. Les versions 17.1, 18.1 et 20.0 correspondent aux filtres Android 10, 11 et 13. Tester les anciennes versions uniquement avec des données de démonstration. La mise en cache des images est locale.

Pour une autre ROM, placer une paire compatible `system.img` et `vendor.img` dans `/var/lib/polydroid-images/rom-exemple/` avec un `profile.json` de ce type, en adaptant les métadonnées à l’image réelle.

```json
{"system":"AOSP","name":"Ma ROM de test","version":"13","services":"microG","arm":false}
```

Le dossier et les images doivent appartenir à root et ne pas être modifiables par le groupe ou les autres utilisateurs. Actualiser PolyDroid. Les catégories AOSP, Android TV, Halcyon et microG filtrent les images fournies localement. Un profil de résolution ne transforme pas Android en Android TV. Le filtre ARM indique une traduction déclarée ou détectée. Confirmer les ABI effectives dans le diagnostic.

**Catalogue APK → Source** propose trois vues. **Toutes les sources** regroupe la recherche publique Google Play France et les résultats du dépôt. Les doublons sont regroupés par paquet en privilégiant l’APK du dépôt. **Google Play** affiche les résultats en ligne pour un nom, un éditeur ou un paquet Android. Sans texte, cette vue propose des applications à découvrir. **APK du dépôt uniquement** conserve la recherche locale, les catégories et le choix de version.

La recherche en ligne transmet le texte saisi à Google après une courte pause ou dès la validation avec Entrée. Les résultats publics ne dépendent pas du compte Android et peuvent différer de ceux de la boutique sur l’appareil. Le nombre indiqué correspond aux résultats reçus. PolyDroid lit la page publique et son format peut évoluer. En cas d’indisponibilité, un avertissement signale le passage à la sélection locale de secours. Le lien **Voir sur Google Play** permet de poursuivre la recherche.

Pour une fiche grand public, démarrer la session cible, autoriser ADB et utiliser **Choisir la boutique**. L’installation se confirme dans Android. Pour obtenir [Aurora Store](https://f-droid.org/packages/com.aurora.store/), utiliser le bouton dédié avec le dépôt officiel F-Droid, puis installer et ouvrir Aurora une première fois. Ce client dépend des serveurs Google Play. Les images des fiches grand public proviennent du CDN Google au premier affichage et sont ensuite conservées localement. Les versions, les achats, la disponibilité géographique et la compatibilité dépendent de la boutique et du système. La sélection de secours se trouve dans `polydroid/popular.json`.

**Catalogue APK** utilise un dépôt F-Droid v2 à la fois. Vérification du certificat de l’entrée signée, de l’index et du téléchargement. Contrôler [l’empreinte officielle](https://f-droid.org/en/docs/Release_Channels_and_Signing_Keys/) ou celle publiée par le gestionnaire du dépôt choisi. Les versions proposées sont celles de cet index. Les icônes disponibles sont chargées à la demande, vérifiées par SHA-256 et conservées dans le cache local. La conservation ajoute une copie locale dans `apk-vault`. Les mises à jour sont comparées par paquet et code de version. Vérifier aussi les certificats. Un certificat différent peut empêcher une mise à jour. Les icônes vectorielles ou adaptatives peuvent être absentes. Le contrôle API et ABI ne garantit pas la compatibilité graphique, les services disponibles ou le fonctionnement d’une application.

Dans **Bibliothèque**, analyser les fichiers pour comparer les versions et détecter doublons et extensions Xposed. Pour XAPK, APKS ou APKM non chiffré, démarrer Android puis choisir la base et les parties utiles à la langue, à la densité et à l’architecture. Les OBB sélectionnés sont copiés après installation sous `/sdcard/Android/obb` dans la limite des autorisations Android. Le traitement par lot concerne les APK simples.

## Privilèges et modules

- **Sans Magisk** coupe les extensions de l’hôte, y compris la traduction ARM installée par ce moyen. Un root intégré dans une ROM reste possible. **Suivre le système** hérite de l’installation existante.
- **Magisk requis** vérifie la présence de l’extension de démarrage. Il faut déjà disposer d’une installation Waydroid compatible. Les demandes `su` restent à autoriser dans Android. Zygisk se règle séparément, via la base de réglages Magisk si compatible. Redémarrer Android après un changement.
- **ADB root** dépend d’un démon compatible. Le shell normal est rétabli avec `unroot`. Shizuku utilise ici le démarrage ADB et nécessite son APK. La console Waydroid exécute une commande administrateur ponctuelle depuis Linux.
- **Root et modules** lit les modules de la session, permet de les activer ou désactiver, de planifier leur retrait ou de l’annuler. Comparer le SHA-256 du ZIP à une valeur obtenue indépendamment. Un manifeste plausible ne prouve pas l’innocuité d’un programme.
- Un module peut initialiser un service ou collecter un diagnostic Android au démarrage. [Magisk](https://topjohnwu.github.io/Magisk/guides.html) lance `service.sh` en arrière-plan et `post-fs-data.sh` plus tôt, en bloquant la suite du démarrage. Ces scripts disposent des droits root. Sauvegarder avant d’installer, surtout quand un module touche au démarrage.
- Les extensions [LSPosed](https://github.com/LSPosed/LSPosed) s’installent comme APK. Choisir leurs applications cibles dans le gestionnaire LSPosed. Si le gestionnaire est intégré au système, passer par son raccourci ou sa notification Android. La commande de développement `lspctl` est explicitement décrite comme instable par le projet.

## Réseau, performances et échanges

Les préréglages ajustent un quota CPU, le seuil souple de récupération de mémoire `memory.high` et la vitesse des animations Android. L’option **Plafond strict** utilise `memory.max` et peut entraîner la fermeture d’applications lorsque la limite est atteinte. Zéro retire une limite Linux. Pour les animations, zéro les coupe. Les profils ne garantissent pas un nombre d’images par seconde.

Les règles réseau s’appliquent après démarrage dans l’espace réseau Waydroid. Un accès initial est possible avant l’application. Le mode hors ligne laisse la boucle locale et les réponses ADB au PC. Le blocage local laisse passer le DNS local UDP. Le filtrage par UID s’applique aussi aux applications partageant cet UID. Avec un VPN, contrôler le résultat réel. Le débit et le délai concernent le trafic sortant sur eth0. Pour annuler, décocher les restrictions, vider les paquets, remettre les valeurs à zéro et réappliquer. Retirer également les redirections ADB et vider DNS ou proxy si nécessaire. Les réglages Android peuvent survivre au redémarrage.

Les onglets PolyDroid relancent ou rappellent les applications ouvertes depuis la session. Ils ne fusionnent pas des surfaces Wayland. Les transferts de PNG et de fichiers sont manuels via **Fichiers**. Ils passent entre le presse-papiers Wayland et le stockage partagé Android. Les copies locales provenant du presse-papiers restent dans `Clipboard`. La corbeille Android déplace les documents dans `/sdcard/Corbeille-PolyDroid`. Pour restaurer un document, choisir Déplacer et renseigner le chemin complet. Aucune purge automatique.

Pour le studio avancé, les rapports et la ligne de commande, consulter [le guide des agents](agents.md).

## Confidentialité et autorisations

Dans **Outils de la session → Fenêtres et partage**, la confidentialité renforcée est active par défaut, y compris pour les anciens profils sans choix explicite. Redémarrer la session après modification. Elle coupe la passerelle automatique de texte. Les transferts manuels restent disponibles. Une fois Android démarré, PolyDroid écrit puis vérifie les réglages sécurisés `autofill_service` (vide) et `backup_auto_restore` (0). En cas d’avertissement, vérifier les réglages dans Android. Pour réactiver la saisie automatique, désactiver le mode puis sélectionner le fournisseur dans Android.

Ces réglages ne suppriment aucun compte et ne retirent aucune donnée déjà restaurée. Un compte partagé peut toujours afficher ses mots de passe dans Google ou dans un navigateur. Les applications peuvent aussi utiliser leur propre synchronisation. Pour repartir à zéro, créer une **Nouvelle session** sans compte partagé et éviter le clonage complet qui copie les données. Le système hôte et le noyau restent communs.

PolyDroid vérifie le dossier de données et la session signalée par Waydroid. Chaque session a ses dossiers XDG de données, configuration, état et cache. Le mode privé a priorité sur le réglage de partage de texte commun.

Les profils de démarrage, limites de ressources et réglages réseau utilisent une autorisation Linux temporaire commune au serveur local. Elle expire après 30 minutes sans opération privilégiée ou à l’arrêt du serveur. Fermer un onglet peut laisser le serveur actif. Pour la révoquer, ouvrir **Préférences → Verrouiller maintenant**. Aucun mot de passe n’est enregistré. Le clonage nécessitant une copie privilégiée et la console root demandent une autorisation distincte.
