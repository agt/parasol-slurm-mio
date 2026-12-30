"""The few requests to Kubernetes that the head makes, with the pod's own
service account and without kubectl."""
import http.client
import json
import os
import socket
import ssl
import threading
import time
import urllib.parse

ACCOUNT = "/var/run/secrets/kubernetes.io/serviceaccount"
# Seconds
WATCH = 1800            # after which Kubernetes ends a watch, and a new one begins
SILENCE = 180           # after which a watch counts as lost. Kubernetes says every minute or so that it is still there
LONGEST_PAUSE = 60      # between two tries to watch


class Trouble(Exception):
    """No answer, or an answer that is not a verdict."""


def headers():
    with open(ACCOUNT + "/token") as f:                         # read each time: Kubernetes replaces it
        return {"Authorization": "Bearer " + f.read().strip(), "Accept": "application/json"}


def connect(timeout):
    return http.client.HTTPSConnection(os.environ["KUBERNETES_SERVICE_HOST"], int(os.environ.get("KUBERNETES_SERVICE_PORT", 443)), timeout=timeout,
                                       context=ssl.create_default_context(cafile=ACCOUNT + "/ca.crt"))


class Watch:
    """Says when something in a list may have changed, so that nobody has to ask for the list each second. It does not say
    what: whoever wants to know asks for the list. So everything is still decided on whole answers, and a watch that does
    not work costs requests and nothing else."""

    def __init__(self, path, log=print, connect_=connect):
        self.path, self.log, self.connect = path, log, connect_
        self.lock, self.wanted = threading.Lock(), threading.Event()
        self.runs, self.news = False, True                      # whether we would hear of a change, and whether we have
        self.trouble = ""
        threading.Thread(target=self.run, daemon=True).start()

    def changed(self):
        """Whether something may have changed since the last call. Always true while nobody watches."""
        self.wanted.set()
        with self.lock:
            news, self.news = self.news or not self.runs, False
            return news

    def heard(self, runs):
        with self.lock:
            self.runs, self.news = runs, True

    def run(self):
        pause = 1
        while True:
            self.wanted.clear()
            self.wanted.wait()                                  # after its end a watch begins again only if somebody still asks
            begun, trouble = time.monotonic(), ""
            try:
                self.follow()
            except Exception as e:                              # whatever it is, the lists are asked for as long as nobody watches
                trouble = f"{type(e).__name__} {e}"
            self.heard(False)
            if trouble and trouble != self.trouble:
                self.log(f"watch {self.path.partition('?')[0]}: {trouble}")
            self.trouble = trouble
            pause = 1 if time.monotonic() - begun > LONGEST_PAUSE else min(2 * pause, LONGEST_PAUSE)
            time.sleep(pause)

    def follow(self):
        """One watch, until its end. Kubernetes first names all that there is."""
        connection = self.connect(SILENCE)
        try:
            connection.connect()
            for option, value in (("SO_KEEPALIVE", 1), ("TCP_KEEPIDLE", 15), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3)):     # else a connection that is lost would look like silence
                connection.sock.setsockopt(socket.SOL_SOCKET if option.startswith("SO_") else socket.IPPROTO_TCP, getattr(socket, option), value)
            connection.request("GET", self.path, headers=headers())
            answer = connection.getresponse()
            if answer.status != 200:
                raise Trouble(f"{answer.status} {answer.read(500).decode(errors='replace')}")
            self.heard(True)                                    # what was changed until now may be missing from the last list
            for line in answer:
                kind = json.loads(line).get("type")
                if kind == "ERROR":
                    raise Trouble(line[:500].decode(errors="replace"))
                if kind != "BOOKMARK":
                    self.heard(True)
        finally:
            connection.close()


