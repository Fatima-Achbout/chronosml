"""ChronosML retraining pipeline steps, registry abstraction and lineage records (T-074).

Host importable: only the standard library (PyYAML and numpy are loaded lazily). Heavy work runs
through an injected runner that receives argv lists, never shell strings. All data is SYNTHETIC.
"""
