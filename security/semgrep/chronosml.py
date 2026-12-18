"""Rule tests for security/semgrep/chronosml.yml (run: semgrep --test security/semgrep).

A ruleid annotation comment marks the next line as a required finding and an ok
annotation comment as a required non-finding. Every value below is obviously fake and never shaped like
a real credential. This file is excluded from the repository scan (.semgrepignore).
"""
import json
import logging
import os
import pickle
import subprocess
import tempfile
import uuid

import httpx
import requests
import uvicorn
import yaml
from yaml import SafeLoader

logger = logging.getLogger("rule-tests")


# ---- chronosml.python.unsafe-deserialization
def deserialization(blob, fh, model):
    # ruleid: chronosml.python.unsafe-deserialization
    a = pickle.loads(blob)
    # ruleid: chronosml.python.unsafe-deserialization
    pickle.dump(model, fh)
    # ruleid: chronosml.python.unsafe-deserialization
    b = joblib.load(fh)
    # ruleid: chronosml.python.unsafe-deserialization
    joblib.dump(model, fh)
    # ruleid: chronosml.python.unsafe-deserialization
    c = dill.loads(blob)
    # ruleid: chronosml.python.unsafe-deserialization
    d = cloudpickle.loads(blob)
    # ruleid: chronosml.python.unsafe-deserialization
    e = torch.load(fh)
    # ok: chronosml.python.unsafe-deserialization
    f = json.loads(blob)
    return a, b, c, d, e, f


# ---- chronosml.python.yaml-unsafe-load
def yaml_loading(text):
    # ruleid: chronosml.python.yaml-unsafe-load
    a = yaml.load(text)
    # ruleid: chronosml.python.yaml-unsafe-load
    b = yaml.load(text, Loader=yaml.Loader)
    # ruleid: chronosml.python.yaml-unsafe-load
    c = yaml.unsafe_load(text)
    # ruleid: chronosml.python.yaml-unsafe-load
    d = yaml.full_load(text)
    # ok: chronosml.python.yaml-unsafe-load
    e = yaml.load(text, Loader=yaml.SafeLoader)
    # ok: chronosml.python.yaml-unsafe-load
    f = yaml.load(text, yaml.SafeLoader)
    # ok: chronosml.python.yaml-unsafe-load
    g = yaml.load(text, SafeLoader)
    # ok: chronosml.python.yaml-unsafe-load
    h = yaml.safe_load(text)
    return a, b, c, d, e, f, g, h


# ---- chronosml.python.subprocess-shell-true
def shell_calls(name):
    # ruleid: chronosml.python.subprocess-shell-true
    subprocess.run("ls " + name, shell=True)
    # ruleid: chronosml.python.subprocess-shell-true
    subprocess.Popen(name, shell=True)
    # ok: chronosml.python.subprocess-shell-true
    subprocess.run(["ls", name], check=True)
    # ok: chronosml.python.subprocess-shell-true
    subprocess.run(["ls", name], shell=False)


# ---- chronosml.python.eval-exec
def dynamic_code(expr):
    # ruleid: chronosml.python.eval-exec
    a = eval(expr)
    # ruleid: chronosml.python.eval-exec
    exec(expr)
    # ok: chronosml.python.eval-exec
    b = json.loads(expr)
    return a, b


# ---- chronosml.python.sql-string-building
def queries(cur, value):
    # ruleid: chronosml.python.sql-string-building
    cur.execute(f"SELECT * FROM decisions WHERE id = {value}")
    # ruleid: chronosml.python.sql-string-building
    cur.execute("SELECT * FROM decisions WHERE id = {}".format(value))
    # ruleid: chronosml.python.sql-string-building
    cur.execute("SELECT * FROM decisions WHERE id = %s" % value)
    # ruleid: chronosml.python.sql-string-building
    cur.executemany(f"INSERT INTO t VALUES ({value})", [])
    # ok: chronosml.python.sql-string-building
    cur.execute("SELECT * FROM decisions WHERE id = %s", (value,))
    # ok: chronosml.python.sql-string-building
    cur.executemany("INSERT INTO t VALUES (%s)", [(value,)])


# ---- chronosml.python.hardcoded-secret
# ruleid: chronosml.python.hardcoded-secret
db_password = "fake-value-for-test"
# ruleid: chronosml.python.hardcoded-secret
api_token = "not-a-real-token"
# ruleid: chronosml.python.hardcoded-secret
client_secret = "fake-value-for-test"
# ruleid: chronosml.python.hardcoded-secret
aws_access_key = "not-a-real-key"
# ok: chronosml.python.hardcoded-secret
db_password = ""
# ok: chronosml.python.hardcoded-secret
db_password = "change-me-dev-only"
# ok: chronosml.python.hardcoded-secret
api_token = os.environ["API_TOKEN"]
# ok: chronosml.python.hardcoded-secret
page_size = "100"


# ---- chronosml.python.tls-verify-disabled
def tls_calls(url):
    # ruleid: chronosml.python.tls-verify-disabled
    requests.get(url, verify=False)
    # ruleid: chronosml.python.tls-verify-disabled
    httpx.post(url, json={}, verify=False)
    # ok: chronosml.python.tls-verify-disabled
    requests.get(url, verify=True)
    # ok: chronosml.python.tls-verify-disabled
    httpx.get(url)


# ---- chronosml.python.tempfile-mktemp
def temp_files():
    # ruleid: chronosml.python.tempfile-mktemp
    a = tempfile.mktemp()
    # ok: chronosml.python.tempfile-mktemp
    b = tempfile.mkstemp()
    # ok: chronosml.python.tempfile-mktemp
    c = tempfile.TemporaryDirectory()
    return a, b, c


# ---- chronosml.python.uvicorn-debug-reload
def servers(app):
    # ruleid: chronosml.python.uvicorn-debug-reload
    uvicorn.run(app, reload=True)
    # ruleid: chronosml.python.uvicorn-debug-reload
    uvicorn.run(app, debug=True)
    # ruleid: chronosml.python.uvicorn-debug-reload
    uvicorn.Config(app, reload=True)
    # ok: chronosml.python.uvicorn-debug-reload
    uvicorn.run(app, host="127.0.0.1", port=8000)
    # ok: chronosml.python.uvicorn-debug-reload
    uvicorn.run(app, reload=False)


# ---- chronosml.python.log-secret-env
def logging_env():
    # ruleid: chronosml.python.log-secret-env
    logger.info("token=%s", os.environ["API_TOKEN"])
    # ruleid: chronosml.python.log-secret-env
    logger.debug("pw=%s", os.environ.get("DB_PASSWORD", ""))
    # ruleid: chronosml.python.log-secret-env
    logger.error("secret=%s", os.getenv("CLIENT_SECRET"))
    # ok: chronosml.python.log-secret-env
    logger.info("level=%s", os.environ["LOG_LEVEL"])
    # ok: chronosml.python.log-secret-env
    logger.info("run %s", uuid.uuid4())
