// Every sentence of the interface, in French and in English. {name} is replaced by a value.
const fr = {
  skip: "Aller au contenu", theme_dark: "Mode sombre", theme_light: "Mode clair", other_language: "English", footer: "Données de démonstration. Les heures sont celles de cet ordinateur.",
  loading: "Chargement…", retry: "Réessayer", close: "Fermer", updated: "Mis à jour à {time}", none: "Aucune donnée", p_5m: "5 minutes", p_15m: "15 minutes", p_1h: "1 heure", p_24h: "24 heures",
  p_7d: "7 jours", in_5m: "sur les 5 dernières minutes", in_15m: "sur les 15 dernières minutes", in_1h: "sur la dernière heure", in_24h: "sur les dernières 24 heures",
  in_7d: "sur les 7 derniers jours", period: "Période", table_view: "Voir en tableau", chart_view: "Voir en graphique", fraud: "Fraude", legit: "Légitime", unknown: "Inconnu",
  err_offline: "La console ne répond pas. Vérifiez que le service console est démarré, puis réessayez.", err_database_unavailable: "La base des décisions ne répond pas. Vérifiez le service postgres.",
  err_too_slow: "La recherche a pris trop de temps. Choisissez une période plus courte.", err_metrics_unavailable: "Les mesures ne sont pas disponibles. Vérifiez le service victoriametrics.",
  err_inference_unavailable: "Le service de détection ne répond pas. Vérifiez le service inference-api.",
  err_not_ready: "Le modèle n’est pas encore chargé. Attendez quelques secondes, puis réessayez.", err_validation_error: "Une valeur n’est pas acceptée : {message}",
  err_invalid_request: "Demande refusée : {message}", err_internal_error: "Une erreur inattendue s’est produite. Réessayez, puis regardez les journaux du service.",
  live_title_none: "Aucune transaction {period}", live_ok: "Flux en direct", ov_waiting: "{n} transactions en attente",
  live_empty_help: "Démarrez le producteur pour envoyer des transactions, ou choisissez une période plus longue.", pause: "Mettre en pause", resume: "Reprendre", paused: "En pause",
  chart_scores: "Score de fraude de chaque transaction", chart_load: "Transactions par seconde", key_flag: "Transaction signalée", key_dot: "Transaction légitime",
  key_dot_sample: "Transaction légitime (1 sur {n} affichée)", key_rate: "Débit mesuré", key_forecast: "Débit prévu 5 minutes avant", now: "maintenant", next5: "5 min à venir",
  threshold: "Seuil {value}", threshold_short: "seuil {value}", rate: "Débit", forecast: "Prévision",
  live_chart_label: "Scores de fraude et débit {period}, avec la prévision des 5 prochaines minutes", recent_none: "Aucune transaction signalée", f_rate: "Débit",
  f_forecast: "Prévu dans 5 min", f_lag: "En attente", f_replicas: "Copies du service", f_version: "Version du modèle", per_second: "{n}/s", not_measured: "pas mesuré",
  result: "Résultat", o_all: "Toutes", o_fraud: "Signalées", o_review: "À vérifier", o_legit: "Légitimes", o_missed: "Fraudes manquées", o_false_alarm: "Fausses alertes", search: "Identifiant",
  search_hint: "Début de l’identifiant", min_score: "Score minimum", reset: "Effacer les filtres", export: "Télécharger en CSV", c_time: "Heure", c_id: "Transaction", c_score: "Score",
  c_decision: "Décision", c_truth: "Réalité", c_version: "Version", more: "Afficher plus", shown: "{n} décisions affichées", dec_none: "Aucune décision ne correspond",
  dec_none_help: "Élargissez la période ou effacez les filtres.", bad_id: "Utilisez seulement des chiffres et les lettres a à f.", export_limit: "Le fichier contient au plus 10 000 lignes.",
  d_title: "Transaction", d_id: "Identifiant", d_created: "Décision prise le", d_sent: "Transaction envoyée le", d_delay: "Délai entre les deux", d_event: "Identifiant de l’événement",
  d_ref: "Message d’origine", d_truth: "Réalité connue", d_no_truth: "pas encore connue", v_caught: "Fraude bien détectée.", v_false: "Fausse alerte : la transaction était légitime.",
  v_missed: "Fraude manquée par le modèle.", v_ok: "Transaction légitime bien reconnue.", copy: "Copier l’identifiant", copied: "Identifiant copié", examples: "Exemples", ex_fraud: "Fraude connue",
  ex_legit: "Légitime connue", amount: "Montant", time: "Instant (en secondes)", advanced: "Variables V1 à V28", analyse: "Analyser", analysing: "Analyse…",
  bad_number: "Écrivez un nombre dans chaque case signalée.", res_none: "Le résultat s’affiche ici", res_none_help: "Choisissez un exemple, puis Analyser.", res_fraud: "Fraude probable",
  res_legit: "Transaction légitime", res_review: "À vérifier", res_time: "Réponse en", res_changed: "Les valeurs ont changé depuis ce résultat.", model_title: "Version {version} en service",
  model_title_none: "Aucun modèle n’est en service", versions: "Résultats par version", m_total: "Décisions", m_flagged: "Signalées", m_precision: "Précision", m_recall: "Rappel",
  m_recall_review: "Rappel + vérification", in_service: "en service", fate: "Que sont devenues les {n} vraies fraudes jugées par la version {version} ?", fate_caught: "Signalées",
  fate_review: "À vérifier", fate_missed: "Manquées", shot_open: "Agrandir la capture : {name}", shot_grafana: "Grafana, vue générale", shot_scaling: "Grafana, montée en charge",
  shot_mlflow: "MLflow, versions du modèle", shot_prefect: "Prefect, réentraînement", q_none: "Aucun changement important", q_drifted: "Changement détecté", q_share: "Variables qui ont changé",
  q_data: "Qualité des données", q_data_ok: "Aucun problème", q_perf: "Performance du modèle", q_perf_ok: "Normale", q_perf_bad: "En baisse", q_last: "Dernier contrôle",
  open_mlflow: "Ouvrir MLflow (versions et entraînements)", open_prefect: "Ouvrir Prefect (réentraînement)", open_grafana: "Ouvrir Grafana (tableaux de bord détaillés)",
  plat_ok: "Tous les services répondent", plat_bad: "{n} services à vérifier", plat_bad_one: "1 service à vérifier", services: "Services", c_state: "État",
  s_up: "En marche", s_down: "Arrêté", s_partial: "{up} sur {total} en marche", s_not_ready: "Pas prêt", alerts: "Alertes en cours", t_scoring_p99: "Temps de calcul du modèle (p99)",
  t_lag: "Transactions en attente", t_replicas: "Copies du service de détection", t_rate: "Transactions par seconde", goal: "limite {value}", r_producer: "Envoie les transactions",
  r_inference_api: "Calcule les scores et décide", r_forecaster: "Prévoit la charge", r_redpanda: "Transporte les transactions", r_minio: "Garde les modèles et les données",
  r_victoriametrics: "Garde les mesures", r_grafana: "Affiche les tableaux de bord", r_postgres: "Garde les décisions", r_console: "Cette interface", r_keda_operator: "Ajoute ou retire des copies",
  menu: "Menu", nav_overview: "Vue d’ensemble", group_fraud: "Détection de fraude", nav_live: "Transactions en direct", nav_test: "Tester une transaction", nav_decisions: "Historique des décisions",
  group_ml: "Machine learning", nav_performance: "Performance du modèle", nav_versions: "Versions du modèle", nav_drift: "Suivi de la dérive", group_infra: "Infrastructure",
  nav_services: "Santé des services", nav_scaling: "Montée en charge prédictive", nav_alerts: "Alertes", group_demo: "Centre de démonstration", nav_demo_poisoning: "Données falsifiées",
  nav_demo_drift: "Dérive des données", nav_demo_spike: "Pic de trafic", group_tools: "Outils externes", nav_grafana: "Grafana", nav_mlflow: "MLflow", nav_prefect: "Prefect", nav_argocd: "Argo CD",
  live_down: "Service de détection non prêt", open_argocd: "Ouvrir Argo CD (déploiements)", ov_ok: "Tout fonctionne", ov_version: "version {version}", ov_not_checked: "Pas contrôlé",
  fate_none: "Aucune fraude connue sur cette période", fate_none_help: "Choisissez une période plus longue.", measure: "Mesure", m_precision_d: "signalements justes", m_recall_d: "fraudes signalées",
  m_recall_review_d: "avec les scores à vérifier", cmp_title: "Version 1 contre version 2", pr_auc: "PR-AUC", v1: "Version 1", v2: "Version 2", see_drift: "Voir la démonstration",
  dr_unknown: "L’état des données n’est pas disponible", dr_never: "Pas de contrôle depuis 24 h", with_limit: "{value} (limite {limit})", limit: "Limite", cell_wait: "à tester", cell_same: "stable",
  cell_changed: "a changé", s_off: "pas mesuré ici", al_title: "{n} alertes en cours", al_title_one: "1 alerte en cours", al_none: "Aucune alerte",
  al_unknown: "L’état des alertes n’est pas disponible", al_rules: "Règles surveillées", al_on: "En cours", al_off: "Calme", al_count: "{n} en cours", lv_critical: "Critique", lv_warning: "Attention",
  lv_info: "Information", run_demo: "Lancer la démonstration", replay: "Rejouer", restart: "Recommencer", position: "Position dans l’essai", replay_note: "Rejeu d’un essai réel, 24 décembre 2026",
  elapsed: "{time} s depuis le début de l’essai", ready_to_run: "Prêt", finished: "Terminé", ss_wait: "en attente", ss_run: "en cours", ss_good: "réussi", ss_bad: "refusé", ss_skip: "non exécuté",
  st_prepare_clean_data: "Préparer les données", st_validate_data: "Contrôler les données", st_train: "Entraîner", st_evaluate: "Comparer à l’ancien", st_register_candidate: "Enregistrer la version",
  st_scan_model: "Analyser les fichiers", st_sign: "Signer", st_verify: "Vérifier la signature", st_request_approval: "Demander l’approbation", st_promote: "Mettre en service",
  poisoning_scene: "Le lot d’entraînement, contrôlé par Cleanlab", poisoning_canvas: "Lignes du lot d’entraînement ; les lignes suspectes sont en orange",
  poisoning_count: "{n} lignes contrôlées, {issues} suspectes", poisoning_sound: "Lignes sans problème", poisoning_suspect: "Lignes suspectes",
  poisoning_verdict: "Lot refusé, la version 1 reste en service", poisoning_all: "Lignes suspectes", poisoning_fraud: "Suspectes parmi les fraudes", drift_step1: "Comparer les données",
  drift_step2: "Entraîner la version 2", drift_step3: "Comparer les versions", drift_step4: "Remplacer peu à peu", drift_part1: "15 variables comparées à l’entraînement",
  drift_part2: "Les étapes du réentraînement", drift_part3: "Sur les mêmes données de test", drift_part4: "Copies du service de détection", drift_share: "Version 2 : {share} du service",
  drift_time: "Durée du réentraînement", drift_requests: "Requêtes envoyées pendant l’essai", lost: "Requêtes perdues", p99: "Temps de réponse (p99)", ms: "{n} ms", sec: "{n} s",
  spike_with: "Avec la prévision", spike_without: "Sans la prévision", spike_copies: "Copies du service :", spike_waiting: "Messages en attente :", spike_lag: "Messages en attente",
  spike_rate: "Transactions par seconde", spike_clock: "{time} depuis le début du pic", spike_first: "Premier ajout de copies", spike_max: "Messages en attente, maximum", tool_here: "Disponible",
  waves: "Applications, par vague de déploiement", wave: "Vague {n}", ratio: "{a} sur {b}", details: "Détails", see_all: "Tout voir", instead_of: "contre {value} sans la prévision",
  before: "{value} avant", k_total: "Transactions", k_flagged: "Fraudes signalées", k_recall: "Fraudes repérées", k_recall_help: "dont {n} signalées, le reste à vérifier", k_rate: "Débit",
  k_p99: "Temps de calcul (p99)", k_lag: "En attente", k_share: "{n} du trafic", k_delay: "Délai de décision", k_load: "Charge des copies", k_load_help: "100 transactions/s par copie",
  k_raised: "Règles déclenchées", k_apps: "Applications déployées", k_release: "Durée de la mise en service", k_checked: "Lignes contrôlées", k_blocked: "Étapes bloquées",
  k_created: "Modèles créés", dim_detection: "Détection", dim_model: "Modèle", dim_data: "Données", dim_services: "Services", dim_copies: "Copies du service", ch_frauds: "Fraudes dans le temps",
  ch_fate: "Devenir des fraudes réelles", ch_map: "Plateforme en direct", ch_last: "Dernières fraudes signalées", ch_traffic: "Trafic mesuré et prévu, par seconde",
  ch_scores: "Répartition des scores", ch_uptime: "Disponibilité", ch_confusion: "Décisions et réalité", ch_threshold: "Simulateur de seuil", ch_versions: "Décisions par version",
  ch_promotion: "Mise en service de la version 2", ch_release: "Remplacement progressif", ch_profile: "Profil de la transaction (V1 à V28)", ch_limits: "Mesures et limites",
  fate_real: "fraudes réelles", real_fraud: "Vraies fraudes", real_legit: "Vraies transactions légitimes", said_fraud: "Signalée", said_legit: "Acceptée", cm_caught: "fraudes trouvées",
  cm_missed: "fraudes acceptées", cm_false: "fausses alertes", cm_right: "bien acceptées", th_value: "Seuil essayé", threshold_name: "Seuil", replaced: "remplacée", stage: "Étape {n}",
  dr_share: "Part des variables qui ont changé", dr_strength: "Force du changement par variable", q_share_short: "ont changé", recorded: "Essai du 24 décembre 2026",
  sc_ok: "File sous contrôle", capacity: "Capacité des copies", map_lag: "{n} en attente", map_copies: "{n} copies", map_copies_one: "1 copie", map_flagged: "{n} signalées", map_forecast: "prévu : {n}", al_now: "À traiter",
  res_title: "Résultat", res_past: "Tests de cette visite", short_fraud: "Fraude", short_review: "À vérifier", short_legit: "Légitime", tool_start: "Démarrer l’outil, puis ouvrir {address}",
  minimum: "Minimum", gate_checks: "Contrôles avant la mise en service", chk_absolute_pr_auc: "PR-AUC, seuil absolu", chk_absolute_recall: "Rappel, seuil absolu",
  chk_absolute_precision: "Précision, seuil absolu", chk_relative_pr_auc: "PR-AUC face à la version 1", chk_relative_recall: "Rappel face à la version 1", run_retraining: "Réentraînement réussi",
  run_refused: "Lot falsifié refusé",
};
const en = {
  skip: "Skip to content", theme_dark: "Dark mode", theme_light: "Light mode", other_language: "Français", footer: "Demonstration data. Times are those of this computer.", loading: "Loading…",
  retry: "Try again", close: "Close", updated: "Updated at {time}", none: "No data", p_5m: "5 minutes", p_15m: "15 minutes", p_1h: "1 hour", p_24h: "24 hours", p_7d: "7 days",
  in_5m: "in the last 5 minutes", in_15m: "in the last 15 minutes", in_1h: "in the last hour", in_24h: "in the last 24 hours", in_7d: "in the last 7 days", period: "Period",
  table_view: "Show as a table", chart_view: "Show as a chart", fraud: "Fraud", legit: "Legitimate", unknown: "Unknown",
  err_offline: "The console does not answer. Check that the console service is running, then try again.",
  err_database_unavailable: "The decision database does not answer. Check the postgres service.", err_too_slow: "The search took too long. Choose a shorter period.",
  err_metrics_unavailable: "The measurements are not available. Check the victoriametrics service.",
  err_inference_unavailable: "The detection service does not answer. Check the inference-api service.", err_not_ready: "The model is not loaded yet. Wait a few seconds, then try again.",
  err_validation_error: "A value is not accepted: {message}", err_invalid_request: "Request refused: {message}",
  err_internal_error: "Something unexpected failed. Try again, then read the logs of the service.", live_title_none: "No transactions {period}", live_ok: "Live stream",
  ov_waiting: "{n} transactions waiting", live_empty_help: "Start the producer to send transactions, or choose a longer period.", pause: "Pause", resume: "Resume", paused: "Paused",
  chart_scores: "Fraud score of each transaction", chart_load: "Transactions per second", key_flag: "Flagged transaction", key_dot: "Legitimate transaction",
  key_dot_sample: "Legitimate transaction (1 in {n} shown)", key_rate: "Measured rate", key_forecast: "Rate forecast 5 minutes earlier", now: "now", next5: "next 5 min",
  threshold: "Threshold {value}", threshold_short: "threshold {value}", rate: "Rate", forecast: "Forecast",
  live_chart_label: "Fraud scores and rate {period}, with the forecast for the next 5 minutes", recent_none: "No flagged transaction", f_rate: "Rate", f_forecast: "Forecast in 5 min",
  f_lag: "Waiting", f_replicas: "Copies of the service", f_version: "Model version", per_second: "{n}/s", not_measured: "not measured", result: "Result", o_all: "All", o_fraud: "Flagged",
  o_review: "To review", o_legit: "Legitimate", o_missed: "Missed frauds", o_false_alarm: "False alarms", search: "ID", search_hint: "Start of the ID", min_score: "Minimum score",
  reset: "Clear filters", export: "Download as CSV", c_time: "Time", c_id: "Transaction", c_score: "Score", c_decision: "Decision", c_truth: "Truth", c_version: "Version", more: "Show more",
  shown: "{n} decisions shown", dec_none: "No decision matches", dec_none_help: "Choose a longer period or clear the filters.", bad_id: "Use only digits and the letters a to f.",
  export_limit: "The file holds 10,000 rows at most.", d_title: "Transaction", d_id: "ID", d_created: "Decision made on", d_sent: "Transaction sent on", d_delay: "Time between the two",
  d_event: "Event ID", d_ref: "Original message", d_truth: "Known truth", d_no_truth: "not known yet", v_caught: "Fraud correctly detected.", v_false: "False alarm: the transaction was legitimate.",
  v_missed: "Fraud missed by the model.", v_ok: "Legitimate transaction correctly recognised.", copy: "Copy the ID", copied: "ID copied", examples: "Examples", ex_fraud: "Known fraud",
  ex_legit: "Known legitimate", amount: "Amount", time: "Time (in seconds)", advanced: "Variables V1 to V28", analyse: "Analyse", analysing: "Analysing…",
  bad_number: "Enter a number in each marked field.", res_none: "The result appears here", res_none_help: "Choose an example, then Analyse.", res_fraud: "Probable fraud",
  res_legit: "Legitimate transaction", res_review: "To review", res_time: "Answered in", res_changed: "The values have changed since this result.", model_title: "Version {version} in service",
  model_title_none: "No model is in service", versions: "Results by version", m_total: "Decisions", m_flagged: "Flagged", m_precision: "Precision", m_recall: "Recall",
  m_recall_review: "Recall + review", in_service: "in service", fate: "What became of the {n} real frauds judged by version {version}?", fate_caught: "Flagged", fate_review: "To review",
  fate_missed: "Missed", shot_open: "Enlarge the screenshot: {name}", shot_grafana: "Grafana, overview", shot_scaling: "Grafana, scaling", shot_mlflow: "MLflow, model versions",
  shot_prefect: "Prefect, retraining", q_none: "No significant change", q_drifted: "Change detected", q_share: "Variables that changed", q_data: "Data quality", q_data_ok: "No problem",
  q_perf: "Model performance", q_perf_ok: "Normal", q_perf_bad: "Declining", q_last: "Last check", open_mlflow: "Open MLflow (versions and training)", open_prefect: "Open Prefect (retraining)",
  open_grafana: "Open Grafana (detailed dashboards)", plat_ok: "All services are responding", plat_bad: "{n} services to check", plat_bad_one: "1 service to check", services: "Services",
  c_state: "State", s_up: "Running", s_down: "Stopped", s_partial: "{up} of {total} running", s_not_ready: "Not ready", alerts: "Current alerts",
  t_scoring_p99: "Model scoring time (p99)", t_lag: "Transactions waiting", t_replicas: "Copies of the detection service", t_rate: "Transactions per second", goal: "limit {value}",
  r_producer: "Sends the transactions", r_inference_api: "Computes the scores and decides", r_forecaster: "Forecasts the load", r_redpanda: "Carries the transactions",
  r_minio: "Keeps the models and data", r_victoriametrics: "Keeps the measurements", r_grafana: "Shows the dashboards", r_postgres: "Keeps the decisions", r_console: "This interface",
  r_keda_operator: "Adds or removes copies", menu: "Menu", nav_overview: "Overview", group_fraud: "Fraud Detection", nav_live: "Live Transactions", nav_test: "Test Transaction",
  nav_decisions: "Decision History", group_ml: "Machine Learning", nav_performance: "Model Performance", nav_versions: "Model Versions", nav_drift: "Drift Monitoring", group_infra: "Infrastructure",
  nav_services: "Service Health", nav_scaling: "Predictive Scaling", nav_alerts: "Alerts", group_demo: "Demonstration Center", nav_demo_poisoning: "Data Poisoning", nav_demo_drift: "Data Drift",
  nav_demo_spike: "Traffic Spike", group_tools: "External Tools", nav_grafana: "Grafana", nav_mlflow: "MLflow", nav_prefect: "Prefect", nav_argocd: "Argo CD", live_down: "Detection service not ready",
  open_argocd: "Open Argo CD (deployments)", ov_ok: "All systems running", ov_version: "version {version}", ov_not_checked: "Not checked", fate_none: "No known fraud over this period",
  fate_none_help: "Choose a longer period.", measure: "Measurement", m_precision_d: "flags that were right", m_recall_d: "frauds flagged", m_recall_review_d: "with the scores to review",
  cmp_title: "Version 1 against version 2", pr_auc: "PR-AUC", v1: "Version 1", v2: "Version 2", see_drift: "See the demonstration", dr_unknown: "The state of the data is not available",
  dr_never: "No check for 24 hours", with_limit: "{value} (limit {limit})", limit: "Limit", cell_wait: "to test", cell_same: "stable", cell_changed: "changed", s_off: "not measured here",
  al_title: "{n} current alerts", al_title_one: "1 current alert", al_none: "No alert", al_unknown: "The state of the alerts is not available", al_rules: "Watched rules", al_on: "Active",
  al_off: "Quiet", al_count: "{n} active", lv_critical: "Critical", lv_warning: "Warning", lv_info: "Information", run_demo: "Run the demonstration", replay: "Replay", restart: "Restart",
  position: "Position in the test", replay_note: "Replay of a real test, 24 December 2026", elapsed: "{time} s since the start of the test", ready_to_run: "Ready", finished: "Finished",
  ss_wait: "waiting", ss_run: "running", ss_good: "passed", ss_bad: "refused", ss_skip: "not run", st_prepare_clean_data: "Prepare the data", st_validate_data: "Check the data", st_train: "Train",
  st_evaluate: "Compare with the previous", st_register_candidate: "Register the version", st_scan_model: "Scan the files", st_sign: "Sign", st_verify: "Verify the signature",
  st_request_approval: "Request the approval", st_promote: "Promote", poisoning_scene: "The training batch, checked by Cleanlab",
  poisoning_canvas: "Rows of the training batch; the suspicious rows are in orange", poisoning_count: "{n} rows checked, {issues} suspicious", poisoning_sound: "Sound rows",
  poisoning_suspect: "Suspicious rows", poisoning_verdict: "Batch refused, version 1 stays in service", poisoning_all: "Suspicious rows", poisoning_fraud: "Suspicious among the frauds",
  drift_step1: "Compare the data", drift_step2: "Train version 2", drift_step3: "Compare the versions", drift_step4: "Replace step by step", drift_part1: "15 variables compared with the training",
  drift_part2: "The steps of the retraining", drift_part3: "On the same test data", drift_part4: "Copies of the detection service", drift_share: "Version 2: {share} of the service",
  drift_time: "Duration of the retraining", drift_requests: "Requests sent during the test", lost: "Requests lost", p99: "Response time (p99)", ms: "{n} ms", sec: "{n} s",
  spike_with: "With the forecast", spike_without: "Without the forecast", spike_copies: "Copies of the service:", spike_waiting: "Messages waiting:", spike_lag: "Messages waiting",
  spike_rate: "Transactions per second", spike_clock: "{time} since the start of the peak", spike_first: "First copies added", spike_max: "Messages waiting, highest", tool_here: "Available",
  waves: "Applications, by deployment wave", wave: "Wave {n}", ratio: "{a} of {b}", details: "Details", see_all: "See all", instead_of: "against {value} without the forecast",
  before: "{value} before", k_total: "Transactions", k_flagged: "Frauds flagged", k_recall: "Frauds caught", k_recall_help: "{n} flagged, the rest to review", k_rate: "Rate",
  k_p99: "Scoring time (p99)", k_lag: "Waiting", k_share: "{n} of the traffic", k_delay: "Time to decision", k_load: "Load of the copies", k_load_help: "100 transactions/s per copy",
  k_raised: "Rules raised", k_apps: "Deployed applications", k_release: "Duration of the release", k_checked: "Rows checked", k_blocked: "Steps blocked", k_created: "Models created",
  dim_detection: "Detection", dim_model: "Model", dim_data: "Data", dim_services: "Services", dim_copies: "Copies of the service", ch_frauds: "Frauds over time",
  ch_fate: "What became of the real frauds", ch_map: "The platform, live", ch_last: "Latest flagged frauds", ch_traffic: "Measured and forecast traffic, per second",
  ch_scores: "Distribution of the scores", ch_uptime: "Availability", ch_confusion: "Decisions against the truth", ch_threshold: "Threshold simulator", ch_versions: "Decisions by version",
  ch_promotion: "From retraining to service: version 2", ch_release: "Progressive release", ch_profile: "Profile of the transaction (V1 to V28)", ch_limits: "Measurements against their limits",
  fate_real: "real frauds", real_fraud: "Real frauds", real_legit: "Real legitimate transactions", said_fraud: "Flagged", said_legit: "Accepted", cm_caught: "frauds found",
  cm_missed: "frauds accepted", cm_false: "false alarms", cm_right: "rightly accepted", th_value: "Threshold tried", threshold_name: "Threshold", replaced: "replaced", stage: "Stage {n}",
  dr_share: "Share of the variables that changed", dr_strength: "Strength of the change, by variable", q_share_short: "have changed", recorded: "Test of 24 December 2026",
  sc_ok: "Queue under control", capacity: "Capacity of the copies", map_lag: "{n} waiting", map_copies: "{n} copies", map_copies_one: "1 copy", map_flagged: "{n} flagged", map_forecast: "forecast: {n}", al_now: "To handle",
  res_title: "Result", res_past: "Tests of this visit", short_fraud: "Fraud", short_review: "To review", short_legit: "Legitimate", tool_start: "Start the tool, then open {address}",
  minimum: "Minimum", gate_checks: "Checks before release", chk_absolute_pr_auc: "PR-AUC, absolute limit", chk_absolute_recall: "Recall, absolute limit",
  chk_absolute_precision: "Precision, absolute limit", chk_relative_pr_auc: "PR-AUC against version 1", chk_relative_recall: "Recall against version 1", run_retraining: "Successful retraining",
  run_refused: "Tampered batch refused",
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
  DriftDetected: ["Les données ont changé", "Un réentraînement peut être utile. Regardez Suivi de la dérive."],
  DataQualityAlert: ["Problème de qualité des données", "Corrigez les données avant de réentraîner."],
  ModelPerformanceDegraded: ["Le modèle est moins bon qu’avant", "Comparez-les dans Versions du modèle."],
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
  DriftDetected: ["The data has changed", "Retraining may help. See Drift Monitoring."],
  DataQualityAlert: ["Data quality problem", "Fix the data before retraining."],
  ModelPerformanceDegraded: ["The model is worse than before", "Compare them in Model Versions."],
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
