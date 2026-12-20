"""Requests and replies between the script on the login node and the head.

A frame says how long its parts are and ends with a line of its own. So the
reader knows whether all of it has come. A connection that breaks half way can
then never pass for a shorter script or a shorter answer.

    dsmlp-slurm request 1       or "reply"
    <name> <bytes>              one line for each part
                                an empty line
    <the parts, one after the other>
    end
"""
import os

LIMIT = 64 * 1024 * 1024


class Broken(Exception):
    """The frame is not complete, or not a frame."""


class Reader:
    """Reads exactly what it is asked for, so that what follows a frame on the
    same stream is left for others."""

    def __init__(self, fd):
        self.fd = fd

    def exactly(self, n):
        parts = []
        while n:
            part = os.read(self.fd, min(n, 1 << 20))
            if not part:
                raise Broken("the connection ended in the middle")
            parts.append(part)
            n -= len(part)
        return b"".join(parts)

    def line(self):
        out = b""
        while not out.endswith(b"\n"):
            out += self.exactly(1)
            if len(out) > 200:
                raise Broken("a line is too long")
        return out[:-1].decode("ascii", "replace")


def read(fd, kind):
    """The parts of one frame, a dict of bytes."""
    source = Reader(fd)
    if source.line() != f"dsmlp-slurm {kind} 1":
        raise Broken(f"this is not a {kind} of version 1")
    sizes = []
    while line := source.line():
        name, _, size = line.partition(" ")
        if not size.isdigit():
            raise Broken("a size is not a number")
        sizes.append((name, int(size)))
    if sum(s for _, s in sizes) > LIMIT:
        raise Broken(f"more than {LIMIT >> 20} MB")
    parts = {name: source.exactly(size) for name, size in sizes}
    if source.exactly(4) != b"end\n":
        raise Broken("the end is missing")
    return parts


def pack(kind, parts):
    head = f"dsmlp-slurm {kind} 1\n" + "".join(f"{n} {len(p)}\n" for n, p in parts.items()) + "\n"
    return head.encode() + b"".join(parts.values()) + b"end\n"


def words(part):
    """A part that holds words, each ended by a NUL."""
    return [w.decode("utf-8", "surrogateescape") for w in part.split(b"\0")[:-1]]


def pairs(part):
    """A part that holds NAME=value words."""
    return dict(w.split("=", 1) for w in words(part) if "=" in w)
