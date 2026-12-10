import os
import socket

import redis
from flask import Flask, jsonify

app = Flask(__name__)
db = redis.Redis(host=os.getenv("DB_HOST", "db"), port=6379,
                 socket_connect_timeout=2, decode_responses=True)


@app.route("/")
def index():
    # Кожен запит реально звертається до БД (INCR)
    visits = db.incr("visits")
    return jsonify(service="app", hostname=socket.gethostname(), visits=visits)


@app.route("/health")
def health():
    db.ping()
    return "ok", 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)
