"""The GPU reservation system, Galends, as far as the broker needs it.

Its controller lets nobody onto the GPU machines of some classes without a
reservation: a booking that the user made there, or a lease that it takes out for
a job, on demand and for a charge. So the Kubernetes Job of a gang for such a
class is made asleep (suspend), with a label and some annotations that say what
it wants. The controller wakes it when a reservation covers all its pods, and
only the controller ever writes "suspend". The other side of this is
docs/SLURM-INTEGRATION.md in the repository gpu-reservation-controller.
"""
import dataclasses
import re

from .shape import number

MODE = "galends/admission-mode"
ON_DEMAND, WAIT, BOOKING = "on-demand", "reservation", "reservation-id"         # its words for: a lease; whichever booking fits; the one that is named

CHANGE = "scontrol update jobid={job} reservation="
OTHER = f"Name another: {CHANGE}res-NUMBER (or wait, or on-demand)"
ADVICE = {                      # what our user can do, by the reason of the controller's event
    "NoReservation": f"Book one, or run on demand for a charge: {CHANGE}on-demand",
    "ReservationUnavailable": OTHER,
    "ReservationTooSmall": OTHER,
}


@dataclasses.dataclass(frozen=True)
class Terms:
    mode: str
    seconds: int                # how long nobody may stop the job
    booking: str = ""

    def __str__(self):
        return f"{self.mode} {self.booking or self.seconds}"

    def waits_for(self, gpu_class):
        return {ON_DEMAND: "GPUs on demand", BOOKING: f"your GPU booking res-{self.booking}"}.get(self.mode, f"a GPU booking of yours of class {gpu_class}")

    def words(self, gpu_class):
        """All of it, for the user."""
        return self.waits_for(gpu_class) + ("" if self.mode == BOOKING else f" for at least {self.seconds // 60} minutes")


def class_of(shape, marks, settings):
    """The GPU class of a job with GPUs. Empty if it names a model of which nobody knows the class. job_submit.lua does the same."""
    return marks.get("class") or (settings["gpu_type_class"].get(shape.gpu_type, "") if shape.gpu_type else settings["default_gpu_class"])


def terms(job, shape, marks, settings):
    """What to ask the reservation system for, or None if the job does not need it. The mark "resv" is the user's --reservation,
    and "untimed" says that the job came without --time and --time-min. Its time limit is only our default then, and too long to pay for."""
    if not shape.gpus or class_of(shape, marks, settings) not in settings["galends_classes"]:
        return None
    least = number(job.get("time_minimum"))                     # --time-min. Slurm itself writes 1 for a job with --deadline alone
    limit = number(job["time_limit"])
    seconds = 60 * (least if least > 1 else limit)
    asked = marks.get("resv", "on-demand")
    if asked == "on-demand":
        if "untimed" in marks and least <= 1:
            seconds = 60 * min(settings["default_lease_minutes"], limit or 10**9)
        return Terms(ON_DEMAND, max(seconds, 60))
    if asked.isdigit():
        return Terms(BOOKING, max(seconds, 60), asked)
    # The controller compares this with what is left of a booking. A job as long as its booking would be too long for it a second after it has opened
    return Terms(WAIT, max(seconds - 60 * settings["booking_slack_minutes"], 60))


def write(manifest, terms, group):
    """Put the terms on the Kubernetes Job. Not on its pods: they are the controller's."""
    manifest["spec"]["suspend"] = True
    manifest["metadata"]["labels"] = {**manifest["metadata"]["labels"], MODE: terms.mode}
    notes = manifest["metadata"]["annotations"]
    notes["galends/usage-group"] = group
    if terms.mode == BOOKING:
        notes["galends/reservation-id"] = "res-" + terms.booking
    else:
        notes["galends/minimum-runtime-seconds"] = str(terms.seconds)


def mode(manifest):
    """Empty for a gang that has nothing to do with reservations."""
    return manifest["metadata"]["labels"].get(MODE, "")


def asleep(manifest):
    return bool(mode(manifest) and manifest["spec"].get("suspend"))


def waits_for_booking(manifest):
    return asleep(manifest) and mode(manifest) != ON_DEMAND


def attempts(manifest):
    """How often the controller has woken this Job and put it to sleep again."""
    text = manifest["metadata"]["annotations"].get("galends/admission-attempt", "")
    return int(text) if text.isdigit() else 0


def given_up(manifest):
    return bool(mode(manifest)) and manifest["metadata"]["annotations"].get("galends/admission-hold") == "conflict"


def warning(pods):
    """The highest risk that one of the pods is stopped soon to make room, and what the controller says of it. (0, "") if there is none."""
    worst = (0.0, "")
    for p in pods:
        notes = p["metadata"].get("annotations") or {}
        if text := notes.get("galends/termination-warning-message"):
            try:
                risk = float(notes.get("galends/termination-warning-risk", ""))
            except ValueError:
                risk = 1.0                                      # its documents say so
            worst = max(worst, (risk, " ".join(text.split())))
    return worst


def plain(text):
    """What the controller says, without what only somebody who uses Kubernetes directly can do. It speaks of labels and annotations of the
    Kubernetes Job then, which our users never see. A text that names none of them stays as it is."""
    if "galends/" not in text:
        return text
    text = re.sub(r" \(galends/[^()]*\)|(?: named)? in galends/[\w-]+", "", text)        # only says where something stands: the reason around it stays
    kept = []
    for sentence in re.split(r"(?<=\.) +(?=[A-Z])", text):
        if found := re.search(r"galends/|\bannotation\b", sentence):
            clauses = re.split(r"(?<=[;:]) ", sentence[:found.start()])[:-1]              # those before the one that names it
            sentence = " ".join(clauses).rstrip(";:") + "." if clauses else ""
        kept.append(sentence)
    return " ".join(filter(None, kept))


def news(reason, text, job, otherwise, most=400):
    """Why a job waits: the controller's own words, but with our advice in the place of its own. The advice is never cut off.
    "otherwise" is said if it has said nothing, or nothing for our users."""
    advice = ADVICE[reason].format(job=job) if "galends/" in text and reason in ADVICE else ""
    # Where on demand is turned off, it names the two other modes with its own words
    text = plain(text).replace("use reservation or reservation-id instead", f"use a booking instead: {CHANGE.format(job=job)}res-NUMBER (or wait)") or otherwise
    if not advice:
        return text[:most]
    room = most - len(advice) - 1
    text = text if text.endswith(".") else text + "."
    return (text if len(text) <= room else text[:room - 3] + "...") + " " + advice
