# ChronosML : rapport final

Équipe : Fatima Achbout, Moaad Daoudi, Chaimae Ouhadi. Mesures du 24 décembre 2026.

## 1. Résumé

ChronosML détecte des fraudes sur un flux simulé de transactions bancaires. Le modèle sert de support ; le sujet du projet est la chaîne qui l'entoure : livraison GitOps, contrôles de sécurité, réentraînement et autoscaling prédictif.

Les trois scénarios du cahier des charges ont été exécutés et enregistrés :

- **Modèle empoisonné.** Les données falsifiées sont refusées et l'ancien modèle continue de servir.
- **Dérive.** Elle est détectée, un nouveau modèle est entraîné, contrôlé, signé, puis mis en production progressivement sans perdre de requête.
- **Montée en charge.** Avec la prévision, le retard maximal passe de 7972 à 462 messages. L'avance obtenue est d'environ 80 secondes, loin des 5 minutes visées.

Deux objectifs ne sont pas atteints : cette avance de 5 minutes, et les 20 ms lors d'un pic brutal de 500 requêtes par seconde sur un seul pod. La plateforme se déploie depuis la branche `main` du dépôt GitHub.

Les données et la charge sont simulées. Les chiffres décrivent un seul PC portable et ne sont pas des performances garanties.

## 2. Architecture

```mermaid
flowchart LR
  D[Dataset] --> P[producer] --> K[(Redpanda)] --> I[inference-api<br/>FastAPI + XGBoost] --> B[(PostgreSQL)]
  P & I --> V[(VictoriaMetrics)] --> G[Grafana]
  V --> A[vmalert]
  V --> F[forecaster<br/>ARIMA] --> V
  V --> KE[KEDA] -->|nombre de pods| I
  M[MLflow + MinIO] -->|modèle approuvé| I
  PR[Prefect<br/>dérive et réentraînement] --> M
  B & V --> C[console web]
  GH[GitHub Actions] -->|images signées| R[GHCR]
  GIT[Git] --> AR[ArgoCD] --> RO[Argo Rollouts] --> I
```

| Couche | Composants |
|---|---|
| Application | Python, FastAPI, Redpanda, PostgreSQL, console web |
| Déploiement | Docker Compose, Kind, Terraform, Helm, ArgoCD, Argo Rollouts |
| CI/CD et sécurité | GitHub Actions, Semgrep, Trivy, Cleanlab, ModelScan, Cosign, Sealed Secrets |
| MLOps | DVC, MinIO, MLflow, EvidentlyAI, Prefect |
| AIOps | VictoriaMetrics, vmalert, Grafana, ARIMA, KEDA, k6, Chaos Mesh |

