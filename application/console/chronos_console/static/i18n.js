// Every sentence of the interface, in French and in English. {name} is replaced by a value.
const fr = {
  nav_home: "Accueil", platform_map: "Carte des services", open_console: "Ouvrir la console", try_one: "Tester une transaction", scroll_hint: "Faites défiler pour suivre une transaction", story_steps: "Étapes du récit", no_3d: "L’animation 3D n’est pas disponible sur cet appareil. Le texte dit la même chose.",
  s0_title: "Chaque paiement est jugé en quelques millisecondes", s0_text: "ChronosML détecte les fraudes dans un flux de transactions simulées, protège son modèle contre les données falsifiées et prépare ses serveurs avant la montée de la charge.",
  s1_title: "Les transactions arrivent en continu", s1_text: "Le producteur les envoie dans Redpanda, sur trois partitions. Le service de détection les lit dans l’ordre, sans en perdre.", s1_n1: "3 076", s1_l1: "transactions envoyées pendant l’essai complet", s1_n2: "3 076", s1_l2: "décisions enregistrées, aucune perte",
  s2_title: "Le modèle donne un score à chacune", s2_text: "Plus un cube est haut, plus la fraude est probable. Au-dessus du seuil de 0,5, la transaction est signalée. Ces cubes portent de vrais scores de la plateforme.", s2_n1: "11,4 ms", s2_l1: "pour 99 % des réponses, à 50 requêtes par seconde", s2_n2: "0,5", s2_l2: "le seuil qui sépare les deux décisions",
  s3_title: "Des données falsifiées sont arrêtées à la porte", s3_text: "Nous avons inversé 5 % des étiquettes d’entraînement. Le premier contrôle refuse le lot, aucun modèle n’est créé et l’ancien continue de servir.", s3_n1: "1,31 %", s3_l1: "de lignes jugées suspectes, pour une limite de 0,4 %", s3_n2: "4", s3_l2: "contrôles avant la mise en service",
  s4_title: "Un nouveau modèle remplace l’ancien sans coupure", s4_text: "Quand les données changent, un modèle est réentraîné, évalué et signé. Il prend ensuite 25 % du service, puis 50 %, puis tout, si les mesures restent bonnes.", s4_n1: "0", s4_l1: "requête perdue sur 7 201 pendant le remplacement", s4_n2: "33 %", s4_l2: "des variables avaient changé",
  s5_title: "La prévision ajoute des copies avant le pic", s5_text: "Une colonne par mesure de l’essai réel : le trafic en bleu, la prévision en orange, les copies du service en vert. La prévision passe devant le trafic d’environ 80 secondes. L’objectif de 5 minutes n’est pas atteint.", s5_n1: "462", s5_l1: "messages en attente au maximum, avec la prévision", s5_n2: "7 972", s5_l2: "sans la prévision",
  s6_title: "Voyez la plateforme travailler", s6_text: "La console montre les décisions, le modèle et l’état de chaque service.",
  note_producer: "Producteur", note_partitions: "Redpanda, 3 partitions", note_model: "Service de détection", note_threshold: "Seuil 0,5", note_flagged: "Signalées", note_passed: "Acceptées", note_poisoned: "Lot falsifié", note_gate: "Contrôle des données", note_active: "Modèle en service",
  note_pod1: "25 %", note_pod2: "50 %", note_pod34: "100 %", note_forecast: "Prévision", note_rate: "Trafic mesuré", note_pods: "Copies du service",
  skip: "Aller au contenu", theme_dark: "Mode sombre", theme_light: "Mode clair", other_language: "English",
  nav_live: "En direct", nav_decisions: "Décisions", nav_test: "Tester", nav_model: "Modèle", nav_platform: "Plateforme",
  footer: "Données de démonstration. Les heures sont celles de cet ordinateur.",
  loading: "Chargement…", retry: "Réessayer", close: "Fermer", updated: "Mis à jour à {time}", none: "Aucune donnée",
  p_5m: "5 minutes", p_15m: "15 minutes", p_1h: "1 heure", p_24h: "24 heures", p_7d: "7 jours",
  in_5m: "sur les 5 dernières minutes", in_15m: "sur les 15 dernières minutes", in_1h: "sur la dernière heure",
  in_24h: "sur les dernières 24 heures", in_7d: "sur les 7 derniers jours",
  period: "Période", table_view: "Voir en tableau", chart_view: "Voir en graphique",
  fraud: "Fraude", legit: "Légitime", unknown: "Inconnu",

  err_offline: "La console ne répond pas. Vérifiez que le service console est démarré, puis réessayez.",
  err_database_unavailable: "La base des décisions ne répond pas. Vérifiez le service postgres.",
  err_too_slow: "La recherche a pris trop de temps. Choisissez une période plus courte.",
  err_metrics_unavailable: "Les mesures ne sont pas disponibles. Vérifiez le service victoriametrics.",
  err_inference_unavailable: "Le service de détection ne répond pas. Vérifiez le service inference-api.",
  err_not_ready: "Le modèle n’est pas encore chargé. Attendez quelques secondes, puis réessayez.",
  err_validation_error: "Une valeur n’est pas acceptée : {message}", err_invalid_request: "Demande refusée : {message}",
  err_internal_error: "Une erreur inattendue s’est produite. Réessayez, puis regardez les journaux du service.",

  live_title_none: "Aucune transaction {period}", live_title: "{total} transactions analysées, {flagged} signalées",
  live_title_one: "{total} transactions analysées, 1 signalée", live_title_zero: "{total} transactions analysées, aucune signalée",
  live_ok: "Tout fonctionne. Résultats {period}.", live_alerts: "{n} alertes à regarder dans Plateforme. Résultats {period}.", live_alerts_one: "1 alerte à regarder dans Plateforme. Résultats {period}.",
  live_down: "Le service de détection n’est pas prêt. Regardez Plateforme.",
  live_empty_help: "Démarrez le producteur pour envoyer des transactions, ou choisissez une période plus longue.",
  pause: "Mettre en pause", resume: "Reprendre", paused: "En pause",
  chart_scores: "Score de fraude de chaque transaction", chart_load: "Transactions par seconde",
  key_flag: "Transaction signalée", key_dot: "Transaction légitime", key_dot_sample: "Transaction légitime (1 sur {n} affichée)",
  key_rate: "Débit mesuré", key_forecast: "Débit prévu 5 minutes avant", now: "maintenant", next5: "5 min à venir",
  threshold: "Seuil {value}", threshold_short: "seuil {value}", rate: "Débit", forecast: "Prévision",
  live_chart_label: "Scores de fraude et débit {period}, avec la prévision des 5 prochaines minutes",
  recent: "Dernières transactions signalées", recent_none: "Aucune transaction signalée {period}.", all_flagged: "Voir toutes les transactions signalées",
  right_now: "En ce moment", f_rate: "Débit", f_forecast: "Débit prévu dans 5 minutes", f_scoring: "Temps de calcul du modèle (p99)",
  f_lag: "Transactions en attente", f_replicas: "Copies du service", f_version: "Version du modèle",
  per_second: "{n}/s", p99_help: "p99 : 99 % des calculs sont plus rapides que cette valeur.",
  not_measured: "pas mesuré",

  dec_title: "Décisions", dec_lead: "Chaque transaction analysée, avec son score et la version du modèle qui a décidé.",
  result: "Résultat", o_all: "Toutes", o_fraud: "Signalées comme fraude", o_review: "À vérifier", o_legit: "Légitimes", o_missed: "Fraudes manquées", o_false_alarm: "Fausses alertes",
  search: "Identifiant", search_hint: "Début de l’identifiant", min_score: "Score minimum", reset: "Effacer les filtres", export: "Télécharger en CSV",
  c_time: "Heure", c_id: "Transaction", c_score: "Score", c_decision: "Décision", c_truth: "Réalité", c_version: "Version",
  more: "Afficher plus", shown: "{n} décisions affichées", dec_none: "Aucune décision ne correspond",
  dec_none_help: "Élargissez la période ou effacez les filtres.", bad_id: "Utilisez seulement des chiffres et les lettres a à f.",
  export_limit: "Le fichier contient au plus 10 000 lignes.",
  d_title: "Transaction", d_id: "Identifiant", d_created: "Décision prise le", d_sent: "Transaction envoyée le", d_delay: "Délai entre les deux",
  d_event: "Identifiant de l’événement", d_ref: "Message d’origine", d_truth: "Réalité connue", d_no_truth: "pas encore connue",
  v_caught: "Fraude bien détectée.", v_false: "Fausse alerte : la transaction était légitime.", v_missed: "Fraude manquée par le modèle.",
  v_ok: "Transaction légitime bien reconnue.", copy: "Copier l’identifiant", copied: "Identifiant copié",

  test_title: "Tester une transaction", test_lead: "Choisissez un exemple, changez les valeurs si vous voulez, puis demandez l’avis du modèle. Ce test n’est pas enregistré dans les décisions.",
  examples: "Exemples", ex_fraud: "Fraude connue", ex_legit: "Légitime connue", amount: "Montant", time: "Heure (secondes depuis le début du jeu de données)",
  advanced: "Variables V1 à V28", advanced_help: "Ces variables sont anonymes dans le jeu de données : elles résument la transaction sans révéler le client.",
  analyse: "Analyser", analysing: "Analyse…", bad_number: "Écrivez un nombre dans chaque case signalée.",
  res_none: "Le résultat s’affiche ici", res_none_help: "Choisissez un exemple, puis Analyser.",
  res_fraud: "Fraude probable", res_legit: "Transaction légitime",
  res_fraud_help: "Le score {score} atteint le seuil {threshold} : la transaction est signalée.",
  res_review: "À vérifier", res_review_help: "Le score {score} reste sous le seuil {threshold}, donc la transaction passe. Il est assez élevé pour mériter une vérification.",
  res_legit_help: "Le score {score} reste sous le seuil {threshold} : la transaction passe.",
  res_time: "Réponse reçue en", res_changed: "Les valeurs ont changé depuis ce résultat.",

  model_title: "La version {version} est en service", model_title_none: "Aucun modèle n’est en service",
  model_lead: "Une transaction est signalée quand son score atteint {threshold}.",
  versions: "Résultats par version", versions_note: "Précision : part des transactions signalées qui étaient de vraies fraudes. Rappel : part des vraies fraudes qui ont été signalées. À vérifier : transactions acceptées avec un score de 0,1 ou plus, à faire relire par une personne. Les calculs utilisent seulement les transactions dont la réalité est connue.",
  m_total: "Décisions", m_flagged: "Signalées", m_labelled: "Réalité connue", m_precision: "Précision", m_recall: "Rappel", m_recall_review: "Rappel avec vérification", in_service: "en service",
  quality: "Surveillance de la qualité", q_drift: "Changement des données", q_none: "Aucun changement important", q_drifted: "Changement détecté", q_share: "Part des variables qui ont changé",
  q_data: "Qualité des données", q_data_ok: "Aucun problème", q_data_bad: "Problèmes trouvés : {n}", q_perf: "Performance du modèle", q_perf_ok: "Normale", q_perf_bad: "En baisse",
  q_last: "Dernier contrôle", q_never: "Pas de contrôle ces dernières 24 heures",
  tools: "Outils", open_mlflow: "Ouvrir MLflow (versions et entraînements)", open_prefect: "Ouvrir Prefect (réentraînement)",
  open_grafana: "Ouvrir Grafana (tableaux de bord détaillés)", open_argocd: "Ouvrir ArgoCD (déploiements)",

  plat_ok: "Tous les services répondent", plat_bad: "{n} services à vérifier", plat_bad_one: "1 service à vérifier",
  plat_lead: "État des services, alertes en cours et mesures de la plateforme.",
  services: "Services", c_service: "Service", c_role: "Rôle", c_state: "État", s_up: "En marche", s_down: "Arrêté", s_partial: "{up} sur {total} en marche", s_not_ready: "Pas prêt",
  alerts: "Alertes en cours", alerts_none: "Aucune alerte en cours.", trends: "Mesures", of_service: "service {name}",
  t_latency: "Temps de réponse de l’API (p99)", t_latency_d: "Objectif : moins de 20 ms", t_lag: "Transactions en attente", t_lag_d: "Alerte au-dessus de 1 000",
  t_replicas: "Copies du service de détection", t_replicas_d: "De 1 à 4 selon la charge", t_rate: "Transactions par seconde", t_rate_d: "Une copie est prévue pour 100 par seconde",
  goal: "limite {value}",
  r_producer: "Envoie les transactions", r_inference_api: "Calcule les scores et décide", r_forecaster: "Prévoit la charge", r_redpanda: "Transporte les transactions",
  r_minio: "Garde les modèles et les données", r_victoriametrics: "Garde les mesures", r_grafana: "Affiche les tableaux de bord", r_postgres: "Garde les décisions", r_console: "Cette interface", r_keda_operator: "Ajoute ou retire des copies",
};
const en = {
  nav_home: "Home", platform_map: "Map of the services", open_console: "Open the console", try_one: "Test a transaction", scroll_hint: "Scroll to follow a transaction", story_steps: "Steps of the story", no_3d: "The 3D animation is not available on this device. The text says the same.",
  s0_title: "Every payment is judged in a few milliseconds", s0_text: "ChronosML detects fraud in a stream of simulated transactions, protects its model against tampered data and prepares its servers before the load rises.",
  s1_title: "Transactions arrive without a pause", s1_text: "The producer sends them to Redpanda, on three partitions. The detection service reads them in order and loses none.", s1_n1: "3,076", s1_l1: "transactions sent in the end-to-end run", s1_n2: "3,076", s1_l2: "decisions stored, none lost",
  s2_title: "The model gives each one a score", s2_text: "The higher the cube, the more likely the fraud. Above the threshold of 0.5 the transaction is flagged. These cubes carry real scores of the platform.", s2_n1: "11.4 ms", s2_l1: "for 99% of the answers, at 50 requests per second", s2_n2: "0.5", s2_l2: "the threshold between the two decisions",
  s3_title: "Tampered data stops at the gate", s3_text: "We flipped 5% of the training labels. The first check refuses the batch, no model is created and the previous one keeps serving.", s3_n1: "1.31%", s3_l1: "of the rows found suspicious, for a limit of 0.4%", s3_n2: "4", s3_l2: "checks before a model goes live",
  s4_title: "A new model replaces the old one without a break", s4_text: "When the data changes, a model is retrained, evaluated and signed. It then takes 25% of the service, then 50%, then all of it, if the measurements stay good.", s4_n1: "0", s4_l1: "requests lost out of 7,201 during the change", s4_n2: "33%", s4_l2: "of the variables had changed",
  s5_title: "The forecast adds copies before the peak", s5_text: "One column for each measurement of the real test: traffic in blue, forecast in orange, copies of the service in green. The forecast runs about 80 seconds ahead of the traffic. The goal of 5 minutes is not reached.", s5_n1: "462", s5_l1: "messages waiting at most, with the forecast", s5_n2: "7,972", s5_l2: "without the forecast",
  s6_title: "See the platform at work", s6_text: "The console shows the decisions, the model and the state of every service.",
  note_producer: "Producer", note_partitions: "Redpanda, 3 partitions", note_model: "Detection service", note_threshold: "Threshold 0.5", note_flagged: "Flagged", note_passed: "Accepted", note_poisoned: "Tampered batch", note_gate: "Data check", note_active: "Model in service",
  note_pod1: "25%", note_pod2: "50%", note_pod34: "100%", note_forecast: "Forecast", note_rate: "Measured traffic", note_pods: "Copies of the service",
  skip: "Skip to content", theme_dark: "Dark mode", theme_light: "Light mode", other_language: "Français",
  nav_live: "Live", nav_decisions: "Decisions", nav_test: "Test", nav_model: "Model", nav_platform: "Platform",
  footer: "Demonstration data. Times are those of this computer.",
  loading: "Loading…", retry: "Try again", close: "Close", updated: "Updated at {time}", none: "No data",
  p_5m: "5 minutes", p_15m: "15 minutes", p_1h: "1 hour", p_24h: "24 hours", p_7d: "7 days",
  in_5m: "in the last 5 minutes", in_15m: "in the last 15 minutes", in_1h: "in the last hour",
  in_24h: "in the last 24 hours", in_7d: "in the last 7 days",
  period: "Period", table_view: "Show as a table", chart_view: "Show as a chart",
  fraud: "Fraud", legit: "Legitimate", unknown: "Unknown",

  err_offline: "The console does not answer. Check that the console service is running, then try again.",
  err_database_unavailable: "The decision database does not answer. Check the postgres service.",
  err_too_slow: "The search took too long. Choose a shorter period.",
  err_metrics_unavailable: "The measurements are not available. Check the victoriametrics service.",
  err_inference_unavailable: "The detection service does not answer. Check the inference-api service.",
  err_not_ready: "The model is not loaded yet. Wait a few seconds, then try again.",
  err_validation_error: "A value is not accepted: {message}", err_invalid_request: "Request refused: {message}",
  err_internal_error: "Something unexpected failed. Try again, then read the logs of the service.",

  live_title_none: "No transactions {period}", live_title: "{total} transactions analysed, {flagged} flagged",
  live_title_one: "{total} transactions analysed, 1 flagged", live_title_zero: "{total} transactions analysed, none flagged",
  live_ok: "Everything is working. Results {period}.", live_alerts: "{n} alerts to check in Platform. Results {period}.", live_alerts_one: "1 alert to check in Platform. Results {period}.",
  live_down: "The detection service is not ready. Check Platform.",
  live_empty_help: "Start the producer to send transactions, or choose a longer period.",
  pause: "Pause", resume: "Resume", paused: "Paused",
  chart_scores: "Fraud score of each transaction", chart_load: "Transactions per second",
  key_flag: "Flagged transaction", key_dot: "Legitimate transaction", key_dot_sample: "Legitimate transaction (1 in {n} shown)",
  key_rate: "Measured rate", key_forecast: "Rate forecast 5 minutes earlier", now: "now", next5: "next 5 min",
  threshold: "Threshold {value}", threshold_short: "threshold {value}", rate: "Rate", forecast: "Forecast",
  live_chart_label: "Fraud scores and rate {period}, with the forecast for the next 5 minutes",
  recent: "Latest flagged transactions", recent_none: "No flagged transactions {period}.", all_flagged: "See all flagged transactions",
  right_now: "Right now", f_rate: "Rate", f_forecast: "Rate forecast in 5 minutes", f_scoring: "Model computing time (p99)",
  f_lag: "Transactions waiting", f_replicas: "Copies of the service", f_version: "Model version",
  per_second: "{n}/s", p99_help: "p99: 99% of the computations are faster than this value.",
  not_measured: "not measured",

  dec_title: "Decisions", dec_lead: "Every analysed transaction, with its score and the model version that decided.",
  result: "Result", o_all: "All", o_fraud: "Flagged as fraud", o_review: "To review", o_legit: "Legitimate", o_missed: "Missed frauds", o_false_alarm: "False alarms",
  search: "ID", search_hint: "Start of the ID", min_score: "Minimum score", reset: "Clear filters", export: "Download as CSV",
  c_time: "Time", c_id: "Transaction", c_score: "Score", c_decision: "Decision", c_truth: "Truth", c_version: "Version",
  more: "Show more", shown: "{n} decisions shown", dec_none: "No decision matches",
  dec_none_help: "Choose a longer period or clear the filters.", bad_id: "Use only digits and the letters a to f.",
  export_limit: "The file holds 10,000 rows at most.",
  d_title: "Transaction", d_id: "ID", d_created: "Decision made on", d_sent: "Transaction sent on", d_delay: "Time between the two",
  d_event: "Event ID", d_ref: "Original message", d_truth: "Known truth", d_no_truth: "not known yet",
  v_caught: "Fraud correctly detected.", v_false: "False alarm: the transaction was legitimate.", v_missed: "Fraud missed by the model.",
  v_ok: "Legitimate transaction correctly recognised.", copy: "Copy the ID", copied: "ID copied",

  test_title: "Test a transaction", test_lead: "Choose an example, change the values if you want, then ask the model. This test is not saved with the decisions.",
  examples: "Examples", ex_fraud: "Known fraud", ex_legit: "Known legitimate", amount: "Amount", time: "Time (seconds since the start of the dataset)",
  advanced: "Variables V1 to V28", advanced_help: "These variables are anonymous in the dataset: they summarise the transaction without revealing the customer.",
  analyse: "Analyse", analysing: "Analysing…", bad_number: "Enter a number in each marked field.",
  res_none: "The result appears here", res_none_help: "Choose an example, then Analyse.",
  res_fraud: "Probable fraud", res_legit: "Legitimate transaction",
  res_fraud_help: "The score {score} reaches the threshold {threshold}: the transaction is flagged.",
  res_review: "To review", res_review_help: "The score {score} stays below the threshold {threshold}, so the transaction passes. It is high enough to deserve a look.",
  res_legit_help: "The score {score} stays below the threshold {threshold}: the transaction passes.",
  res_time: "Answer received in", res_changed: "The values have changed since this result.",

  model_title: "Version {version} is in service", model_title_none: "No model is in service",
  model_lead: "A transaction is flagged when its score reaches {threshold}.",
  versions: "Results by version", versions_note: "Precision: share of the flagged transactions that were real frauds. Recall: share of the real frauds that were flagged. To review: accepted transactions with a score of 0.1 or more, for a person to read. The results use only the transactions whose truth is known.",
  m_total: "Decisions", m_flagged: "Flagged", m_labelled: "Truth known", m_precision: "Precision", m_recall: "Recall", m_recall_review: "Recall with review", in_service: "in service",
  quality: "Quality monitoring", q_drift: "Change in the data", q_none: "No significant change", q_drifted: "Change detected", q_share: "Share of the variables that changed",
  q_data: "Data quality", q_data_ok: "No problem", q_data_bad: "Problems found: {n}", q_perf: "Model performance", q_perf_ok: "Normal", q_perf_bad: "Declining",
  q_last: "Last check", q_never: "No check in the last 24 hours",
  tools: "Tools", open_mlflow: "Open MLflow (versions and training)", open_prefect: "Open Prefect (retraining)",
  open_grafana: "Open Grafana (detailed dashboards)", open_argocd: "Open ArgoCD (deployments)",

  plat_ok: "All services are responding", plat_bad: "{n} services to check", plat_bad_one: "1 service to check",
  plat_lead: "State of the services, current alerts and measurements of the platform.",
  services: "Services", c_service: "Service", c_role: "Role", c_state: "State", s_up: "Running", s_down: "Stopped", s_partial: "{up} of {total} running", s_not_ready: "Not ready",
  alerts: "Current alerts", alerts_none: "No current alerts.", trends: "Measurements", of_service: "service {name}",
  t_latency: "API response time (p99)", t_latency_d: "Objective: under 20 ms", t_lag: "Transactions waiting", t_lag_d: "Alert above 1,000",
  t_replicas: "Copies of the detection service", t_replicas_d: "From 1 to 4 depending on the load", t_rate: "Transactions per second", t_rate_d: "One copy is planned for 100 per second",
  goal: "limit {value}",
  r_producer: "Sends the transactions", r_inference_api: "Computes the scores and decides", r_forecaster: "Forecasts the load", r_redpanda: "Carries the transactions",
  r_minio: "Keeps the models and data", r_victoriametrics: "Keeps the measurements", r_grafana: "Shows the dashboards", r_postgres: "Keeps the decisions", r_console: "This interface", r_keda_operator: "Adds or removes copies",
};