class Kube:
    def __init__(self, namespace, log=print):
        self.namespace, self.connection, self.log, self.watches = namespace, None, log, {}
        self.jobs = f"/apis/batch/v1/namespaces/{namespace}/jobs"
        self.pods = f"/api/v1/namespaces/{namespace}/pods"
        self.events = f"/api/v1/namespaces/{namespace}/events"
        self.quotas = f"/api/v1/namespaces/{namespace}/resourcequotas"
        self.ranges = f"/api/v1/namespaces/{namespace}/limitranges"

    def request(self, method, path, body=None):
        """Returns (HTTP status, answer). Raises Trouble if there is none."""
        head = headers()
        if body is not None:
            head["Content-Type"] = "application/merge-patch+json" if method == "PATCH" else "application/json"
        for attempt in (1, 2):
            try:
                if not self.connection:
                    self.connection = connect(40)
                self.connection.request(method, path, json.dumps(body) if body is not None else None, head)
                answer = self.connection.getresponse()
                return answer.status, json.loads(answer.read() or b"{}")
            except (OSError, http.client.HTTPException, ValueError) as e:
                self.connection = None
                # A connection that was kept open may have been closed over there. POST is safe too: a second one for the same name gets 409
                if attempt == 2:
                    raise Trouble(f"{method} {path}: {type(e).__name__} {e}") from None

    def list(self, path, **selector):
        status, answer = self.request("GET", path + "?" + urllib.parse.urlencode(selector))
        if status != 200 or "items" not in answer:
            raise Trouble(f"GET {path}: {status} {answer.get('message')}")
        return answer["items"]

    def list_jobs(self, labels):
        return self.list(self.jobs, labelSelector=labels)

    def list_pods(self, labels):
        return self.list(self.pods, labelSelector=labels)

    def changed(self, labels):
        """Whether Jobs or pods with these labels may have changed since the last call. The first call begins to watch them."""
        if labels not in self.watches:
            options = urllib.parse.urlencode({"watch": "true", "labelSelector": labels, "allowWatchBookmarks": "true", "timeoutSeconds": WATCH})
            self.watches[labels] = [Watch(f"{path}?{options}", self.log) for path in (self.jobs, self.pods)]
        return any([w.changed() for w in self.watches[labels]])         # a list, because each of them has to be asked

    def refusals(self):
        """What Kubernetes last said of each Job whose pods it could not make, by the Job's uid. Not by its name: an event stays for an hour,
        and a Slurm that has lost its state gives the same names again."""
        found = self.list(self.events, fieldSelector="involvedObject.kind=Job,reason=FailedCreate")
        found.sort(key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "")
        return {e["involvedObject"].get("uid"): e.get("message") or "" for e in found}

    def limits(self, head):
        """What the user may have, and what the pod with these labels, the head's, takes of it: ResourceQuotas, LimitRanges, pods."""
        return self.list(self.quotas), self.list(self.ranges), self.list_pods(head)

    def notices(self):
        """What the controller of the reservations last said of each Job, by the Job's uid: its short reason, and the text."""
        found = self.list(self.events, fieldSelector="involvedObject.kind=Job,reportingComponent=gpu-reservation-controller")
        found.sort(key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "")
        return {e["involvedObject"].get("uid"): (e.get("reason"), " ".join((e.get("message") or "").split())) for e in found}

    def create_job(self, manifest):
        """Returns "" or the reason why Kubernetes refuses it for good."""
        status, answer = self.request("POST", self.jobs, manifest)
        if status == 201 or status == 409 and answer.get("reason") == "AlreadyExists":          # made before a crash, and used now
            return ""
        if status in (409, 429) or status >= 500:               # 409: several at once changed what a quota has counted
            raise Trouble(f"creating {manifest['metadata']['name']}: {status} {answer.get('message')}")
        return answer.get("message") or f"HTTP status {status}"

    def delete_job(self, name):
        status, answer = self.request("DELETE", f"{self.jobs}/{name}", {"propagationPolicy": "Background"})
        if status not in (200, 202, 404):
            raise Trouble(f"deleting {name}: {status} {answer.get('message')}")

    def set_deadline(self, pod, seconds):
        status, answer = self.request("PATCH", f"{self.pods}/{pod}", {"spec": {"activeDeadlineSeconds": seconds}})
        return "" if status == 200 else answer.get("message") or f"HTTP status {status}"

    def delete_pod(self, name, uid):
        """Only the pod with this uid, and not a later one of the same name. Returns "" or why it was not done."""
        status, answer = self.request("DELETE", f"{self.pods}/{name}", {"preconditions": {"uid": uid}})
        return "" if status in (200, 202) else answer.get("message") or f"HTTP status {status}"
