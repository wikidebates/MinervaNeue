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

**Limites** : les tests d'intégration des services PHP et des modules ResourceLoader ne remplacent pas de véritables tests navigateur mobile et formulaires VEForAll, ni une validation sur une préproduction FR/EN. La couverture navigateur restante est suivie dans [farm #83](https://github.com/wikidebates/wikidebates-mediawiki-farm/issues/83).

Pour consulter les résultats, ouvrir **Actions → Private Minerva fork PHP and JS regressions** dans ce dépôt privé. Aucune configuration supplémentaire n'est requise pour exécuter `workflow_dispatch` depuis la branche d'intégration.

Le SHA du gitlink `skins/MinervaNeue` de la ferme demeure indépendant des avancées de la branche du fork : un test vert ne met jamais la production à jour.

Aucune modification de code MediaWiki, du déploiement, de Flow, d'AutoParentLink ou des caches SMW n'est effectuée par ce workflow.
