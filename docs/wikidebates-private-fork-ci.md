# MinervaNeue : tests du fork privé

Ce fork est **privé**. Le jeton Actions du dépôt public `wikidebates-mediawiki-farm` ne peut pas en cloner le contenu. La CI ci-dessous s'exécute donc **dans MinervaNeue lui-même**, avec ses autorisations locales et sans token inter-dépôts.

Le workflow `.github/workflows/minerva-fork-smoke.yml` vérifie les fichiers PHP du fork sous **PHP 8.1 et 8.4**, le manifest `skin.json`, puis lance `npm ci --ignore-scripts` et la suite Jest sur Node.js 22.

Il s'exécute sur les PR et les `push` ciblant `integration-REL1_43-1.43.11`. La ferme reste liée à un SHA Git exact. Le fait qu'un nouveau commit privé ait des tests verts ne met **pas** à jour automatiquement ce gitlink.

Ces tests ne remplacent pas les essais d'intégration entre le skin privé, la ferme MediaWiki 1.43, les formulaires PageForms et VEForAll sur un environnement jetable. Leur absence est suivie dans [farm #83](https://github.com/wikidebates/wikidebates-mediawiki-farm/issues/83).

Aucune modification de code MediaWiki, du déploiement, de Flow, d'AutoParentLink ou des caches SMW n'est effectuée par ce workflow.
