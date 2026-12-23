# PolyDroid 2.1 · Guide et idées d’évolution

## Ce que l’on peut régler aujourd’hui

| Objectif | Chemin et effet |
|---|---|
| Réutiliser des APK | Applications → Ajouter un dossier. Choisir le répertoire dans Zenity. Les APK du premier niveau sont indexés localement. Actualiser après une modification. La croix oublie le dossier sans effacer son contenu. |
| Préparer une nouvelle session | Nouvelle session → Préinstaller depuis la bibliothèque. Cocher plusieurs APK. Une copie est mise en attente pour la session. Le fichier source peut ensuite être déplacé. |
| Installer à chaud | Applications → Bibliothèque d’APK → Installer. Android garde la décision finale sur la signature, l’architecture et les versions compatibles. |
| Choisir un fond | Appareil → Fond d’écran → Fond commun ou Fond de cette session → Choisir une image → Enregistrer. Le fond commun est proposé par défaut aux nouvelles sessions. |
| Reprendre le contrôle du fond dans Android | Choisir Géré par Android. Le dernier visuel reste en place jusqu’à son remplacement. |
| Déclarer un appareil | Appareil → Explorer les modèles. Rechercher une marque, un nom commercial, une référence ou un code. Pour tout saisir à la main, choisir Personnalisé. |
| Régler les propriétés | Appareil → Profil matériel et Propriétés matérielles déclarées. Une chaîne vide dans les trois champs matériels facultatifs conserve la valeur fournie par la ROM. |
| Contrôler le résultat | Démarrer Android, autoriser ADB puis Appareil → Lire les valeurs réelles via ADB. Comparer les valeurs du système aux demandes du profil. |
| Choisir le root | Nouvelle session ou Système → Root Android. Le choix agit au démarrage suivant. Les applications demandent ensuite individuellement leurs droits à leur gestionnaire root. |
| Construire une macro | Macros → Capturer l’écran. Cliquer ou faire glisser sur la capture. Enregistrer les touches avec la fenêtre au premier plan. Ajuster les coordonnées, pauses, durées et répétitions avant lecture. |