Le détail est dans la [vue de déploiement](architecture/deployment-view.md) et le [contrat d'interfaces](CONTRACT.md).

## 3. Choix techniques

Chaque choix a une fiche dans [docs/decisions](decisions/README.md).

| Sujet | Choix | Raison |
|---|---|---|
| Cluster local | Kind | Il tourne dans Docker et se recrée avec Terraform. |
| Secrets | Sealed Secrets | Les secrets chiffrés restent dans Git, sans serveur à exploiter. |
| Orchestration ML | Prefect | Les flux sont du Python et tournent aussi sans Kubernetes. |
| Prévision | ARIMA, avec une tendance linéaire en secours | Léger, et utilisable avec peu d'historique. |
| Charge | k6 | Scripts versionnés et percentiles natifs. |
| Alertes | vmalert | Même langage de requête que les tableaux de bord. |
| Signature | Cosign, sans clé en CI et avec clé en local | Aucune clé longue durée à stocker dans GitHub. |

La plupart de ces fiches sont encore au statut « Proposed » : l'équipe doit les valider.

## 4. Données et modèle

Deux jeux de données servent à des usages différents.

| Jeu | Usage |
|---|---|
| Synthétique, généré par `data/generate_dataset.py` | CI, tests, scénarios. Il est reproductible et on peut y injecter une dérive ou un empoisonnement. |
| Kaggle « Credit Card Fraud Detection » | Choix des paramètres et évaluation sur des données réelles anonymisées. Il n'est pas versionné dans Git. |

Sur Kaggle, le découpage est chronologique : le test contient les transactions les plus récentes, avec 75 fraudes.

| Paramètres | Précision | Rappel | PR-AUC |
|---|---|---|---|
| Initiaux | 0,357 | 0,813 | 0,786 |
| `params.v2` (retenus) | 0,918 | 0,747 | 0,791 |

Le gain porte sur la précision : beaucoup moins de fausses alertes, contre un rappel un peu plus faible. Avec 75 fraudes de test, l'intervalle de confiance à 95 % de la PR-AUC va de 0,70 à 0,87.

### Recherche d'un meilleur modèle

La recherche a utilisé seulement la période d'entraînement, découpée dans l'ordre du temps. Ignorer `Time` et supprimer les doublons n'apporte rien. Parmi 42 réglages tirés au hasard et une petite forêt boostée, la forêt (`params.v3`) est la meilleure et la plus stable.

| Sur le test, une seule fois | Précision | Rappel | PR-AUC | Fausses alertes |
|---|---|---|---|---|
| `params.v2` | 0,918 | 0,747 | 0,791 | 5 |
| `params.v3` | 0,949 | 0,747 | 0,799 | 3 |

Le gain de PR-AUC est de 0,008, avec un intervalle à 95 % de -0,008 à 0,024. Il contient zéro : ce test ne prouve pas que v3 soit meilleur. Le pipeline garde donc v2, et v3 reste un candidat à réévaluer avec plus de données. Le rapport d'évaluation calcule désormais ces intervalles et le dit lui-même.

### Zone à vérifier

Un score entre 0,1 et 0,5 est accepté, mais il mérite une relecture humaine. Sur le test, cette zone contient 41 transactions, dont 4 fraudes : le rappel passe de 0,747 à 0,800 pour 41 lectures sur 56 961 transactions. La décision automatique ne change pas. Les 15 autres fraudes ont un score inférieur à 0,1 : il faudrait de nouvelles données, comme l'historique de la carte, pour les trouver.

**Limite ouverte.** Le contrôle Cleanlab refuse le jeu Kaggle : 16,2 % des fraudes y sont jugées suspectes, pour une limite de 1 %. Les seuils ont été réglés sur les données synthétiques. Nous ne les avons pas relâchés, car un seuil ajusté pour faire passer un jeu ne protège plus de rien. Le modèle Kaggle ne passe donc pas le pipeline complet. Voir [data/KAGGLE.md](../data/KAGGLE.md).

## 5. Résultats

Toutes les preuves sont dans [docs/evidence/runs](evidence/README.md) : journaux, captures, mesures et commandes.

Matériel : 24 processeurs logiques Intel, 15,7 Gio de RAM, dont 7,6 Gio pour Docker, Windows 11.

### 5.1 Vue d'ensemble

| Essai | Résultat | Verdict |
|---|---|---|
| Bout en bout, Compose | 3076 événements publiés, 3076 décisions stockées, aucun perdu | [Réussi](evidence/runs/E2E-20261224-01/summary.md) |
| Déploiement GitOps depuis `main`, Kind | 10 applications ArgoCD synchronisées et saines en 19 min, cinq images signées par la CI | [Réussi](evidence/runs/E2E-20261224-03/summary.md) |
| Déploiement GitOps depuis un clone local, Kind | 8 applications ArgoCD synchronisées et saines en 13 min | [Réussi](evidence/runs/E2E-20261224-02/summary.md) |
| Scénario 1, données empoisonnées | Données refusées, modèle actif inchangé, alerte émise | [Compose](evidence/runs/SC1-20261224-01/summary.md) et [Kind](evidence/runs/SC1-20261224-02/summary.md) : réussi |
| Scénario 2, dérive et réentraînement | Dérive détectée, nouveau modèle publié progressivement, sans requête perdue | [Compose](evidence/runs/SC2-20261224-01/summary.md) et [Kind](evidence/runs/SC2-20261224-03/summary.md) : réussi |
| Scénario 3, autoscaling prédictif | Retard Kafka maximal de 462 messages, contre 7972 sans prévision | [Réussi](evidence/runs/SC3-20261224-08/summary.md), avec des limites (5.4) |
| Charge normale, 50 requêtes/s | p99 de 11,4 ms pour un objectif de 20 ms | [Réussi](evidence/runs/LOAD-20261224-01/summary.md) |
| Pic x10 sur un seul réplica | p99 de 2683 ms | [Échec](evidence/runs/LOAD-20261224-02/summary.md) |
| Latence ajoutée à 1 pod sur 2 (50 ms) | Aucune requête perdue sur 4800, p99 de 63 ms pendant la panne | [Réussi](evidence/runs/CHAOS-20261224-01/summary.md) |
| Arrêt brutal d'un pod | Nouveau pod prêt en 12 s, 1 requête perdue sur 2400 | [Réussi](evidence/runs/CHAOS-20261224-02/summary.md) |

### 5.2 Scénario 1 : modèle empoisonné

5 % des étiquettes sont inversées dans les données d'entraînement. Cleanlab juge 1,31 % des lignes suspectes, pour une limite de 0,4 %, et arrête le pipeline. Aucun modèle n'est enregistré. Les quatre pods gardent la version 1 et la même empreinte SHA-256. L'alerte `PromotionBlocked` se déclenche.

### 5.3 Scénario 2 : dérive et réentraînement

Un nouveau profil de transactions est injecté. EvidentlyAI détecte une dérive sur 33 % des colonnes, et Prefect lance le réentraînement.

| Mesure (test synthétique) | Ancien modèle | Nouveau modèle |
|---|---|---|
| PR-AUC | 0,985 | 0,994 |
| Rappel | 0,722 | 0,928 |
| Précision | 1,000 | 0,989 |

Le nouveau modèle passe les contrôles et il est signé. Une modification dans Git lance sa mise en production : 25 % des pods, analyse automatique, 50 %, puis 100 %, en moins de 4 minutes. Sur 7201 requêtes envoyées pendant le changement, aucune n'échoue. Le retour à l'ancienne version se fait aussi par Git, en un peu plus de 4 minutes. Il a d'abord perdu 3 requêtes sur 7201, au moment où les anciens pods s'arrêtaient. Un délai de 5 secondes avant l'arrêt corrige ce défaut : la mise en production suivante n'a perdu aucune des 8401 requêtes.

Un premier canary avait été annulé automatiquement, à cause d'une erreur dans la requête d'analyse. L'ancienne version a continué de servir, ce qui valide aussi le mécanisme d'annulation.

### 5.4 Scénario 3 : autoscaling prédictif

Le trafic monte de 50 à 250 événements par seconde en 4 minutes. Un pod en traite environ 100.

| Mesure | Sans prévision | Avec prévision |
|---|---|---|
| Premier ajout de pods | 269 s | 158 s |
| Retard Kafka maximal | 7972 messages | 462 messages |
| p99 de `/predict` | 4,05 ms | 3,73 ms |
| Requêtes en échec | 0 sur 12001 | 0 sur 12001 |

La première version de la prévision ne servait à rien : elle publiait le débit actuel au lieu du débit futur. Deux causes ont été trouvées pendant les essais et corrigées. Le modèle n'avait pas de terme de tendance, et VictoriaMetrics masquait les 30 dernières secondes de mesures. Le détail est dans l'[ADR-0004](decisions/0004-forecast-model-prophet-vs-arima.md).

Après correction, la prévision dépasse 200 événements par seconde environ 80 s avant le trafic réel. C'est utile, mais loin de l'horizon visé de 5 minutes. Le premier ajout de pods a eu deux causes simultanées, la prévision et le retard Kafka ; le second vient de la prévision seule. Chaque configuration n'a été mesurée qu'une fois sur la version corrigée.

### 5.5 Charge

À 50 requêtes par seconde, un pod répond en 6 ms (p50) et 11,4 ms (p99). À 500 requêtes par seconde, un pod seul sature : l'objectif de 20 ms est manqué et presque toutes les requêtes attendent plus de 2 secondes, mais seules 2 sur 109 722 échouent. Un pic aussi brutal demande donc plusieurs pods déjà prêts.

### 5.6 Pannes provoquées

Les pannes sont injectées avec Chaos Mesh dans un espace de noms séparé, sous 20 requêtes par seconde.

- **Réseau lent.** Un pod sur deux répond avec 50 ms de retard pendant 5 minutes. Rien n'échoue, mais environ la moitié des requêtes dépasse 20 ms : Kubernetes continue d'envoyer du trafic à un pod lent tant qu'il répond. La latence revient à la normale dès la fin de la panne.
- **Pod tué.** Le service continue avec l'autre pod. Une seule requête échoue, celle que traitait le pod tué.

### 5.7 Audit de sécurité

La commande `python security/audit/run_audit.py` a contrôlé tout le dépôt et les six images. Son verdict global est **échec**, à cause d'une seule image.

| Contrôle | Résultat |
|---|---|
| Code (Semgrep) | Aucun problème bloquant |
| Secrets dans 730 fichiers et six images | Aucun |
| Configuration Kubernetes et Compose | Aucun problème bloquant, 3 exceptions datées |
| Dépendances et versions figées | Aucun problème |
| Images producer, inference-api, forecaster, console et training | Aucune faille grave corrigeable |
| Image runner (pipeline ML) | **78 failles graves ou critiques corrigeables** |
| Secrets scellés | 7 fichiers manquants au moment de l'audit, produits depuis avec la clé du cluster |

Dans l'image runner, 75 des 78 failles viennent du programme Cosign 2.4.1 et 3 de la bibliothèque Starlette. Cette image sert au réentraînement en local ; la CI ne la publie pas. La version 2.6.6 de Cosign garde 44 failles. La version 3.1.7 n'en a plus que 5, mais elle change le format des signatures : la migration demande de refaire les essais de signature. Elle reste ouverte, sans exception ajoutée pour masquer le résultat.

Le premier passage n'avait pas pu analyser cette image : la limite de 5 minutes était trop courte. Elle est maintenant de 20 minutes.

## 6. Console web

La console est l'entrée de la démonstration ([ADR-0021](decisions/0021-web-console.md)). Elle réunit ce qui demandait auparavant Grafana, MLflow et du SQL.

![Page En direct : scores, débit et prévision à 5 minutes](images/console-live.png)

| Page | Usage |
|---|---|
| En direct | Score des transactions, débit mesuré et débit prévu |
| Décisions | Recherche, filtres (dont « À vérifier »), détail et export CSV |
| Tester | Envoyer une transaction au modèle et voir son score |
| Modèle | Version en service, précision et rappel par version, dérive |
| Plateforme | État des services et alertes, avec l'action à faire |

![Page Tester : une fraude connue et son score](images/console-test.png)

Elle est en français et en anglais, en mode clair ou sombre, et s'affiche sur téléphone. Elle ne fait que lire. Elle n'a pas de connexion par mot de passe : elle reste donc sur la machine locale. Elle a été essayée sur Compose et sur Kind. Sur Compose, l'API, la base et les mesures ont été arrêtées tour à tour : chaque page touchée indique le service à vérifier, puis se rétablit seule.

## 7. Défauts trouvés en exécutant réellement la plateforme

Les tests automatisés validaient les fichiers. L'exécution réelle a montré des défauts qu'ils ne voyaient pas. Tous ceux de ce tableau sont corrigés ; les défauts de logique ont un test.

| Défaut | Effet |
|---|---|
| L'analyse du canary filtrait sur un label inexistant | Chaque mise à jour était annulée, même saine |
| La requête « zéro erreur 5xx » du guide avait le même filtre | Elle répondait toujours « aucune erreur » |
| Les métriques de dérive n'étaient pas envoyées par le flux Prefect | Panneaux vides et alerte de dérive impossible |
| Aucune métrique de CPU ni de mémoire | Exigence 3.4 du cahier des charges non couverte |
| La configuration de supervision n'était pas rechargée | Un changement dans Git restait sans effet |
| L'adresse du dépôt Helm de Sealed Secrets n'existait plus | `terraform apply` échouait |
| L'image MLflow et le dataset du producer manquaient sur Kubernetes | Pods bloqués au démarrage |
| Une application ArgoCD restait « OutOfSync » | État Git et cluster jamais identiques |
| La prévision publiait le débit actuel | Aucune avance sur le trafic |
| VictoriaMetrics masquait les 30 dernières secondes | Prévision et autoscaling en retard |
| L'API de test du chaos lisait le même groupe Kafka que la production | Elle prenait des transactions à la production |
| Un pod refusait les requêtes pendant son arrêt | Requêtes perdues à chaque changement de version |
| Le générateur de charge se bloquait pendant un pic | Mesure impossible |

## 8. Couverture du cahier des charges

« Atteint » signifie démontré par une preuve enregistrée. « Partiel » est expliqué dans la dernière colonne.

### Exigences fonctionnelles

| ID | État | Preuve ou manque |
|---|---|---|
| F-01 Flux de transactions | Atteint | 3076 événements publiés, 3076 décisions : [E2E-20261224-01](evidence/runs/E2E-20261224-01/summary.md) |
| F-02 Inférence antifraude | Atteint | Même essai, et latence de `/predict` : [LOAD-20261224-01](evidence/runs/LOAD-20261224-01/summary.md) |
| F-03 Journalisation | Atteint | Décisions dans PostgreSQL avec la version du modèle : [SC2-20261224-01](evidence/runs/SC2-20261224-01/summary.md) |
| F-04 CI/CD et GitOps | Atteint | GitHub Actions publie des images signées et ArgoCD déploie depuis `main` : [E2E-20261224-03](evidence/runs/E2E-20261224-03/summary.md) |
| F-05 Contrôles de sécurité | Atteint | Code, images, données et modèles contrôlés, artefacts signés : [SC1-20261224-02](evidence/runs/SC1-20261224-02/summary.md) et audit de sécurité (5.7) |
| F-06 Surveillance ML | Atteint | Dérive mesurée et visible dans Grafana : [SC2-20261224-03](evidence/runs/SC2-20261224-03/summary.md) |
| F-07 Réentraînement | Atteint | Déclenché par la dérive, évalué puis publié : même essai |
| F-08 Observabilité | Atteint | Quatre tableaux de bord : plateforme, cycle ML, autoscaling, ressources |
| F-09 Autoscaling prédictif | Partiel | La prévision participe à l'ajout des pods et réduit le retard maximal de 7972 à 462 messages : [SC3-20261224-08](evidence/runs/SC3-20261224-08/summary.md). L'avance réelle est d'environ 80 secondes, pour un horizon visé de 5 minutes. |
| F-10 Tests de résilience | Atteint | Deux pannes provoquées sous charge : [CHAOS-20261224-01](evidence/runs/CHAOS-20261224-01/summary.md) et [CHAOS-20261224-02](evidence/runs/CHAOS-20261224-02/summary.md) |

### Exigences non fonctionnelles

| ID | État | Preuve ou manque |
|---|---|---|
| NF-01 Performance, 20 ms | Partiel | Atteint à charge normale et pendant les montées en charge du scénario 3. Manqué lors d'un pic de 500 requêtes/s sur un seul réplica : [LOAD-20261224-02](evidence/runs/LOAD-20261224-02/summary.md) |
| NF-02 Disponibilité | Atteint | Aucune requête en échec pendant les deux mises en production de la version 2. Le retour arrière en a perdu 3 sur 7201 ; la cause est corrigée (section 7). |
| NF-03 Sécurité des secrets | Atteint | Aucun secret en clair dans Git. 7 secrets chiffrés, déchiffrés par le cluster : même essai |
| NF-04 Intégrité | Atteint | Modèle signé et vérifié avant promotion, version et empreinte exposées par l'API |
| NF-05 Traçabilité | Atteint | Lignage données, code, modèle dans chaque preuve |
| NF-06 Scalabilité | Atteint | 1 à 4 réplicas. Le quatrième ne consomme rien sur Kafka, qui n'a que 3 partitions. |
| NF-07 Maintenabilité | Atteint | Services séparés, configuration versionnée |
| NF-08 Résilience | Atteint | Modèle empoisonné refusé, canary en échec annulé automatiquement |

### Critères de réception (8.2)

| Critère | État |
|---|---|
| MVP de bout en bout | Atteint |
| Déploiement Kubernetes reproductible | Atteint, depuis `main`, sur un cluster local |
| Artefact non conforme bloqué, modèle actif conservé | Atteint |
| Dérive détectée et réentraînement déclenché | Atteint |
| Versions et métriques dans MLflow | Atteint |
| Métriques opérationnelles dans Grafana | Atteint |
| Charge et autoscaling prédictif documentés par des mesures | Atteint, avec une avance de 80 s au lieu de 5 min |

## 9. Limites

- **Prévision.** Elle prolonge une hausse déjà commencée. Un pic brutal que rien n'annonce reste imprévisible : l'avance est alors nulle, et c'est le retard Kafka qui déclenche l'ajout de pods.
- **Mesure.** Un seul PC, des essais non répétés et une mémoire presque pleine. Les écarts de quelques secondes entre deux essais ne sont pas significatifs.
- **Données.** Les scénarios 1 et 2 utilisent des données synthétiques. Leurs scores élevés ne disent rien de la détection de fraudes réelles ; le tableau Kaggle de la section 4 est la référence.
- **Capacité.** Kafka a 3 partitions pour 4 réplicas au maximum. Le quatrième pod ne sert que l'API HTTP.
- **Mise en production d'un modèle.** Il faut écrire le numéro de version dans Git. Avec l'alias `@champion`, un nouveau pod charge le nouveau modèle sans passer par le canary.
- **Haute disponibilité.** Redpanda, PostgreSQL et VictoriaMetrics ont un seul réplica. Le cluster n'empêche pas l'admission d'une image non signée : la vérification est faite avant, par le pipeline.
- **Alertes.** Elles sont visibles dans vmalert et Grafana, mais aucun canal d'envoi (e-mail, messagerie) n'est branché.
- **Image du pipeline ML.** Elle contient des failles connues, surtout dans Cosign 2.4.1 (section 5.7).
- **Secrets.** Ils sont chiffrés pour un seul cluster. Un cluster recréé demande de les chiffrer à nouveau ([secrets.md](runbooks/secrets.md)).

## 10. Utilisation de l'IA

Le modèle de détection est un XGBoost et la prévision une ARIMA : aucune IA générative ne tourne dans la plateforme.

Des assistants de code (Kiro et Claude, pilotés par un script d'orchestration) ont servi au développement. Ce script et ses consignes ne font pas partie de la livraison ; ils restent consultables dans l'historique Git. La phase finale (corrections, console web, essais du 24 décembre, preuves et rédaction de ce rapport) a été réalisée avec Claude Code. Les membres de l'équipe restent responsables du contenu et doivent pouvoir l'expliquer.

## 11. Rejouer la démonstration

1. Installation : [README](../README.md), puis [deploy.md](runbooks/deploy.md).
2. Déroulé des scénarios : [demo.md](runbooks/demo.md).
3. Exploitation : [index des guides](runbooks/README.md) (inspection, montée en charge, retour arrière, reprise).
4. Points encore ouverts : [handover.md](handover.md).