// Alert name in observability/alerts/chronosml-rules.yml: [title, what to do].
const alertsFr = {
  ChronosmlTargetDown: ["Un service ne répond plus", "Vérifiez que le service est démarré et lisez ses journaux."],
  ModelInfoMissing: ["Aucun modèle n’est chargé", "Vérifiez MLflow et MinIO, puis redémarrez inference-api."],
  InferenceHighErrorRate: ["Trop d’erreurs du service de détection", "Plus de 5 % des demandes échouent. Lisez les journaux de inference-api."],
  InferenceLatencyP99AboveObjective: ["Réponses plus lentes que l’objectif de 20 ms", "Regardez la charge et le nombre de copies."],
  ConsumerLagHigh: ["Des transactions attendent", "Plus de 1 000 transactions en attente. Vérifiez que des copies s’ajoutent."],
  DeadLetterEventsIncreasing: ["Des transactions sont refusées", "Leur format n’est pas valide. Regardez la file transactions.dlq."],
  ForecastStale: ["La prévision de charge n’est plus à jour", "L’ajout de copies suit alors les transactions en attente. Vérifiez forecaster."],
  ForecastInvalid: ["La prévision de charge n’est pas valide", "Lisez les journaux de forecaster."],
  DriftDetected: ["Les données ont changé", "Un réentraînement peut être utile. Regardez Modèle."],
  DataQualityAlert: ["Problème de qualité des données", "Corrigez les données avant de réentraîner."],
  ModelPerformanceDegraded: ["Le modèle est moins bon qu’avant", "Comparez les versions dans Modèle."],
  DriftMonitorStale: ["Le contrôle des données n’a pas tourné depuis 1 heure", "Relancez le contrôle dans Prefect."],
  PromotionBlocked: ["Un nouveau modèle a été refusé", "Un contrôle de sécurité ou de qualité l’a bloqué. L’ancien modèle reste en service."],
};
const alertsEn = {
  ChronosmlTargetDown: ["A service has stopped answering", "Check that the service is running and read its logs."],
  ModelInfoMissing: ["No model is loaded", "Check MLflow and MinIO, then restart inference-api."],
  InferenceHighErrorRate: ["Too many errors from the detection service", "More than 5% of the requests fail. Read the inference-api logs."],
  InferenceLatencyP99AboveObjective: ["Answers slower than the 20 ms objective", "Check the load and the number of copies."],
  ConsumerLagHigh: ["Transactions are waiting", "More than 1,000 transactions are waiting. Check that copies are being added."],
  DeadLetterEventsIncreasing: ["Transactions are being refused", "Their format is not valid. Look at the transactions.dlq queue."],
  ForecastStale: ["The load forecast is out of date", "Copies are then added from the waiting transactions. Check forecaster."],
  ForecastInvalid: ["The load forecast is not valid", "Read the forecaster logs."],
  DriftDetected: ["The data has changed", "Retraining may help. See Model."],
  DataQualityAlert: ["Data quality problem", "Fix the data before retraining."],
  ModelPerformanceDegraded: ["The model is worse than before", "Compare the versions in Model."],
  DriftMonitorStale: ["The data check has not run for 1 hour", "Run the check again in Prefect."],
  PromotionBlocked: ["A new model was refused", "A security or quality check blocked it. The previous model stays in service."],
};

