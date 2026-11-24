# MinervaNeue : tests du fork privé

Ce fork est **privé**. Le jeton Actions du dépôt public `wikidebates-mediawiki-farm` ne peut pas en cloner le contenu. La CI ci-dessous s'exécute donc **dans MinervaNeue lui-même**, avec ses autorisations locales et sans token inter-dépôts.

Le workflow `.github/workflows/minerva-fork-smoke.yml` vérifie les fichiers PHP du fork sous **PHP 8.1 et 8.4**, le manifest `skin.json`, puis lance `npm ci --ignore-scripts` et la suite Jest sur Node.js 22.

Il s'exécute sur les PR et les `push` ciblant `integration-REL1_43-1.43.11`. La ferme reste liée à un SHA Git exact. Le fait qu'un nouveau commit privé ait des tests verts ne met **pas** à jour automatiquement ce gitlink.

## Intégration du skin privé dans la ferme publique

Le job `farm-integration` du même workflow s'exécute **dans ce dépôt privé** et ne nécessite aucun droit supplémentaire ni token entre dépôts. Il :

- récupère uniquement la ferme **publique** depuis `main`, avec ses gitlinks exacts pour `VisualEditor`, `VEForAll` et `MobileFrontend` ;
- lit le SHA du gitlink `skins/MinervaNeue` de cette ferme, vérifie que ce commit appartient à l'historique du fork privé et crée une copie de travail temporaire **détachée sur ce SHA exact** ;
- crée une installation MediaWiki 1.43 / PHP 8.4 / SQLite jetable dans `RUNNER_TEMP`, sans lire de wiki de production ni publier de code privé ;
- vérifie successivement le skin **épinglé** puis le **candidat de la PR**, avec la même installation jetable, en lançant `tests/ci/PrivateFarmMinervaTest.php` ;
- contrôle le chargement effectif des extensions et services MinervaNeue, MobileFrontend, VisualEditor, VEForAll et PageForms, les modules ResourceLoader associés et les styles mobiles ;
- refuse d'exécuter le script hors du runner GitHub Actions de ce dépôt privé.

L'intégration utilise les commits épinglés plutôt que des mises à jour distantes de sous-modules et n'ajoute aucun secret. Aucun cache, code ni gitlink de la ferme publique n'est modifié. Les historiques et sources privés restent dans le dépôt privé et son workflow.

## Navigateur mobile sur installation jetable

Après les contrôles PHP, le même job prépare des pages `Template:CI Mobile` et `Form:CI Mobile` **uniquement** dans sa base SQLite jetable. Il lance le serveur PHP à l'adresse de boucle locale `127.0.0.1:8765`, avec plusieurs workers pour que les appels Parsoid internes de VisualEditor ne se bloquent pas. Le navigateur et MediaWiki refusent de fonctionner hors de cet environnement privé de GitHub Actions.

Dans le workflow standard, `tests/ci/privateMobileBrowser.py` utilise **Chromium** avec deux profils tactiles émulés par Playwright : Android Pixel 7 et viewport/User-Agent iPhone 13 (ce second profil **n'est pas WebKit/Safari**). Il teste les versions du skin `pinned` puis `candidate`. Chaque passage vérifie :
- le rendu anonyme réel de Minerva et les modules JS de MediaWiki ;
- une authentification sur le seul compte fictif de la base jetable ;
- l'ouverture d'un vrai `Special:FormEdit` ;
- l'initialisation réelle de VEForAll, l'affichage de sa barre d'outils et son défilement horizontal à la largeur mobile ;
- un contact tactile sur la zone d'édition, puis une soumission PageForms avec confirmation du texte enregistré via l'API du wiki **jetable**.
- l'activation de deux éditeurs VEForAll indépendants dans le **même formulaire**, la conservation du texte du premier après saisie dans le second et la sauvegarde effective des deux champs riches via l'API SQLite jetable.
- le retour au premier éditeur après la saisie dans le deuxième, ainsi que la sauvegarde du contenu modifié ;
- une saisie accentuée et plus longue sur plusieurs paragraphes, une correction par Retour arrière (Backspace) et l'annulation d'une frappe distincte avec le raccourci clavier, dont l'effet est contrôlé dans les modèles VE et la révision SQLite ;
- le réajustement de **deux barres d'outils VEForAll déjà initialisées** à 320 px, puis à un format paysage simulé, et le retour au format portrait ; les contenus non enregistrés sont vérifiés après chaque changement avant sauvegarde.

Les navigateurs ne sont autorisés à appeler que la boucle locale. Les tests sont réalisés sur le contenu exact du fork épinglé par la ferme et sur le contenu candidat, sans toucher au site public ni à ses données. Chromium est installé une seule fois par job, sans installation système lourde ; l'installation MediaWiki/Composer et les pages de test sont mutualisées. Le formulaire est réellement enregistré sous SQLite, mais la validation Safari/WebKit et le clavier virtuel physique restent une étape distincte de préproduction.

## Contrôle ciblé du moteur WebKit

Le workflow séparé `.github/workflows/minerva-webkit-regressions.yml` exécute le même laboratoire avec `MINERVA_CI_BROWSER=webkit`, en utilisant **le moteur WebKit Linux** et le profil tactile iPhone 13 de Playwright. Il reprend les vérifications du formulaire, de VEForAll, de l'enregistrement et de l'API locale pour le skin épinglé et le skin candidat.

Pour ne pas pénaliser les PR qui ne touchent pas Minerva, ce workflow est lancé :
- sur les PR modifiant les ressources du skin, `skin.json`, ses classes PHP, les scripts d'intégration ou le workflow lui-même ;
- une fois par semaine, le lundi à **04 h 41 UTC**, sur la branche par défaut ;
- manuellement via `workflow_dispatch`.

Pour éviter de refaire les téléchargements `apt`, le moteur WebKit et ses dépendances sont **préinstallés** dans l'image Microsoft Playwright Python `v1.56.0-noble`. Le workflow la récupère une fois et exécute le script Playwright seul dans un conteneur avec `--network=host` (pour joindre le serveur PHP local), un montage du script **en lecture seule**, les capacités Linux supprimées et sans jeton inter-dépôts. Le contrôle Chromium standard et ses trois autres jobs restent inchangés ; aucun paquet WebKit supplémentaire n'est installé sur le runner hôte.

**Limites** : ces tests automatisés envoient des événements clavier Playwright mais ne simulent pas la composition IME, le presse-papiers système ni les claviers virtuels réels. La couverture de saisie longue est un scénario borné, non une session prolongée. La modification du viewport ne reproduit pas les capteurs d'orientation, le clavier ou le redimensionnement réel d'un téléphone. WebKit sur Linux n'est **pas** Safari officiel sur iOS, et le profil iPhone de Playwright n'est **pas** un appareil physique. Les claviers virtuels, la composition IME, l'édition longue, les formulaires réels FR/EN et les interactions propres aux téléphones restent à confirmer en préproduction, voir [farm #83](https://github.com/wikidebates/wikidebates-mediawiki-farm/issues/83).

Pour consulter les résultats, ouvrir **Actions → Private Minerva fork PHP and JS regressions** dans ce dépôt privé. Aucune configuration supplémentaire n'est requise pour exécuter `workflow_dispatch` depuis la branche d'intégration.

Le SHA du gitlink `skins/MinervaNeue` de la ferme demeure indépendant des avancées de la branche du fork : un test vert ne met jamais la production à jour.

Aucune modification de code MediaWiki, du déploiement, de Flow, d'AutoParentLink ou des caches SMW n'est effectuée par ce workflow.