Les champs proposés par le catalogue reposent sur les [données Android Trackers](https://github.com/androidtrackers/certified-android-devices), distribuées avec leur [licence MIT](../web/devices-LICENSE.txt). Une ligne associe une marque commerciale, un nom, une référence de modèle et un code. Plusieurs lignes peuvent désigner le même appareil. Le code est normalisé en minuscules. Le fabricant et le produit sont proposés par approximation. Le catalogue ne fournit pas de fiche technique de CPU, d’écran ou de RAM. Pour actualiser les données de développement, lancer `python3 scripts/update-devices.py`.

### Ce que voit Android

| Champ | Propriété proposée | Exemple ou portée |
|---|---|---|
| Modèle | `ro.product.model` | Référence commerciale ou code de variante |
| Marque | `ro.product.brand` | Marque déclarée |
| Fabricant | `ro.product.manufacturer` | Constructeur déclaré |
| Code appareil | `ro.product.device` | Nom de code |
| Produit | `ro.product.name` | Variante du produit |
| Carte | `ro.product.board` | Nom de carte déclaré |
| Fabricant du SoC | `ro.soc.manufacturer` | Constructeur déclaré de la puce |
| Modèle du SoC | `ro.soc.model` | Nom déclaré de la puce |

La ROM peut imposer d’autres propriétés en priorité. Une application peut consulter les pilotes graphiques, les capacités du noyau, les ABI disponibles, les capteurs ou les services Google. Déclarer un modèle ne crée aucune attestation, certification, capacité matérielle ou compatibilité supplémentaire. Le diagnostic ADB lit les propriétés exposées par la ROM.

### Images, données et extensions

Le système installé est la paire `system.img` et `vendor.img` de Waydroid. La première fournit le système Android et ses applications de base. La seconde apporte les composants d’intégration de la plateforme. Chaque session a son propre dossier de données. Mettre à jour la paire partagée peut changer toutes les sessions qui l’utilisent. Une sauvegarde de données ne fige pas la ROM. Les dossiers de la bibliothèque et les originaux des fonds configurés sont conservés à part. Les réglages de session et le fond déjà appliqué dans les données Android peuvent se retrouver dans l’archive.

Les options Vanilla et GAPPS sont des éditions de LineageOS. Une image locale doit être conçue pour Waydroid. Une image destinée à flasher un téléphone ou une ISO pour PC ne suffit pas. [Halcyon](https://github.com/halcyon4waydroid/experimental_releases) propose un port AOSP expérimental. [WayDroid-ATV](https://github.com/WayDroid-ATV/waydroid-androidtv-builds) propose Android TV sur une base LineageOS. La [documentation Android-Generic](https://docs.waydro.id/development/compile-waydroid-using-android-generic-project) décrit une autre voie de compilation. Ces ports restent à tester avec la machine et ne sont pas téléchargés automatiquement par PolyDroid.

Les fonds statiques sont convertis en JPEG et limités à 2 560 pixels sur leur côté le plus long. L’écriture précède le lancement Android, pour l’utilisateur Android principal sur les installations où l’UID Linux correspond à 1000. Le premier fond précédent trouvé est conservé dans le dossier privé de la session. Un fond animé, le verrouillage ou un lanceur spécifique peuvent modifier le résultat visible. Le mode multi-fenêtres masque souvent le bureau Android.

## ADB, root et LSPosed

[ADB](https://developer.android.com/tools/adb) fournit un canal de commande à un appareil autorisé. [Waydroid documente](https://docs.waydro.id/faq/using-adb-with-waydroid) la connexion sur le réseau du conteneur. Dans PolyDroid, ouvrir Android avant la première capture et accepter la clé du PC si elle est reconnue. La lecture des macros se limite à la session sélectionnée. L’enregistrement est local à la fenêtre et la capture est fixe.

| Niveau | Utilité | Limite principale |
|---|---|---|
| Android standard | Applications, stockage public, paramètres ordinaires | Les applications conservent leurs bacs à sable |
| ADB shell | Événements, captures, paquets, journal, diagnostic | UID 2000 habituel, accès restreint aux données privées |
| [Shizuku](https://shizuku.rikka.app/guide/setup/) | Déléguer des API aux applications compatibles et autorisées | Droits du service de démarrage, relance souvent nécessaire |
| Console administrateur Waydroid | Maintenance du conteneur depuis Linux | Ne fournit pas un gestionnaire de droits aux applications |
| ADB root | Démon ADB privilégié sur une image de développement compatible | Souvent refusé par les images de production |
| [Magisk](https://github.com/topjohnwu/Magisk) et adaptations Waydroid | Autoriser des applications au cas par cas, charger des modules | Compatibilité dépendante de l’intégration et des versions |
| [KernelSU](https://kernelsu.org/guide/what-is-kernelsu.html) et [APatch](https://apatch.dev/what-is-apatch.html) | Mécanismes de root au niveau noyau | Inadaptés à un simple choix par session dans un conteneur partageant le noyau Linux |
| [LSPosed](https://github.com/LSPosed/LSPosed) | Modifier en mémoire des méthodes Java/ART selon la portée des modules | Dépend d’une implémentation Zygisk fonctionnelle et de modules compatibles |

**Suivre le système** conserve les extensions configurées sur l’hôte. **Magisk requis** refuse le lancement si les fichiers de démarrage attendus ne sont pas détectés. Ce contrôle ne teste ni le service Magisk ni Zygisk. **Sans Magisk** demande à Waydroid de démarrer sans ses couches de modifications et désactive la traduction ARM correspondante sur l’hôte x86_64. Ce choix ne supprime pas les données Magisk, les modules existants ou un root intégré à l’image. Les ROM alternatives utilisent leurs propres capacités. Ces manipulations par montage temporaire sont expérimentales. Les composants de root et les modules tiers exigent un haut niveau de confiance. Voir les [limites de l’intégration Waydroid](https://github.com/nitanmarcel/waydroid-magisk) et un [exemple de problème Zygisk lié à une version d’Android](https://github.com/waydroid/waydroid/issues/2433).

## 120 pistes d’évolution

Les idées ci-dessous constituent des propositions. Leur faisabilité dépend de la ROM, de Wayland, des accès Android et des périphériques du PC. Chaque ligne regroupe six possibilités.

| Domaine | Six idées à étudier |
|---|---|
| 1. Modèles de session | Créer un modèle réutilisable • créer une session à partir d’un modèle • enregistrer un profil sans données privées • appliquer une modification à un groupe • comparer deux profils • revenir à la version précédente |
| 2. Gestion quotidienne | Épingler des favoris • étiqueter les sessions • filtrer par image • recherche globale des applications • calendrier de lancement • arrêt après inactivité configurable |
| 3. Sauvegardes | Instantanés Btrfs à froid • vérification de restauration en bac à sable • rétention automatique • chiffrement par un outil établi • restauration vers une nouvelle session • export incluant fonds et liste de sources |
| 4. Catalogue Android | Sélecteur de version Android • vérification du couple système/vendor • cache de versions • retour à une version antérieure compatible • estimation de l’espace à télécharger • test de démarrage dans un profil jetable |
| 5. APK | Lire les signatures • identifier le paquet et la version • afficher l’icône • afficher les permissions demandées • détecter les ABI • comparer deux versions avant mise à jour |
| 6. Distribution d’applications | Groupes d’applications • import APK fractionné • import de bundles compatibles • surveillance de dossiers • détection des doublons • bilan de chaque installation par paquet |
| 7. Éditeur de macros | Glisser-déposer des étapes • annuler/rétablir • points d’arrêt • simulation pas à pas • sous-séquences réutilisables • export JSON validé |
| 8. Automatisation visuelle | Attendre une image • reconnaître un texte localement • suivre une zone de couleur • appuyer sur un élément accessible • choisir une branche selon l’écran • arrêter la lecture si l’application attendue perd le focus |
| 9. Précision et répétabilité | Coordonnées relatives • conversion portrait/paysage • calibration DPI • correction des marges • mesure de latence par étape • rapport des temps réels et des écarts |
| 10. Contrôles de jeu | Carte de touches par jeu • joystick virtuel ZQSD • maintien d’une touche • relâchement automatique à la perte de focus • profils manette • arrêt d’urgence Hyprland indépendant de l’éditeur |
| 11. Écran et enregistrement | Flux vidéo en direct • pause sur image • capture de zone • enregistrement MP4 • annotations des gestes • comparaison de captures avant/après |
| 12. Bureau Hyprland | Raccourci par application • workspace par session • scratchpad téléphone • règles écran et taille • indicateur dans la barre • palette de commandes |
| 13. Apparence | Choix du lanceur • grille du bureau • synchronisation clair/sombre • rotation programmée des fonds • fond de verrouillage distinct • profil de langue, taille du texte et animations |
| 14. Partages | Dossiers montés en lecture seule • envoi de fichiers par dépôt • récupération des téléchargements • presse-papiers à sens unique • transfert ponctuel autorisé • synchronisation de dossiers sélectionnés |
| 15. Données privées | Permissions par application • suspension du micro • suspension de la caméra • journal des partages • masquage des informations privées dans les diagnostics • effacement des captures temporaires à la fermeture |
| 16. Réseau | Test DNS • DNS privé par profil • mesure du débit • simulation hors ligne • proxy de développement • graphe de consommation réseau par session |
| 17. Ressources | Graphes de charge CPU • suivi de la RAM • limites mémoire par cgroup • quota CPU • suivi des entrées/sorties disque • courbe des temps de rendu si disponibles |
| 18. Développement | Logcat filtré • lecture des crashs • exploration de l’arbre d’interface • test de liens profonds • inspection des activités • matrice de tests séquentiels sur plusieurs profils |
| 19. Maintenance | Détecter un démarrage bloqué • comparer les journaux • vérifier les dépendances • contrôler les droits de fichiers • préparer un rapport anonymisé • conseiller un retour à une configuration connue |
| 20. Modules et root | Vérifier le daemon Magisk • tester Zygisk séparément • inventorier les modules • lire la portée LSPosed • démarrer sans modules après incident • archiver les versions et paramètres d’un environnement de test |

### Priorités proposées

1. **Rendre les macros fiables.** Un clic sur une image attendue, un délai maximal et un arrêt sur erreur évitent une longue suite de clics au mauvais endroit.
2. **Accélérer la création de sessions.** Un modèle peut réunir l’image, les APK, l’appareil, le fond, les commandes et les permissions, sans copier les comptes.
3. **Sécuriser les essais.** Une restauration vérifiée et un démarrage de secours précèdent les expérimentations de modules système.
4. **Rendre l’état observable.** Comparer le profil demandé aux propriétés lues dans Android, aux packages réellement présents et aux résultats des tests.
