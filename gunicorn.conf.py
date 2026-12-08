# gunicorn settings. Hides the server name/version in the "Server" response header
# (a small extra layer: attackers learn less about what we run).
import gunicorn.http.wsgi

gunicorn.http.wsgi.SERVER = "app"

bind = "0.0.0.0:8080"
workers = 1
threads = 4
timeout = 90
