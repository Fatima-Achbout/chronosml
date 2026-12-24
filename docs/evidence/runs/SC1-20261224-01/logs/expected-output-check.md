# Scenario 1 run SC1-20261224-01

> SYNTHETIC demo data. The results are computed by the code of this repository during the run, on this machine only. They are not real-world performance or a security guarantee.

- Mode: stack
- Runner image: `chronosml-demo/runner:local`
- Decision: **blocked** by the gate `cleanlab` (champion alias 1 -> 1)
- Reasons: validate_data: cleanlab gate exited with 1
- Precondition: champion version 1 trained on clean data (20000 rows, fraud rate 0.01, seed 42)
- Trigger: profile `poisoned`, 0.05 of the labels flipped, 20000 rows, seed 43
- Active model before and after (resolver of the inference API): version 1 -> 1, sha256 unchanged: True
- Provenance verified before and after: True
- Blocked metric `chronosml_promotion_blocked_total{gate="cleanlab"}` in VictoriaMetrics: [1.0]
- Alert `PromotionBlocked`: True

## Expected-output check (`scenario1.expected.json`)

Verdict of the check: **ok**

| Check | Result | Detail |
|---|---|---|
| evidence_files_present | ok | all present |
| synthetic_data_flag | ok | scenario1.json and lineage.json must both say synthetic_data true |
| poisoned_input | ok | profile='poisoned' poison_rate=0.05 dataset sha256 in scenario1.json '7f045c1264a704086f6d48801ee657069fe827469a37bfa97f298f69eb597a0b', in lineage.json '7f045c1264a704086f6d48801ee657069fe827469a37bfa97f298f69eb597a0b' |
| cleanlab_blocked | ok | summary decision='block' exit_code=1; lineage validate_data status='failed' exit_code=1; report.txt 1038 bytes, sha256 matches the lineage: True |
| cleanlab_checked_the_run_data | ok | cleanlab data_md5='9aa1016bc1c0101d0608747d853a7b55', lineage data_version (md5 of the training split)='9aa1016bc1c0101d0608747d853a7b55' |
| pipeline_failed_and_stopped | ok | status='failed' decision='keep_champion' later steps=['skipped', 'skipped', 'skipped', 'skipped', 'skipped', 'skipped', 'skipped', 'skipped'] candidate_version=None reasons name cleanlab: True |
| decision_blocked | ok | derived decision=blocked gate=cleanlab, expected blocked by cleanlab |
| champion_unchanged | ok | alias '1' -> '1', lineage '1' -> '1', versions before ['1'] after ['1'] |
| active_version_equals_precondition | ok | precondition version '1', resolver before '1', after '1', alias '1'; sha256 equal: True; inference /ready HTTP 200 model_version '1' |
| deployment_alias_matches | ok | deployment-status.json alias '1' -> '1' |
| provenance_verified | ok | provenance.json verifies before and after the run and describes the active model |
| blocked_metric_pushed | ok | chronosml_promotion_blocked_total{gate='cleanlab'} values in VictoriaMetrics: [1.0] |
| alert_firing | ok | ALERTS{alertname=PromotionBlocked} firing: True |
| summary_consistent | ok | scenario1.json agrees with the primary evidence |

## Environment

- docker_server: 29.9.2
- git_sha: 15764c0c361bbf338d4254c819b1285292c69bd5
- image_id: sha256:a2d880c16f56b0f6f11c8f59c73978f4781ae1e70229b2f4322d9e4b2ef17e68
- os: Windows-10-10.0.26300-SP0
- python: 3.11.9
- start_utc: 2026-12-24T11:33:58Z

Copy values into `docs/evidence/scenario-1-poisoned-data.md` by hand, only from a real run.