const saved = (() => { try { return localStorage.getItem("chronosml-language"); } catch { return null; } })();
export let language = saved === "en" || saved === "fr" ? saved : (navigator.language || "fr").startsWith("en") ? "en" : "fr";
export function setLanguage(value) {
  language = value;
  try { localStorage.setItem("chronosml-language", value); } catch { /* private window: kept for this visit only */ }
}
const words = () => (language === "en" ? en : fr);
export const has = (key) => key in words();
export function t(key, values = {}) {
  return (words()[key] ?? key).replace(/\{(\w+)\}/g, (all, name) => (name in values ? String(values[name]) : all));
}
/** Text for a count: the key followed by _one when there is exactly one. */
export const counted = (key, n, values = {}) => t(n === 1 ? key + "_one" : key, { n: number(n), ...values });
export const alertText = (name) => (language === "en" ? alertsEn : alertsFr)[name] || [name, ""];
const locale = () => (language === "en" ? "en-GB" : "fr-FR");
export const number = (value, digits = 0) =>
  new Intl.NumberFormat(locale(), { maximumFractionDigits: digits }).format(value);
export const score = (value) =>
  new Intl.NumberFormat(locale(), { minimumFractionDigits: 3, maximumFractionDigits: 3 }).format(value);
export const percent = (value) =>
  new Intl.NumberFormat(locale(), { style: "percent", maximumFractionDigits: 1 }).format(value);
export const clock = (date, seconds = true) =>
  new Intl.DateTimeFormat(locale(), { hour: "2-digit", minute: "2-digit", ...(seconds && { second: "2-digit" }) }).format(new Date(date));
export const dateTime = (date) =>
  new Intl.DateTimeFormat(locale(), { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" }).format(new Date(date));
export const day = (date) =>
  new Intl.DateTimeFormat(locale(), { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }).format(new Date(date));
export function duration(seconds) {
  if (seconds < 1) return number(seconds * 1000, seconds < 0.1 ? 1 : 0) + " ms";
  if (seconds < 120) return number(seconds, 1) + " s";
  return number(seconds / 60) + " min";
}
export const dictionaries = { fr, en, alertsFr, alertsEn };
