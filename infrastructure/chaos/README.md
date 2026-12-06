# Chaos experiments

Chaos Mesh experiments for the test environment only (ADR-0011, project.txt section 11). Every object lives in `chronosml-test` and selects pods with `app=inference-api` in that namespace. No Schedule or Workflow is used, so each experiment runs only when someone applies it. Procedure: [docs/runbooks/chaos.md](../../docs/runbooks/chaos.md).

Prerequisites: Terraform `enable_chaos_mesh=true`, and the test release deployed from `gitops/envs/test/values-inference-api.yaml`.

| Experiment | File | Hypothesis | Blast radius | Abort command |
|---|---|---|---|---|
| Network delay | `network-delay.yaml` | With 50 ms latency (10 ms jitter) on 50 percent of the inference-api pods for 5 minutes, the service stays ready and errors stay low, and it returns to normal after the experiment ends. | 50 percent of inference-api pods in `chronosml-test`, at most 5 minutes. | `kubectl delete -f infrastructure/chaos/network-delay.yaml` |
| Pod kill | `pod-kill.yaml` | When one inference-api pod is killed, the second replica keeps serving and the Deployment recreates the pod. | One inference-api pod in `chronosml-test`, once. | `kubectl delete -f infrastructure/chaos/pod-kill.yaml` |

The pod kill has no abort in practice (the kill happens immediately); deleting the object only removes its record. Results are recorded in [docs/evidence/chaos-experiment-report.md](../../docs/evidence/chaos-experiment-report.md) after a real manual run.
